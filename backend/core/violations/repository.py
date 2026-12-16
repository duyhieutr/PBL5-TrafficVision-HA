"""Collect one vehicle's events before doing OCR and sending any images."""
from collections import OrderedDict
import re

from ...api.clients.mongodb_service import get_mongodb_service
from ...utils.logger import app_logger as logger
from ...utils.violations import find_plate_detection_for_vehicle
from ..events.violation_broker import emit_violation_event
from ..constants import VIOLATION_TAGS
from .creator import create_violation_record


def _plate_key(record):
    # Ignore partial OCR, placeholders and unrecognized formats.
    plate = re.sub(r"[.\s-]", "", (record.get("license_plate") or "").upper())
    if re.fullmatch(r"[0-9]{2}[A-Z][A-Z0-9]?[0-9]{4,5}", plate):
        return record["vehicle_type"], plate
    return None


class PassageWriter:
    """One per playback. No frames or encoded evidence retained across frames."""

    def __init__(self, camera_id, camera_name, location, *, file_source=False, trajectory_tracker=None):
        self.camera_id = camera_id
        self.camera_name = camera_name or camera_id
        self.location = location or ""
        self.file_source = file_source
        self.trajectory_tracker = trajectory_tracker
        self.service = get_mongodb_service()
        self.evidence = None
        self._pending = {}
        self._seen = OrderedDict()
        self._aliases = {}
        self._plates = {}

    def _canonical(self, track_id):
        return self._aliases.get(track_id, track_id)

    def seen(self, track_id, tag):
        return tag in self._seen.get(self._canonical(track_id), ())

    def add(self, vehicle, tag, speed=None):
        if tag not in VIOLATION_TAGS:
            return
        track_id = vehicle["track_id"]
        prior = self._seen.get(self._canonical(track_id), set())
        if prior and (prior != {"passage"} or tag=="passage"):
            return
        _, tags = self._pending.setdefault(track_id, (vehicle, {}))
        tags.setdefault(tag, speed)

    def retract_red_light(self, track_id):
        # Keep it marked as processed. A fluctuating turn estimate must not
        # keep adding and withdrawing the same offense.
        if self.seen(track_id, "red_light") and not self.seen(track_id, "turned"):
            key = self._canonical(track_id)
            if self.service.retract_red_light(self.camera_id, key):
                self._seen[key].add("turned")

    def flush(self, frame, detections):
        pending, self._pending = self._pending, {}
        if not pending:
            return
        visible = {self._canonical(d["track_id"]) for d in detections if d.get("track_id")}
        for track_id, (vehicle, tags) in pending.items():
            try:
                self._record(frame, detections, track_id, vehicle, tags, visible)
            except Exception:
                logger.exception("Không ghi được hồ sơ, chưa đánh dấu đã lưu")

    def _record(self, frame, detections, track_id, vehicle, tags, visible):
        # creator copies the original frame and does its own fallback plate
        # detection on the vehicle crop if no plate was found in the scene.
        speed = tags.get("speed_violation") or next((s for s in tags.values() if s is not None), None)
        # First recorded fault wins. Break simultaneous ties deterministically.
        winner = next(t for t in ("wrong_way","red_light","speed_violation","no_helmet","passage") if t in tags)
        tags = {winner: tags[winner]}
        record = create_violation_record(
            frame=frame, vehicle_det=vehicle,
            plate_det=find_plate_detection_for_vehicle(vehicle, detections),
            track_id=track_id, camera_id=self.camera_id,
            camera_name=self.camera_name, location=self.location,
            speed_kmh=speed, violation_type=next(iter(tags)),
            trajectory_tracker=self.trajectory_tracker,
        )
        if not record:
            return

        # A short occlusion can give the same vehicle a new tracking ID.
        # Reuse a complete OCR match only within this file playback, never
        # between cameras, simultaneous vehicles, or successive live visits.
        key = self._canonical(track_id)
        plate = _plate_key(record) if self.file_source else None
        prior = self._plates.get(plate)
        if prior and prior not in visible and key not in self._seen:
            self._aliases[track_id] = key = prior
            visible.add(key)
        previous = self._seen.get(key, set())
        if previous and (previous != {"passage"} or winner=="passage"):
            return
        new_tags = [winner]
        record["track_id"] = key
        record["violation_tags"] = new_tags
        record["violation_history"] = [
            {"type": t, "timestamp": record["timestamp"], "speed": tags[t]} for t in new_tags
        ]
        result = self.service.record_violation(record)
        if not result or not result.get("success"):
            # A failed write is retryable on the next matching frame.
            return
        self._seen[key] = set(new_tags)
        if self.file_source:
            if plate:
                self._plates.setdefault(plate, key)
        else:
            self._seen.move_to_end(key)
            if len(self._seen) > 4096:
                self._seen.popitem(last=False)

        if winner != "passage" and result["action"] in ("created","updated") and self.evidence is not None:
            self.evidence.begin(result["id"], track_id, record)
        if result["action"] in ("created", "updated"):
            emit_violation_event({
                "action": result["action"], "type": result["tags"][0],
                "track_id": key, "camera_id": self.camera_id, "db_id": result["id"],
            })

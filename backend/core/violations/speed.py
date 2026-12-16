"""Ghi một lỗi tốc độ theo ngưỡng cấu hình của camera."""
from typing import Dict, Any, Optional, List

from ...utils.logger import app_logger as logger
from ...config.config import settings
from ...utils.violations import normalize_stopline_y
from .repository import PassageWriter
from ..constants import VEHICLE_CLASSES

MIN_VALID_SPEED_KMH = 5.0


class SpeedViolationRecorder:
    def __init__(self, writer: PassageWriter, tracker):
        self.writer = writer
        self.camera_id = writer.camera_id
        self.tracker = tracker
        self.mongo = writer.service

    def _get_speed_limit(self) -> Optional[float]:
        """
        Lấy speedLimit từ detection_rules của camera.
        Trả None nếu không bật enableSpeedCheck hoặc không có limit.
        """
        try:
            camera = self.mongo.get_camera(self.camera_id, for_stream=True)
            rules = camera.get("detection_rules") if camera else None
            if not rules:
                return None
            if not rules.get("enableSpeedCheck", False):
                return None
            limit = rules.get("speedLimit")
            return float(limit) if limit is not None else None
        except Exception as e:
            logger.error(f"Lỗi đọc detection_rules của camera {self.camera_id}: {e}")
            return None

    def process(
        self,
        frame,
        detections: List[Dict[str, Any]],
        stopline: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Kiểm tra từng detection và lưu/cập nhật vi phạm tốc độ khi vượt ngưỡng.
        - Ước tính tốc độ theo trajectory (km/h)
        - So sánh với speedLimit từ camera rules
        """
        if not detections:
            return

        speed_limit = self._get_speed_limit()
        if speed_limit is None:
            return

        stopline_y_pixels = normalize_stopline_y(stopline, frame.shape[0]) if stopline else None
        pixels_per_meter = float(settings.PIXELS_PER_METER)
        line_offset_px = float(settings.TRAJECTORY_PIXELS_BETWEEN_LINES)

        for det in detections:
            if det.get("class_name") not in VEHICLE_CLASSES:
                continue
            track_id = det.get("track_id")
            bbox = det.get("bbox")
            if track_id is None or not bbox or len(bbox) != 4:
                continue

            if self.writer.seen(track_id, "speed_violation"):
                continue
            trajectory = self.tracker.get_trajectory(track_id)
            if not trajectory:
                continue

            speed_kmh = None
            if stopline_y_pixels is not None and pixels_per_meter > 0 and line_offset_px > 0:
                speed_kmh = trajectory.get_speed_kmh_through_stopline_gate(
                    stopline_y=stopline_y_pixels,
                    line_offset_pixels=line_offset_px,
                    pixels_per_meter=pixels_per_meter,
                )
            if speed_kmh is None:
                continue

            # Bỏ qua tốc độ quá thấp hoặc không vượt ngưỡng
            if speed_kmh <= speed_limit or speed_kmh < MIN_VALID_SPEED_KMH:
                continue
            self.writer.add(det, "speed_violation", float(speed_kmh))

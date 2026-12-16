"""One directional crossing, with a stable red signal on both sides of the line."""
from ..constants import VEHICLE_CLASSES
from ...utils.violations import normalize_stopline_y


def _segment(stopline, w, h):
    points = stopline.get("points") or []
    if len(points) == 2:
        sx, sy = (w, h) if stopline.get("is_normalized") else (1, 1)
        left, right = sorted((float(p["x"]) * sx, float(p["y"]) * sy) for p in points)
        if right[0] - left[0] >= 1:
            return left, right
        return None
    y = normalize_stopline_y(stopline, h)
    return ((0, y), (w, y)) if y is not None else None


def _red(detections, roi, w, h):
    colors = set()
    for det in detections:
        color = det.get("class_name")
        if color not in ("light_red", "light_green", "light_yellow"):
            continue
        if roi:
            box = det.get("bbox")
            if not box:
                continue
            x, y = (box[0]+box[2])/(2*w), (box[1]+box[3])/(2*h)
            if not (roi[0] <= x <= roi[2] and roi[1] <= y <= roi[3]):
                continue
        colors.add(color)
    return colors == {"light_red"}


class RedLightViolationRecorder:
    def __init__(self, writer, tracker):
        self.writer = writer
        self.tracker = tracker
        self.armed = {}
        self.tick = self.red_frames = 0
        self.context = None

    def reset(self):
        self.armed.clear()
        self.red_frames = 0

    def _is_turning_right(self, track_id):
        trajectory = self.tracker.get_trajectory(track_id) if self.tracker else None
        if not trajectory or len(trajectory.points) < 3:
            return False
        direction = trajectory.get_direction_vector()
        if not direction:
            return False
        dx, dy = direction
        return dx >= 30 and dx > abs(dy) * 0.5

    def process(self, frame, detections, stopline, rules=None):
        rules = rules or {}
        h, w = frame.shape[:2]
        line = _segment(stopline, w, h) if stopline else None
        sign = -1 if rules.get("crossingDirection") == "down" else 1
        roi = rules.get("lightRoi")
        context = (line, sign, roi)
        if self.context != context:
            self.reset()
            self.context = context
        if not line or not rules.get("enableRedLightCheck", True) or not _red(detections, roi, w, h):
            self.reset()
            return
        self.red_frames += 1
        self.tick += 1
        (x0, y0), (x1, y1) = line
        # Reject bbox jitter in a dead band, and never bridge a long loss of track.
        margin = max(3, h * .006)
        self.armed = {k: v for k, v in self.armed.items() if self.tick - v[0] <= 8 and self.tick - v[1] <= 2}
        for det in detections:
            tid, box = det.get("track_id"), det.get("bbox")
            if not tid or det.get("class_name") not in VEHICLE_CLASSES or not box:
                continue
            x, y = (box[0]+box[2])/2, box[3]
            distance = sign * (y - (y0 + (x-x0)*(y1-y0)/(x1-x0)))
            if not x0 <= x <= x1:
                self.armed.pop(tid, None)
                continue
            if rules.get("allowRightTurn", False) and self._is_turning_right(tid):
                self.armed.pop(tid, None)
                if -max(15, h*.12) <= distance <= 0:
                    self.writer.retract_red_light(tid)
                continue
            if self.writer.seen(tid, "red_light"):
                continue
            if distance >= margin:
                self.armed[tid] = (self.tick, self.tick)
            elif tid in self.armed:
                self.armed[tid] = (self.armed[tid][0], self.tick)
                if distance <= -margin and self.red_frames >= 2:
                    self.writer.add(det, "red_light")

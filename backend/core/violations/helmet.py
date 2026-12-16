"""Gán mỗi đầu không đội mũ cho một xe máy, cả khi các xe chồng hình."""
from .repository import PassageWriter


class NoHelmetViolationRecorder:
    def __init__(self, writer: PassageWriter):
        self.writer = writer

    def process(self, detections):
        bikes = [d for d in detections if d.get("class_name") == "motorcycle"
                 and d.get("track_id") and len(d.get("bbox") or []) == 4]
        for head in detections:
            if head.get("class_name") != "no_helmet" or len(head.get("bbox") or []) != 4:
                continue
            x1, y1, x2, y2 = head["bbox"]
            x, y = (x1 + x2) / 2, (y1 + y2) / 2
            best, distance = None, float("inf")
            for bike in bikes:
                left, top, right, bottom = bike["bbox"]
                if left <= x <= right and top <= y <= bottom:
                    # Prefer the closest upper center, including bikes already
                    # recorded. Otherwise the same head can flag another bike.
                    d = (x - (left + right) / 2) ** 2 + (y - top) ** 2
                    if d < distance:
                        best, distance = bike, d
            if best:
                self.writer.add(best, "no_helmet")

"""Compatibility wrapper for users of the standalone stopline recorder."""
from ..streaming.violation_handler import process_stopline_violations
from .repository import PassageWriter


class StoplineViolationRecorder:
    def __init__(self, camera_id, camera_name=None, location=None):
        self.writer = PassageWriter(camera_id, camera_name, location)

    def process(self, frame, detections, stopline, detector):
        process_stopline_violations(frame, detections, stopline, self.writer)
        self.writer.flush(frame, detections)

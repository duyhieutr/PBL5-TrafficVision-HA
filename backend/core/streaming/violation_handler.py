"""Chỉ ghi lỗi được xác định theo vạch. Xe qua vạch vẫn được theo dõi bình thường."""
from ...utils.logger import stream_logger as logger
from ..violations.red_light import RedLightViolationRecorder
from ..violations.repository import PassageWriter
from ..violations.speed import SpeedViolationRecorder


def process_stopline_violations(frame, detections, stopline, writer: PassageWriter,
                                trajectory_tracker=None, rules=None) -> None:
    if not stopline:
        return
    if trajectory_tracker:
        try:
            SpeedViolationRecorder(writer, trajectory_tracker).process(frame, detections, stopline)
        except Exception:
            logger.exception("Lỗi kiểm tra tốc độ")
    try:
        if not hasattr(writer, "red_gate"):
            writer.red_gate = RedLightViolationRecorder(writer, trajectory_tracker)
        writer.red_gate.process(frame, detections, stopline, rules)
    except Exception:
        logger.exception("Lỗi kiểm tra đèn đỏ")

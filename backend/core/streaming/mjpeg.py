"""
RTSP Streaming Service - MJPEG streaming từ RTSP/HTTP với YOLO detection
"""

import time
import math
from datetime import datetime, timezone, timedelta
from typing import Generator, Optional
from urllib.parse import urlsplit
import cv2

from ...config.config import settings
from ..detection.yolo import get_yolo_detector
from ..detection.sahi_detector import SlicedDetector
from ..violations.evidence import Evidence
from ..tracking.vehicle_tracker import ObjectTracker, get_tracker
from ..violations.repository import PassageWriter
from ..tracking.trajectory_tracker import TrajectoryTracker, get_trajectory_tracker
from ..tracking.trajectory_drawer import get_trajectory_drawer
from ..analysis.density import count_vehicles, get_vehicle_density_info, update_vehicle_count
from ..constants import VEHICLE_CLASSES
from ...utils.logger import stream_logger as logger
from ..violations.crossing import PassageGate
from ..violations.reverse import ReverseMotion
from .local_demo import video_input
from .frame_processor import validate_frame, prepare_detection_frame, scale_bboxes_back
from .violation_handler import process_stopline_violations
from .metrics import StreamMetricsHandle
from ..violations.helmet import NoHelmetViolationRecorder
from ...api.clients.mongodb_service import get_mongodb_service
from ...utils.violations import normalize_stopline_y



def open_capture(src: str) -> Optional[cv2.VideoCapture]:
    """Mở VideoCapture từ URL/file với timeout và error handling tốt hơn"""
    try:
        src = video_input(src)
        # Dùng CAP_FFMPEG backend để xử lý H.264 tốt hơn
        cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            # Fallback sang default backend
            logger.warning("FFMPEG backend failed, trying default backend")
            cap = cv2.VideoCapture(src)
            if not cap.isOpened():
                return None

        # Timeout settings
        cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000)
        cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000)

        # Buffer size: Tăng lên 3 để xử lý H.264 decode errors
        # (buffer = 1 gây decode error do không đủ frames để decode)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 5)

        # RTSP-specific settings
        if 'rtsp' in str(src).lower():
            try:
                # Tắt auto settings
                cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0)
                cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)

                # H.264 decode settings
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'H264'))

                # Reduce FPS nếu decode không kịp (giảm load)
                # cap.set(cv2.CAP_PROP_FPS, 15)
            except Exception as e:
                logger.debug(f"Could not set RTSP properties: {e}")

        logger.info(f"✓ VideoCapture opened: backend={cap.getBackendName()}")
        return cap
    except Exception as e:
        logger.error(f"Lỗi mở capture: {e}")
        return None


def _is_live_source(src: str, total_frames: float) -> bool:
    """Phân biệt camera trực tiếp với file, kể cả file được phục vụ qua HTTP."""
    source = urlsplit(str(src))
    scheme = source.scheme.lower()
    if scheme in {"rtsp", "rtsps", "rtmp", "rtmps", "udp", "tcp", "srt"}:
        return True
    if scheme in {"", "file"}:
        return False

    path = source.path.lower()
    if path.endswith((".mjpg", ".mjpeg", ".m3u8", ".mpd")):
        return True
    if path.endswith((".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v", ".mpeg", ".mpg", ".wmv")):
        return False

    # Một số MJPEG server trả về số frame rất lớn khi không biết độ dài.
    return not (0 < total_frames < 100_000_000)


# Only the browser preview is resized. Keep source coordinates for tracking,
# stop lines, OCR, evidence and trajectory drawing, including 4:3 video files.
_PREVIEWS = {"grid": (640, 74), "focus": (1280, 82)}


def _preview(frame, view, quality):
    if view not in _PREVIEWS:
        return frame, quality
    max_width, max_quality = _PREVIEWS[view]
    h, w = frame.shape[:2]
    if w > max_width:
        target = (max_width, max(1, round(h * max_width / w)))
        frame = cv2.resize(frame, target, interpolation=cv2.INTER_LINEAR)
    return frame, min(quality, max_quality)


def _frame_period(cap, live, fps, view):
    # Never discard frames or reconnect at EOF to hit a target rate.
    rate = max(1, fps)
    if view in _PREVIEWS:
        rate = min(rate, 30)
    if not live:
        source_rate = cap.get(cv2.CAP_PROP_FPS)
        if source_rate and math.isfinite(source_rate) and source_rate >= 1:
            rate = min(rate, source_rate)
    return 1.0 / rate


def generate_mjpeg(
    src: str,
    fps: Optional[int] = None,
    jpeg_quality: Optional[int] = None,
    enable_detection: bool = True,
    camera_id: Optional[str] = None,
    camera_name: Optional[str] = None,
    location: Optional[str] = None,
    enable_violation_detection: bool = True,
    stopline: Optional[dict] = None,
    metrics: Optional[StreamMetricsHandle] = None,
    view: str = "native",
) -> Generator[bytes, None, None]:
    """
    Generator tạo MJPEG stream từ nguồn RTSP/HTTP với YOLO detection

    Args:
        src: URL nguồn video
        fps: FPS mục tiêu, mặc định lấy từ settings
        jpeg_quality: Chất lượng JPEG (10-95), mặc định lấy từ settings
        enable_detection: Bật/tắt YOLO detection
        stopline: Stopline dict với 'y' position (pixel)
        camera_id: ID camera (để lưu violations)
        camera_name: Tên camera
        location: Vị trí camera
        enable_violation_detection: Bật/tắt phát hiện vi phạm

    Yields:
        Bytes của multipart MJPEG stream
    """
    # Sử dụng giá trị mặc định từ settings nếu không được truyền vào
    if fps is None:
        fps = settings.STREAM_DEFAULT_FPS
    if jpeg_quality is None:
        jpeg_quality = settings.STREAM_DEFAULT_QUALITY

    # Chuẩn bị các tham số
    boundary = b"--frame"

    detector = None
    if enable_detection:
        try:
            detector = get_yolo_detector()
        except Exception as e:
            logger.warning(f"YOLO init failed: {e}")

    cap = open_capture(src)

    mongo_service = get_mongodb_service() if camera_id else None
    stopline_y_pixels: Optional[float] = None
    evidence = None
    sliced = SlicedDetector()

    if cap is None:
        if metrics is not None:
            metrics.finish("error")
        logger.error("Không thể mở nguồn video, trả về frame rỗng")
        # Yield empty frame để client có thể xử lý lỗi
        yield boundary + b"\r\nContent-Type: image/jpeg\r\n\r\n" + b"" + b"\r\n"
        return

    try:
        try:
            total_frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        except (TypeError, ValueError, OverflowError, cv2.error):
            total_frames = 0
        is_live_source = _is_live_source(src, total_frames)
        # Object tracker cho camera này
        object_tracker = None
        if enable_detection and camera_id:
            tracker_args = dict(
                iou_threshold=settings.TRACKER_IOU_THRESHOLD,
                max_age=settings.TRACKER_MAX_AGE,
                min_hits=settings.TRACKER_MIN_HITS,
                center_distance_threshold=settings.TRACKER_CENTER_DISTANCE_PX,
                init_grace_frames=settings.TRACKER_INIT_GRACE_FRAMES
            )
            object_tracker = (get_tracker(camera_id, **tracker_args) if is_live_source
                              else ObjectTracker(**tracker_args))
            logger.info(f"✓ Object tracker initialized for camera {camera_id} (IOU={settings.TRACKER_IOU_THRESHOLD}, min_hits={settings.TRACKER_MIN_HITS})")
        else:
            logger.warning(f"⚠️  Object tracker NOT initialized - enable_detection={enable_detection}, camera_id={camera_id}")

        # Trajectory tracker & drawer
        trajectory_tracker = None
        trajectory_drawer = None
        if settings.TRAJECTORY_ENABLED and camera_id:
            trajectory_factory = get_trajectory_tracker if is_live_source else TrajectoryTracker
            trajectory_tracker = trajectory_factory(
                camera_id,
                max_trajectory_points=settings.TRAJECTORY_MAX_POINTS,
                cleanup_timeout=settings.TRAJECTORY_CLEANUP_TIMEOUT
            )
            trajectory_drawer = get_trajectory_drawer(
                line_thickness=settings.TRAJECTORY_LINE_THICKNESS,
                point_radius=settings.TRAJECTORY_POINT_RADIUS,
                arrow_length=settings.TRAJECTORY_ARROW_LENGTH,
                show_speed=settings.TRAJECTORY_SHOW_SPEED,
                show_track_id=settings.TRAJECTORY_SHOW_TRACK_ID,
                fade_effect=False,  # TẮT fade để tránh ghosting
                speed_in_kmh=settings.TRAJECTORY_SPEED_IN_KMH,
                pixels_per_meter=settings.PIXELS_PER_METER
            )
            trajectory_drawer.pixels_per_meter = settings.PIXELS_PER_METER

        # A new file playback has its own tracking and recording state.
        # Zoom only changes JPEG output and keeps this generator alive.
        reverse = ReverseMotion() if src == "http://192.0.2.12:8080/cam4.avi" else None
        writer = None
        if enable_violation_detection and camera_id and object_tracker:
            writer = PassageWriter(camera_id, camera_name, location, file_source=not is_live_source,
                                   trajectory_tracker=trajectory_tracker)
            passage_gate = PassageGate()
            helmet_recorder = NoHelmetViolationRecorder(writer)
            evidence = writer.evidence = Evidence(writer.service.base_url)

        period = _frame_period(cap, is_live_source, fps, view)
        next_send = None
        source_fps = cap.get(cv2.CAP_PROP_FPS) or fps
        if not math.isfinite(source_fps) or source_fps < 1:
            source_fps = fps
        presentation = -1.0
        source_description = "trực tiếp" if is_live_source else "file video"
        logger.info(f"Nguồn: {source_description}")
        # File cần đọc đủ các frame để giữ được khung cuối khi kết thúc.
        skip_frames = 2 if is_live_source else 0
        frame_count = 0
        detection_frame_counter = 0
        # DETECT MỌI FRAME (theo yêu cầu user - không bỏ frame)
        DETECTION_SKIP_FRAMES = 0
        consecutive_errors = 0
        MAX_CONSECUTIVE_ERRORS = 10

        # Reset tracker ID khi không có xe trong một khoảng thời gian
        idle_no_vehicle_frames = 0
        idle_frames_threshold = max(1, int((fps or settings.STREAM_DEFAULT_FPS) * max(0.1, settings.TRACKER_RESET_IDLE_SECONDS)))

        while True:
            processing_started = time.perf_counter()
            # TỐI ƯU: Clear buffer - grab và bỏ frame cũ để catch up real-time
            # Giảm lag bằng cách bỏ qua frame cũ trong buffer
            if skip_frames > 0:
                for _ in range(skip_frames):
                    cap.grab()

            ret, frame = cap.read()
            frame_count += 1

            if not ret:
                if not is_live_source:
                    logger.info("🏁 Video đã hết, dừng stream")
                    if metrics is not None:
                        metrics.finish("ended")
                    yield boundary + b"--\r\n"
                    break

                if metrics is not None:
                    metrics.set_state("stalled")
                consecutive_errors += 1

                # Chỉ log mỗi 5 lỗi để giảm spam
                if consecutive_errors % 5 == 0 or consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    logger.warning(f"Không đọc được frame (lỗi liên tiếp: {consecutive_errors}/{MAX_CONSECUTIVE_ERRORS})")

                # Nếu lỗi liên tiếp quá nhiều, thử reconnect
                if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    logger.error("⚠️ Reconnecting stream...")
                    if metrics is not None:
                        metrics.set_state("reconnecting")
                    if evidence:
                        evidence.close()
                    if writer and hasattr(writer, "red_gate"):
                        writer.red_gate.reset()
                    cap.release()
                    time.sleep(1.0)
                    cap = open_capture(src)
                    if cap is None:
                        logger.error("❌ Reconnect failed")
                        if metrics is not None:
                            metrics.finish("error")
                        break
                    logger.info("✅ Reconnect OK")
                    consecutive_errors = 0
                    continue

                time.sleep(0.1)  # Tăng delay khi lỗi
                continue

            # Reset error counter khi đọc frame thành công
            consecutive_errors = 0

            # Validate frame trước khi xử lý (sử dụng hàm utility)
            is_valid, dimensions = validate_frame(frame)
            if not is_valid:
                continue

            if stopline and stopline_y_pixels is None:
                stopline_y_pixels = normalize_stopline_y(stopline, frame.shape[0])

            # Initialize vehicle count
            vehicle_count = 0

            # YOLO detection (skip mỗi N frame để tối ưu hiệu năng)
            detections = []
            rules = {}
            if detector is not None and enable_detection:
                # Detect mỗi (DETECTION_SKIP_FRAMES + 1) frame
                # ByteTrack sẽ interpolate tracking giữa các detection
                should_detect = (detection_frame_counter % (DETECTION_SKIP_FRAMES + 1) == 0)
                detection_frame_counter += 1

                if should_detect:
                    try:
                        # Sử dụng hàm utility để chuẩn bị frame detection
                        detection_width = settings.STREAM_DETECTION_WIDTH
                        det_frame, scale_back = prepare_detection_frame(frame, detection_width)

                        # Lấy minConfidence từ camera detection_rules (nếu có), mặc định dùng từ settings
                        min_confidence = None
                        if mongo_service and camera_id:
                            try:
                                camera = mongo_service.get_camera(camera_id, for_stream=True)
                                rules = (camera or {}).get("detection_rules") or {}
                                if rules.get("minConfidence") is not None:
                                    min_confidence = float(rules["minConfidence"])
                            except (TypeError, ValueError):
                                logger.debug("Invalid camera confidence, using default")

                        # Detect trên frame đã chuẩn bị với minConfidence từ camera (nếu có)
                        detections = detector.detect(det_frame, conf=min_confidence)

                        # Scale bbox về kích thước frame gốc
                        scale_bboxes_back(detections, scale_back)
                        detections = sliced.apply(detector, frame, detections, rules, frame_count, min_confidence)
                        if metrics is not None:
                            metrics.sahi(sliced.state, sliced.tiles, sliced.passes)

                        # Log detection mỗi 120 frames
                        if frame_count % 120 == 0:
                            vehicle_dets = [d for d in detections if d["class_name"] in VEHICLE_CLASSES]
                            logger.info(f"Frame {frame_count}: {len(vehicle_dets)} vehicles")

                    except Exception as e:
                        logger.error(f"Lỗi khi detect: {e}")
                        detections = []

            # Object tracking: Gán track_id CHỈ cho VEHICLES (không track license_plate, helmet, no_helmet, traffic_lights)
            if object_tracker:
                # Chỉ track vehicles chính (xe)
                vehicles_to_track = [d for d in detections if d["class_name"] in VEHICLE_CLASSES]

                if vehicles_to_track:
                    tracked_vehicles = object_tracker.update(vehicles_to_track)

                    for det, tracked in zip(vehicles_to_track, tracked_vehicles):
                        det["track_id"] = tracked["track_id"]
                    tracked_count = len(tracked_vehicles)

                    # Cập nhật trajectory tracker TRƯỚC khi check violation
                    # Đảm bảo trajectory có đủ điểm để tính tốc độ
                    if trajectory_tracker:
                        for det in vehicles_to_track:
                            track_id = det.get("track_id")
                            bbox = det.get("bbox")
                            if track_id is None or not bbox or len(bbox) != 4:
                                continue
                            # Update trajectory với điểm mới từ frame hiện tại
                            trajectory_tracker.update(
                                track_id,
                                (bbox[0], bbox[1], bbox[2], bbox[3])
                            )

                    # Log tracking mỗi 120 frames
                    if frame_count % 120 == 0:
                        logger.info(f"Frame {frame_count}: {tracked_count} tracked")

                    vehicle_count = tracked_count
                else:
                    # Không có xe trong frame này, vẫn gọi update([]) để tăng bộ đếm miss
                    object_tracker.update([])
                    vehicle_count = 0

            # Cơ chế reset tracker khi không có xe trong một khoảng liên tiếp (để giải phóng bộ nhớ)
            if object_tracker:
                if vehicle_count == 0:
                    idle_no_vehicle_frames += 1
                else:
                    idle_no_vehicle_frames = 0

                if settings.TRACKER_RESET_ON_IDLE and idle_no_vehicle_frames >= idle_frames_threshold:
                    logger.info("🔄 Không có phương tiện trong một thời gian, reset tracker để giải phóng bộ nhớ")
                    try:
                        object_tracker.reset()
                    except Exception as _:
                        pass
                    # Dọn trajectory cùng lúc để không vẽ vệt cũ
                    try:
                        if trajectory_tracker:
                            trajectory_tracker.clear()
                    except Exception:
                        pass
                    idle_no_vehicle_frames = 0

            # Chủ động loại bỏ trajectory đã hết hạn để tránh hiển thị "vệt ma"
            if trajectory_tracker:
                prune_window = max(settings.TRAJECTORY_ACTIVE_SECONDS * 2.0, 1.0)
                trajectory_tracker.prune_inactive(prune_window)

            # Không filter ROI - detect tất cả xe
            detections_to_draw = detections

            # Collect rules first. One track can match several in the same frame.
            if writer:
                evidence.observe(frame, detections_to_draw)
                if reverse is not None and (frame_count - 1) % 5 == 0:
                    try:
                        reverse.process(frame, detections_to_draw, writer)
                    except cv2.error:
                        logger.exception("Không ước lượng được chuyển động nền")
                if stopline:
                    passage_gate.process(frame, detections_to_draw, stopline, writer)
                    process_stopline_violations(frame=frame, detections=detections_to_draw,
                                                stopline=stopline, writer=writer,
                                                trajectory_tracker=trajectory_tracker, rules=rules)
                if detections_to_draw:
                    try:
                        if rules.get("enableHelmetCheck", True):
                            helmet_recorder.process(detections_to_draw)
                    except Exception:
                        logger.exception("Lỗi kiểm tra mũ bảo hiểm")
                    writer.flush(frame, detections_to_draw)

            # cap.read() owns this frame. All evidence handlers above have finished.
            frame_display = frame

            # Vẽ detections - CHỈ vẽ detections TRONG ROI
            if detector and detections_to_draw:
                frame_display = detector.draw_detections(frame_display, detections_to_draw)
            update_vehicle_count(src, vehicle_count)
            if frame_count % 100 == 0 and detections:
                density_info = get_vehicle_density_info(vehicle_count)

            # Vẽ trajectory sau khi có track và detection
            if trajectory_tracker and trajectory_drawer:
                frame_display = trajectory_drawer.draw_all_trajectories(
                    frame_display,
                    trajectory_tracker,
                    active_only=True,
                    active_seconds=settings.TRAJECTORY_ACTIVE_SECONDS,
                    stopline_y=stopline_y_pixels,
                    pixels_per_meter=settings.PIXELS_PER_METER,
                )

            # Vẽ thông tin vị trí và thời gian ở góc trái trên
            if location or camera_name:
                # Vị trí (dòng 1)
                text_location = location or camera_name or "Unknown"
                cv2.putText(
                    frame_display,
                    text_location,
                    (10, 30),  # Góc trái trên, cách lề 10px, dòng 1
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,  # Font size
                    (255, 255, 255),  # Màu trắng
                    2,  # Độ dày
                    cv2.LINE_AA
                )

                # Thời gian (dòng 2) - Giờ Việt Nam (UTC+7)
                vietnam_tz = timezone(timedelta(hours=7))
                current_time = datetime.now(vietnam_tz).strftime("%d-%m-%Y %H:%M:%S")
                cv2.putText(
                    frame_display,
                    current_time,
                    (10, 60),  # Dòng 2, cách dòng 1 khoảng 30px
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA
                )

            # Validate frame một lần nữa sau detection
            if frame_display is None or frame_display.size == 0:
                logger.warning("Frame bị invalid sau detection, bỏ qua")
                continue

            if evidence:
                try:
                    pts = time.monotonic() if is_live_source else cap.get(cv2.CAP_PROP_POS_MSEC)/1000
                    if not math.isfinite(pts) or pts <= presentation:
                        pts = max(0, presentation + (1+skip_frames)/source_fps)
                    presentation = pts
                    evidence.push(frame_display, pts)
                except Exception:
                    logger.exception("Không lấy được mẫu video minh chứng")

            # Encode frame thành JPEG với error handling tốt hơn
            current_view = metrics.view(view) if metrics is not None else view
            frame_display, quality = _preview(frame_display, current_view, jpeg_quality)
            encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)]

            try:
                ok, buffer = cv2.imencode(".jpg", frame_display, encode_params)

                if not ok or buffer is None:
                    logger.warning("Không thể encode frame, bỏ qua")
                    continue
            except Exception as e:
                logger.error(f"Lỗi khi encode frame: {e}")
                continue

            jpg_bytes: bytes = buffer.tobytes()

            # Keep processing separate from the ASGI send/network wait.
            chunk = (
                boundary
                + b"\r\nContent-Type: image/jpeg"
                + b"\r\nContent-Length: " + str(len(jpg_bytes)).encode()
                + b"\r\n\r\n"
                + jpg_bytes
                + b"\r\n"
            )
            # Pace output without an accumulating frame queue. Processing and
            # ASGI backpressure already consume part (or all) of the interval.
            ready = time.perf_counter()
            if next_send is not None and ready < next_send:
                time.sleep(next_send - ready)
            next_send = time.perf_counter() + period
            if metrics is not None:
                height, width = frame_display.shape[:2]
                metrics.frame_ready(len(jpg_bytes), int(width), int(height),
                                    (ready - processing_started) * 1000)
            yield chunk

    except GeneratorExit:
        pass
    except Exception as e:
        if metrics is not None:
            metrics.finish("error")
        logger.error(f"Lỗi trong quá trình streaming: {e}")
    finally:
        if evidence:
            evidence.close()
        if metrics is not None:
            metrics.finish("stopped")
        try:
            cap.release()
        except Exception:
            pass

"""
Streaming API - MJPEG streaming từ RTSP/HTTP với YOLO detection
"""

from typing import Literal, Optional

from fastapi import APIRouter, Query, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from ...core.streaming.mjpeg import generate_mjpeg
from ...core.streaming.metrics import STREAM_ID_PATTERN, send_with_metrics, stream_metrics, valid_stream_id
from ..clients.mongodb_service import get_mongodb_service
from ...utils.logger import app_logger as logger
from ...core.analysis.density import get_vehicle_density_info, get_vehicle_count


router = APIRouter()


class MeasuredStreamingResponse(StreamingResponse):
    """Measure successful server sends and finish metrics on disconnect."""
    def __init__(self, content, metrics, **kwargs):
        self._metrics = metrics
        self._producer = content
        super().__init__(content, **kwargs)

    async def __call__(self, scope, receive, send):
        async def measured_send(message):
            try:
                await send_with_metrics(send, message, self._metrics)
            except (OSError, ClientDisconnect):
                self._metrics.finish("stopped")
                raise
        try:
            await super().__call__(scope, receive, measured_send)
        except ClientDisconnect:
            self._metrics.finish("stopped")
            raise
        except Exception:
            self._metrics.finish("error")
            raise
        finally:
            self._metrics.finish("stopped")
            try:
                self._producer.close()
            except (ValueError, RuntimeError):
                # A thread blocked in capture/inference may still be finishing.
                pass


@router.get("/stream")
def stream(
    rtsp: Optional[str] = Query(None, alias="src", description="URL nguồn RTSP/HTTP"),
    camera: Optional[str] = None,
    fps: Optional[int] = Query(None, ge=1, le=60, description="FPS mục tiêu (None = dùng settings)"),
    quality: Optional[int] = Query(None, ge=10, le=95, description="Chất lượng JPEG (None = dùng settings)"),
    view: Literal["native", "grid", "focus"] = Query("native"),
    detection: bool = Query(True, description="Bật/tắt YOLO detection"),
    stream_id: Optional[str] = Query(None, min_length=8, max_length=80,
                                     pattern=STREAM_ID_PATTERN,
                                     description="Mã riêng cho kết nối MJPEG để đọc số đo hiệu năng")
):
    """
    Endpoint trả về MJPEG stream từ RTSP/HTTP source

    Headers để tránh timeout:
    - Connection: keep-alive
    - Keep-Alive: timeout=300

    MJPEG stream từ nguồn RTSP/HTTP với YOLO detection (via API)
    """
    if not rtsp:
        logger.warning("Thiếu tham số 'src' (RTSP URL)")
        raise HTTPException(
            status_code=400,
            detail="Thiếu tham số 'src' (URL RTSP/HTTP)"
        )

    if stream_id is not None and not valid_stream_id(stream_id):
        raise HTTPException(status_code=422, detail="stream_id không hợp lệ")
    metrics = stream_metrics.begin(stream_id, view) if stream_id is not None else None
    try:
        logger.info(f"Bắt đầu stream (view={view}, fps={fps}, quality={quality}, detection={detection})")

        # Lấy camera info từ MongoDB API (only stopline)
        stopline = None
        camera_id = None
        camera_name = None
        location = None
        try:
            service = get_mongodb_service()
            cameras = service.get_cameras()

            # Find camera by RTSP URL
            camera_doc = next((cam for cam in cameras if cam.get('rtsp') == rtsp and (not camera or cam.get('id') == camera)), None)

            if camera_doc:
                logger.info("Tìm thấy cấu hình camera")
                camera_id = camera_doc.get('id')
                camera_name = camera_doc.get('name')
                location = camera_doc.get('location')

                regions = camera_doc.get('regions') or {}
                raw_stopline = regions.get('stopLine')
                if isinstance(raw_stopline, list) and len(raw_stopline) > 0 and isinstance(raw_stopline[0], dict) and 'y' in raw_stopline[0]:
                    y_value = float(raw_stopline[0]['y'])
                    stopline = {"y": y_value, "is_normalized": (0 <= y_value <= 1), "points": raw_stopline[:2]}
                    logger.info(f"✓ Đã load stopline: y={y_value:.3f}, normalized={stopline['is_normalized']}")
                elif isinstance(raw_stopline, dict) and 'y' in raw_stopline:
                    y_value = float(raw_stopline['y'])
                    stopline = {"y": y_value, "is_normalized": (0 <= y_value <= 1)}
                    logger.info(f"✓ Đã load stopline (dict): y={y_value:.3f}")
                else:
                    logger.info(f"⚠️  Camera {camera_id} KHÔNG có stopLine")
            else:
                logger.warning("Không tìm thấy cấu hình cho nguồn video")
        except Exception as e:
            logger.warning(f"Không thể load camera info từ DB: {e}")

        generator = generate_mjpeg(
            src=rtsp,
            fps=fps,
            jpeg_quality=quality,
            enable_detection=detection,
            stopline=stopline,
            camera_id=camera_id,
            camera_name=camera_name,
            location=location,
            enable_violation_detection=True,
            metrics=metrics,
            view=view,
        )

        response_class = MeasuredStreamingResponse if metrics is not None else StreamingResponse
        response_options = {"metrics": metrics} if metrics is not None else {}
        return response_class(
            generator, **response_options,
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Connection": "keep-alive",
                "Keep-Alive": "timeout=300, max=1000",
                "X-Accel-Buffering": "no"  # Disable nginx buffering
            }
        )

    except Exception as e:
        if metrics is not None:
            metrics.finish("error")
        logger.error(f"Lỗi khi tạo stream: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Không thể stream: {str(e)}"
        )


@router.put("/stream/view")
def change_stream_view(
    view: Literal["grid", "focus"],
    stream_id: str = Query(..., min_length=8, max_length=80, pattern=STREAM_ID_PATTERN),
    revision: int = Query(..., ge=1),
):
    """Change JPEG output only. Leave capture, tracking and file position intact."""
    if not stream_metrics.set_view(stream_id, view, revision):
        raise HTTPException(status_code=404, detail="Luồng xem trước không hoạt động")
    return {"ok": True}


@router.get("/stream/metrics")
def get_stream_metrics(stream_id: str = Query(..., min_length=8, max_length=80,
                                             pattern=STREAM_ID_PATTERN)):
    """Server output rates and frame processing time, never end-to-end latency."""
    if not valid_stream_id(stream_id):
        raise HTTPException(status_code=422, detail="stream_id không hợp lệ")
    return JSONResponse(stream_metrics.snapshot(stream_id),
                        headers={"Cache-Control": "no-store"})


@router.get("/stream/density")
def get_stream_density(src: str = Query(..., description="URL nguồn RTSP/HTTP")):
    """
    Lấy mật độ phương tiện hiện tại của stream

    Returns:
        {
            "count": 5,
            "level": "low" | "medium" | "high",
            "description": "Thưa"
        }
    """
    try:
        vehicle_count = get_vehicle_count(src)
        return get_vehicle_density_info(vehicle_count)
    except Exception as e:
        logger.error(f"Lỗi lấy density: {e}")
        raise HTTPException(status_code=500, detail=str(e))

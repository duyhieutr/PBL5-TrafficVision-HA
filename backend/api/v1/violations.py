"""
Violations API - Endpoints cho quản lý vi phạm giao thông (Proxy to MongoDB API)
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
import os
import re
import requests
from fastapi import Request, APIRouter, Query, HTTPException
from ..clients.mongodb_service import get_mongodb_service
from ...utils.logger import app_logger as logger
import httpx
import asyncio
import base64
from threading import BoundedSemaphore
import cv2
import numpy as np
from fastapi.responses import Response


router = APIRouter()
_thumbnail_slots = BoundedSemaphore(2)


@router.get("/violations")
def get_violations(
    camera_id: Optional[str] = Query(None, description="Filter theo camera ID"),
    status: Optional[str] = Query(None, description="Filter theo trạng thái"),
    limit: int = Query(10000, ge=1, le=50000, description="Số lượng tối đa (mặc định 10000 để lấy toàn bộ)"),
    offset: int = Query(0, ge=0, description="Offset phân trang"),
    include_images: bool = Query(False, description="Kèm ảnh gốc; danh sách chỉ cần metadata")
):
    """
    Lấy danh sách phát hiện vi phạm giao thông (proxy to MongoDB API)
    """
    try:
        service = get_mongodb_service()
        result = service.get_violations_page(
            status=status,
            camera_id=camera_id,
            limit=limit,
            offset=offset,
            include_images=include_images
        )
        if result is None:
            raise HTTPException(status_code=503, detail="Không tải được danh sách vi phạm")
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Lỗi get violations: {e}")
        raise HTTPException(status_code=500, detail=f"Lỗi server: {str(e)}")


@router.get("/violations/{violation_id}")
def get_violation_detail(violation_id: str):
    """
    Lấy chi tiết một vi phạm theo ID
    """
    violation = get_mongodb_service().get_violation(violation_id)
    if violation is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy hồ sơ vi phạm")
    return {"success": True, "violation": violation}


@router.get("/violations/{violation_id}/thumbnail")
def get_violation_thumbnail(violation_id: str):
    """Giới hạn giải mã đồng thời, trả JPEG nhỏ cho các dòng đang hiển thị."""
    with _thumbnail_slots:
        violation = get_mongodb_service().get_violation(violation_id)
        if violation is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy hồ sơ vi phạm")
        images = violation.get("images") or {}
        source = images.get("full_frame") or images.get("vehicle_crop")
        if not source:
            raise HTTPException(status_code=404, detail="Hồ sơ chưa có ảnh")
        try:
            encoded = base64.b64decode(source.split(",", 1)[-1], validate=True)
            image = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_REDUCED_COLOR_4)
            if image is None:
                raise ValueError("Không giải mã được ảnh")
            height, width = image.shape[:2]
            scale = min(1.0, 240 / max(height, width))
            if scale < 1:
                image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))))
            ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 65])
            if not ok:
                raise ValueError("Không mã hóa được ảnh")
        except (ValueError, cv2.error) as exc:
            raise HTTPException(status_code=422, detail="Ảnh minh chứng không hợp lệ") from exc
        return Response(content=jpeg.tobytes(), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=60"})


@router.get("/violations/stats")
def get_violations_stats(
    camera_id: Optional[str] = Query(None, description="Filter theo camera ID"),
    days: int = Query(7, ge=1, le=365, description="Số ngày gần đây")
):
    """
    Lấy thống kê vi phạm theo camera và thời gian: implement in MongoDB API)
    """
    raise HTTPException(status_code=501, detail="Not implemented yet - use MongoDB API directly")


async def send_discord_notification(violation_data: dict):
    """
    Gửi thông báo vi phạm qua Discord webhook (N8N)
    """
    try:
        webhook_url = os.getenv("DISCORD_WEBHOOK_URL")
        if not webhook_url:
            return

        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                webhook_url,
                json=violation_data
            )

            if response.status_code == 200:
                logger.info(f"Đã gửi Discord: {violation_data.get('track_id')}")
                return True
            else:
                logger.warning(f"Discord webhook failed: {response.status_code}")
                return False

    except Exception as e:
        logger.error(f"Lỗi gửi Discord: {e}")
        return False


@router.put("/violations/{track_id}")
async def update_violation(track_id: str, update_data: dict):
    """
    Cập nhật violation theo track_id (proxy to MongoDB API)
    Tự động gửi thông báo Discord khi status='confirmed'
    """
    try:
        service = get_mongodb_service()
        success = service.update_violation(track_id, update_data)

        if success:
            logger.debug(f"Cập nhật violation: track_id={track_id}")

            # Nếu update status thành 'confirmed', gửi thông báo Discord
            if update_data.get('status') == 'confirmed':
                try:
                    # Lấy thông tin đầy đủ của violation để gửi Discord
                    violation = service.get_violation(track_id)

                    if violation:
                        # Gửi Discord notification (không block response)
                        asyncio.create_task(send_discord_notification(violation))
                        logger.debug(f"Queue Discord notification: track_id={track_id}")

                except Exception as discord_error:
                    # Không làm fail toàn bộ request nếu Discord fail
                    logger.warning(f"Lỗi gửi Discord: {discord_error}")

            return {"success": True, "updated": track_id}
        else:
            raise HTTPException(status_code=404, detail="Violation not found or update failed")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Lỗi update violation: {e}")
        raise HTTPException(status_code=500, detail=f"Lỗi server: {str(e)}")


@router.get("/violations/{oid}/clip")
def violation_clip(oid: str, request: Request):
    if not re.fullmatch(r"[a-fA-F0-9]{24}", oid):
        raise HTTPException(404, "Không tìm thấy hồ sơ")
    try:
        url = get_mongodb_service().base_url + f"/v1/violations/{oid}/clip"
        result = requests.get(url, timeout=(2,6))
        if result.status_code == 404:
            raise HTTPException(404,"Chưa có video")
        result.raise_for_status()
    except requests.RequestException:
        raise HTTPException(503,"Kho video chưa sẵn sàng")
    data = result.content
    size = len(data)
    headers = {"Accept-Ranges":"bytes","Cache-Control":"private, no-store"}
    interval = request.headers.get("range")
    if not interval:
        return Response(data, media_type="video/mp4", headers=headers)
    match = re.fullmatch(r"bytes=(\d{0,16})-(\d{0,16})", interval)
    if match and any(match.groups()):
        start, end = match.groups()
        first = int(start) if start else max(0, size-int(end))
        last = min(int(end), size-1) if start and end else size-1
        if 0 <= first <= last < size:
            headers["Content-Range"] = f"bytes {first}-{last}/{size}"
            return Response(data[first:last+1], status_code=206, media_type="video/mp4", headers=headers)
    return Response(status_code=416, headers={"Content-Range":f"bytes */{size}"})

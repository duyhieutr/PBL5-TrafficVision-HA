"""
MongoDB API Service - Gọi MongoDB Service Qua HTTP
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import time
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
from ...config.config import settings
from ...utils.logger import app_logger as logger
from .base_service import BaseAPIService


class MongoDBService(BaseAPIService):
    """Service để gọi MongoDB API"""

    def __init__(self):
        super().__init__(
            base_url=settings.MONGO_API_URL,
            timeout=10,
            service_name="MongoDB"
        )
        self._camera_cache: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
        self._camera_cache_ttl = float(settings.MONGO_CAMERA_CACHE_TTL or 0.0)

        self._cache_lock = Lock()
        self._refreshing = set()
        self._retry_after = {}
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="camera-rules")

    def get_cameras(self) -> List[Dict[str, Any]]:
        """Only a successful empty list should remove all tiles in the browser."""
        result = self._get("/v1/cameras")
        if not result or not isinstance(result.get("cameras"), list):
            raise ConnectionError("Camera service unavailable")
        cameras = result["cameras"]
        if self._camera_cache_ttl > 0:
            expires = time.monotonic() + self._camera_cache_ttl
            with self._cache_lock:
                self._camera_cache = {item["id"]: (expires, item) for item in cameras if item.get("id")}
                self._retry_after.clear()
        return cameras

    def _refresh_rules(self, camera_id, previous):
        try:
            result = self._get(f"/v1/cameras/{camera_id}")
            camera = result.get("camera") if result else None
            with self._cache_lock:
                # Discard stale replies after edits or a newer list refresh.
                if self._camera_cache.get(camera_id) is previous and camera is not None:
                    self._camera_cache[camera_id] = time.monotonic() + self._camera_cache_ttl, camera
        finally:
            with self._cache_lock:
                self._refreshing.discard(camera_id)

    def get_camera(self, camera_id: str, *, for_stream=False) -> Optional[Dict[str, Any]]:
        """Use the last known rules during a short background refresh on the video path."""
        ttl = self._camera_cache_ttl
        if ttl > 0:
            with self._cache_lock:
                cached = self._camera_cache.get(camera_id)
                now = time.monotonic()
                if cached and cached[0] > now:
                    return cached[1]
                if for_stream:
                    # Bound both concurrency and queue length. A slow Mongo API
                    # should not consume seconds from every frame.
                    if (camera_id not in self._refreshing and len(self._refreshing) < 8
                            and now >= self._retry_after.get(camera_id, 0)):
                        self._retry_after = {k: v for k, v in self._retry_after.items() if v > now}
                        self._retry_after[camera_id] = now + min(2, ttl)
                        self._refreshing.add(camera_id)
                        self._workers.submit(self._refresh_rules, camera_id, cached)
                    if cached and now - cached[0] < 10:
                        return cached[1]
                    return None

        result = self._get(f"/v1/cameras/{camera_id}")
        camera = result.get("camera") if result else None
        if ttl > 0 and camera is not None:
            with self._cache_lock:
                self._camera_cache[camera_id] = time.monotonic() + ttl, camera
        return camera

    def create_or_update_camera(self, camera_data: Dict[str, Any]) -> bool:
        """Tạo hoặc cập nhật camera"""
        result = self._post("/v1/cameras", camera_data)
        success = result is not None and result.get("success", False)
        if success:
            self._invalidate_camera_cache()
        return success

    def update_camera_regions(self, camera_id: str, regions: Dict[str, Any]) -> bool:
        """Cập nhật regions (ROI, stopline) cho camera"""
        updated = self._put(f"/v1/cameras/{camera_id}/regions", regions)
        if updated:
            self._invalidate_camera_cache(camera_id)
        return bool(updated)

    def update_camera_detection_rules(self, camera_id: str, rules: Dict[str, Any]) -> bool:
        """Cập nhật detection rules cho camera"""
        result = self._put(f"/v1/cameras/{camera_id}/detection-rules", rules)
        success = result is not None and result.get("success", False)
        if success:
            self._invalidate_camera_cache(camera_id)
        return success

    def delete_camera(self, camera_id: str) -> bool:
        """Xóa camera"""
        deleted = self._delete(f"/v1/cameras/{camera_id}")
        if deleted:
            self._invalidate_camera_cache(camera_id)
        return deleted

    def record_violation(self, violation: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """One idempotent write, including all newly detected tags."""
        return self._post("/v1/violations/record", violation)

    def retract_red_light(self, camera_id: str, track_id: str) -> bool:
        result = self._post(f"/v1/violations/{track_id}/retract-red-light",
                            {"camera_id": camera_id})
        return bool(result and result.get("success"))

    def get_violations(
        self,
        camera_id: Optional[str] = None,
        status: Optional[str] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 10000,
        offset: int = 0,
        include_images: bool = False
    ) -> List[Dict[str, Any]]:
        """Lấy metadata; dùng get_violation để đọc ảnh của từng hồ sơ."""
        result = self.get_violations_page(camera_id, status, start_time, end_time,
                                          limit, offset, include_images)
        return result.get("data", []) if result else []

    def get_violations_page(
        self,
        camera_id: Optional[str] = None,
        status: Optional[str] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 10000,  # Tăng limit mặc định để lấy toàn bộ
        offset: int = 0,
        include_images: bool = False
    ) -> Optional[Dict[str, Any]]:
        """Lấy một trang cùng tổng số hồ sơ, mặc định không kèm ảnh gốc."""
        params = {"limit": limit, "offset": offset, "include_images": include_images}

        if camera_id:
            params["camera_id"] = camera_id
        if status:
            params["status"] = status
        if start_time:
            params["start_time"] = start_time.isoformat()
        if end_time:
            params["end_time"] = end_time.isoformat()

        result = self._get("/v1/violations", params=params)
        return result

    def update_violation(self, track_id: str, update_data: Dict[str, Any]) -> bool:
        """Cập nhật violation theo track_id"""
        result = self._put(f"/v1/violations/{track_id}", update_data)
        return result is not None and result.get("success", False)

    def get_violation(self, track_id: str) -> Optional[Dict[str, Any]]:
        """Lấy violation theo track_id"""
        result = self._get(f"/v1/violations/{track_id}")
        return result.get("violation") if result else None

    def delete_violation(self, track_id: str) -> bool:
        """Xóa violation theo track_id"""
        result = self._delete(f"/v1/violations/{track_id}")
        return result is not None and result.get("success", False)

    def _invalidate_camera_cache(self, camera_id: Optional[str] = None) -> None:
        """Xóa cache camera theo ID hoặc toàn bộ"""
        with self._cache_lock:
            if camera_id:
                self._camera_cache.pop(camera_id, None)
                self._retry_after.pop(camera_id, None)
            else:
                self._camera_cache.clear()
                self._retry_after.clear()


# Singleton
_mongodb_service = None

def get_mongodb_service() -> MongoDBService:
    """Lấy MongoDB service instance"""
    global _mongodb_service
    if _mongodb_service is None:
        _mongodb_service = MongoDBService()
    return _mongodb_service

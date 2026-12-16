"""
MongoDB API Service - Database Gateway
API v1 với connection pooling và indexes

API Endpoints:
  GET  /health                       - Kiểm tra trạng thái service

  CAMERAS:
  GET    /v1/cameras                 - Danh sách cameras
  POST   /v1/cameras                 - Tạo camera mới
  GET    /v1/cameras/{id}            - Chi tiết camera
  PUT    /v1/cameras/{id}            - Cập nhật camera
  DELETE /v1/cameras/{id}            - Xóa camera
  PUT    /v1/cameras/{id}/regions    - Cập nhật stopline

  VIOLATIONS:
  GET  /v1/violations                - Danh sách vi phạm
  POST /v1/violations                - Tạo vi phạm mới
"""

import os
import logging
from hashlib import sha256
from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pymongo import MongoClient, ASCENDING, DESCENDING, ReadPreference
from bson import ObjectId, Binary
from fastapi import Request, Response, Query
from starlette.concurrency import run_in_threadpool
from pymongo.errors import OperationFailure
from pymongo.errors import DuplicateKeyError, PyMongoError
from pydantic import BaseModel, Field
from typing import List, Dict, Any, Optional
from fastapi import APIRouter
from datetime import datetime
from dotenv import load_dotenv

# Load .env file
load_dotenv()

# Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("mongo-service")

app = FastAPI(
    title="MongoDB API Service",
    version="2.0.0",
    description="API v1 - MongoDB gateway với connection pooling"
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Router cho API v1
router_v1 = APIRouter(prefix="/v1")

# MongoDB client with connection pooling
_client = None
_db = None


def get_db():
    """Get MongoDB database with connection pooling"""
    global _client, _db
    if _db is None:
        mongo_host = os.getenv("MONGO_HOST", "mongo")
        mongo_port = int(os.getenv("MONGO_PORT", "27017"))
        mongo_db = os.getenv("MONGO_DATABASE", "traffic")
        mongo_user = os.getenv("MONGO_USER", "admin")
        mongo_pass = os.getenv("MONGO_PASSWORD", "")

        connection_string = os.getenv("MONGO_URI") or f"mongodb://{mongo_user}:{mongo_pass}@{mongo_host}:{mongo_port}/"

        # Connection pooling configuration
        _client = MongoClient(
            connection_string,
            maxPoolSize=50,              # Max connections in pool
            minPoolSize=1,              # Min connections to maintain
            maxIdleTimeMS=45000,         # Close idle connections after 45s
            waitQueueTimeoutMS=2000,     # Wait max 5s for connection
            serverSelectionTimeoutMS=2000,  # Server selection timeout
            connectTimeoutMS=2000,      # Connection timeout
            socketTimeoutMS=5000, heartbeatFrequencyMS=2000        # Socket operation timeout
        )
        _db = _client[mongo_db]
        logger.info(f"✓ Connected to MongoDB: {mongo_user}@{mongo_host}:{mongo_port}/{mongo_db}")
        logger.info(f"✓ Connection pool: maxPoolSize=50, minPoolSize=10")

    return _db


async def create_indexes():
    """Create database indexes for performance"""
    try:
        db = get_db()

        # Cameras collection indexes
        cameras = db["cameras"]
        cameras.create_index([("id", ASCENDING)], unique=True)
        cameras.create_index([("active", ASCENDING)])
        logger.info("✓ Created cameras indexes")

        # Violations collection indexes
        violations = db["violations"]
        violations.create_index([("timestamp", DESCENDING)])
        violations.create_index([("camera_id", ASCENDING), ("timestamp", DESCENDING)])
        violations.create_index([("status", ASCENDING), ("timestamp", DESCENDING)])
        violations.create_index([("license_plate", ASCENDING)])
        logger.info("✓ Created violations indexes")

    except Exception as e:
        logger.error(f"Failed to create indexes: {e}")


@app.on_event("startup")
async def startup():
    """Connect to MongoDB and create indexes on startup"""
    get_db()
    await create_indexes()
    logger.info("🚀 MongoDB API Service ready!")


@app.get("/health")
async def health():
    """Health check"""
    try:
        db = get_db()
        db.command("ping")
        return {"status": "ok", "mongodb": "connected"}
    except Exception as e:
        return {"status": "error", "mongodb": str(e)}


# ===================== CAMERAS =====================

class Camera(BaseModel):
    id: str
    name: str
    rtsp: str  # Bắt buộc - URL RTSP stream
    location: Optional[str] = None
    active: Optional[bool] = True
    regions: Optional[Dict] = None  # {stopLine: [...]}


@router_v1.get("/cameras")
async def get_cameras():
    """Lấy danh sách tất cả cameras"""
    try:
        db = get_db()
        cameras = list(db.cameras.find({}, {"_id": 0}))
        return {"success": True, "cameras": cameras}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router_v1.get("/cameras/{camera_id}")
async def get_camera(camera_id: str):
    """Get camera by ID"""
    try:
        db = get_db()
        camera = db.cameras.find_one({"id": camera_id}, {"_id": 0})
        if not camera:
            raise HTTPException(status_code=404, detail="Camera not found")
        return {"success": True, "camera": camera}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router_v1.post("/cameras")
async def create_camera(camera: Dict[str, Any]):
    """Create new camera (accept any dict)"""
    try:
        db = get_db()
        camera["created_at"] = datetime.utcnow()

        # Upsert based on id
        camera_id = camera.get("id")
        if camera_id:
            db.cameras.update_one(
                {"id": camera_id},
                {"$set": camera},
                upsert=True
            )
            return {"success": True, "id": camera_id}
        else:
            result = db.cameras.insert_one(camera)
            return {"success": True, "id": str(result.inserted_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router_v1.put("/cameras/{camera_id}")
async def update_camera(camera_id: str, camera_data: Dict[str, Any]):
    """Update camera by ID (replace entire document)"""
    try:
        db = get_db()

        # Ensure id matches
        camera_data["id"] = camera_id

        # Remove fields we don't want to update
        camera_data.pop("_id", None)
        camera_data.pop("created_at", None)  # Keep original created_at

        result = db.cameras.replace_one(
            {"id": camera_id},
            camera_data,
            upsert=False
        )

        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Camera not found")

        return {"success": True, "updated": camera_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router_v1.delete("/cameras/{camera_id}")
async def delete_camera(camera_id: str):
    """Delete camera by ID"""
    try:
        db = get_db()
        result = db.cameras.delete_one({"id": camera_id})

        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Camera not found")

        return {"success": True, "deleted": camera_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router_v1.put("/cameras/{camera_id}/regions")
async def update_camera_regions(camera_id: str, regions: Dict[str, Any]):
    """Update camera regions (ROI, stopLine)"""
    try:
        db = get_db()

        # Update regions field
        result = db.cameras.update_one(
            {"id": camera_id},
            {"$set": {"regions": regions}}
        )

        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Camera not found")

        return {"success": True, "updated": camera_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router_v1.put("/cameras/{camera_id}/detection-rules")
async def update_camera_detection_rules(camera_id: str, rules: Dict[str, Any]):
    """Update camera detection rules"""
    try:
        db = get_db()

        # Update detection_rules field
        result = db.cameras.update_one(
            {"id": camera_id},
            {"$set": {"detection_rules": rules}}
        )

        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Camera not found")

        return {"success": True, "updated": camera_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ===================== VIOLATIONS =====================

# "detected" is a pending review status. Only actual rule matches are tags.
_TAG_PRIORITY = {"passage": 0, "wrong_way": 4, "no_helmet": 1, "speed_violation": 2, "red_light": 3}


def _fault_history(history):
    if not isinstance(history, list):
        return []
    return [e for e in history if isinstance(e, dict)
            and isinstance(e.get("type"), str) and e["type"] in _TAG_PRIORITY]


def _normalize_faults(data, *, writing=False):
    if "violation_tags" in data:
        raw = data["violation_tags"]
        if not isinstance(raw, list):
            raw = []
        tags = list(dict.fromkeys(t for t in raw if isinstance(t, str) and t in _TAG_PRIORITY))
        if writing and not tags:
            raise HTTPException(status_code=422, detail="At least one traffic violation is required")
        if writing and len(tags)>1:
            tags = [max(tags, key=_TAG_PRIORITY.get)]
        data["violation_tags"] = tags
    if data.get("violation_history") is not None:
        data["violation_history"] = _fault_history(data["violation_history"])
    return data


def _fault_filter():
    # Exclude old plain crossings and retracted faults before pagination/counting.
    return {"violation_tags": {"$in": list(_TAG_PRIORITY)}}


class Violation(BaseModel):
    timestamp: str
    camera_id: str
    camera_name: str
    location: str
    vehicle_type: str
    license_plate: Optional[str] = None
    violation_tags: List[str]  # List các loại vi phạm thay vì violation_type
    violation_history: Optional[List[Dict]] = None  # Lịch sử vi phạm
    status: str = "detected"
    images: Dict
    confidence: float
    track_id: Optional[str] = None  # Track ID string (format: 5 ký tự alphanumeric + hhmmss)
    speed: Optional[float] = None  # Tốc độ tính bằng km/h


@router_v1.get("/violations")
async def get_violations(
    status: Optional[str] = None,
    camera_id: Optional[str] = None,
    limit: int = 10000,  # Tăng limit mặc định để lấy toàn bộ violations
    offset: int = 0,
    include_images: bool = False
):
    """Get violations with filters"""
    try:
        db = get_db()

        query = _fault_filter()
        if status:
            query["status"] = status
        if camera_id:
            query["camera_id"] = camera_id

        # Query with pagination
        violations = list(
            db.violations.find(query, {"clip_mp4":0} if include_images else {"images":0, "clip_mp4":0})
            .sort("timestamp", -1)
            .skip(offset)
            .limit(limit)
        )

        # Convert _id to id for frontend
        for v in violations:
            _normalize_faults(v)
            if "_id" in v:
                v["id"] = str(v["_id"])
                del v["_id"]

        total = db.violations.count_documents(query)

        return {
            "success": True,
            "data": violations,
            "total": total,
            "limit": limit,
            "offset": offset
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _passage_id(camera_id, track_id):
    key = f"{len(camera_id)}:{camera_id}{track_id}".encode()
    return ObjectId(sha256(key).digest()[:12])


def _labels(history):
    labels = list(dict.fromkeys(item["type"] for item in history))
    return sorted(labels, key=lambda t: -_TAG_PRIORITY[t])


def _record_passage(collection, record):
    track_id = record["track_id"]
    oid = _passage_id(record["camera_id"], track_id)
    entries = {e.get("type"): e for e in record.get("violation_history") or []}
    tags = list(dict.fromkeys(record["violation_tags"]))
    history = [
        {"type": tag, "timestamp": record["timestamp"],
         "speed": entries.get(tag, {}).get("speed", record["speed"])}
        for tag in tags
    ]
    record.update(violation_tags=_labels(history), violation_history=history)
    response = {"success": True, "id": str(oid)}

    # A racing insert or a lost HTTP reply is safe to retry. Never interpret
    # a failed lookup as permission to generate another random document id.
    for _ in range(6):
        current = collection.find_one({"_id": oid}, {"images":0, "clip_mp4":0})
        if current is None:
            try:
                collection.insert_one({"_id": oid, **record})
                return dict(response, action="created", tags=record["violation_tags"])
            except DuplicateKeyError:
                continue

        previous = current["violation_history"]
        kept = _fault_history(previous)
        if current["violation_tags"] == ["passage"] and tags != ["passage"]:
            kept = []
        elif kept or current["violation_tags"]:
            return dict(response, action="duplicate", tags=_labels(kept))
        seen = {e["type"] for e in kept}
        if current.get("red_light_retracted"):
            seen.add("red_light")
        added = [e for e in history if e["type"] not in seen]
        if current["status"] != "detected" or not added:
            return dict(response, action="duplicate", tags=_labels(kept))

        merged = kept + added
        labels = _labels(merged)
        changes = {"violation_history": merged, "violation_tags": labels}
        # A previously retracted red light can leave an empty record.
        if not kept:
            changes["timestamp"] = record["timestamp"]
        if not current["violation_tags"] or labels[0] != current["violation_tags"][0]:
            changes.update(images=record["images"], confidence=record["confidence"])
        if record["license_plate"] and not current.get("license_plate"):
            changes["license_plate"] = record["license_plate"]
        if record["speed"] is not None and (
            current.get("speed") is None or any(e["type"] == "speed_violation" for e in added)
        ):
            changes["speed"] = record["speed"]

        # Compare-and-set protects simultaneous reports of different faults
        # and a user confirming or skipping a record from the UI.
        result = collection.update_one(
            {"_id": oid, "status": "detected", "violation_history": previous,
             "violation_tags": current["violation_tags"]}, {"$set": changes})
        if result.matched_count:
            return dict(response, action="updated", tags=_labels(added))
    raise HTTPException(status_code=409, detail="Concurrent updates, retry this passage")


@router_v1.post("/violations/record")
def record_violation(violation: Violation):
    if not violation.camera_id or not violation.track_id or violation.status != "detected":
        raise HTTPException(status_code=422, detail="Pending camera track required")
    record = _normalize_faults(violation.model_dump(), writing=True)
    return _record_passage(get_db().violations, record)


@router_v1.post("/violations")
def create_violation(violation: Violation):
    # Keep the original API available to callers without a track ID.
    if violation.track_id and violation.status == "detected":
        return record_violation(violation)
    record = _normalize_faults(violation.model_dump(), writing=True)
    result = get_db().violations.insert_one(record)
    return {"success": True, "id": str(result.inserted_id)}


@router_v1.post("/violations/{track_id}/retract-red-light")
def retract_red_light(track_id: str, body: Dict[str, str]):
    """Keep other faults and remember a cancellation even when no fault remains."""
    if not body.get("camera_id"):
        raise HTTPException(status_code=422, detail="Camera id required")
    oid = _passage_id(body["camera_id"], track_id)
    remaining = [tag for tag in _TAG_PRIORITY if tag != "red_light"]
    get_db().violations.update_one(
        {"_id": oid, "status": "detected", "violation_tags": "red_light"},
        [{"$set": {
            "red_light_retracted": True,
            "violation_history": {"$filter": {"input": {"$ifNull": ["$violation_history", []]},
                "as": "entry", "cond": {"$in": ["$$entry.type", remaining]}}},
            "violation_tags": {"$filter": {"input": "$violation_tags", "as": "tag",
                "cond": {"$in": ["$$tag", remaining]}}},
        }}],
    )
    return {"success": True}


@router_v1.get("/ha/members")
def members():
    """Only expose replica roles, health and LAN host names. No URI or database error text."""
    try:
        # A secondary may still report the election in progress. Data writes keep
        # their existing primary-only behavior.
        result = get_db().client.admin.command("replSetGetStatus", read_preference=ReadPreference.PRIMARY_PREFERRED)
        return {"state": "replica", "members": [
            {"host": m["name"].split(":")[0], "role": m["stateStr"], "healthy": m.get("health")==1}
            for m in result.get("members", [])]}
    except OperationFailure as exc:
        return {"state":"standalone" if exc.code == 76 else "unavailable", "members":[]}
    except PyMongoError:
        return {"state":"unavailable", "members":[]}


def _by_id(oid):
    if not ObjectId.is_valid(oid):
        raise HTTPException(404, "Unknown record")
    return {"_id": ObjectId(oid), **_fault_filter()}


class PlateVote(BaseModel):
    original: Optional[str] = Field(None, max_length=64)
    text: str = Field(min_length=1, max_length=64)
    crop: str = Field(max_length=800000)
    votes: int = Field(ge=1, le=3)
    samples: int = Field(ge=1, le=3)


@router_v1.post("/violations/{oid}/ocr")
def save_plate_vote(oid: str, vote: PlateVote):
    if vote.votes>vote.samples or not vote.crop.startswith("data:image/jpeg;base64,"):
        raise HTTPException(422,"Invalid OCR evidence")
    # A delayed OCR result must never overwrite an operator's correction.
    updated = get_db().violations.update_one(
        {**_by_id(oid), "status":"detected","license_plate":vote.original},
        {"$set":{"license_plate":vote.text, "images.plate_crop":vote.crop,
                 "ocr_samples":vote.samples, "ocr_votes":vote.votes}})
    return {"success":True, "updated":updated.modified_count}


@router_v1.put("/violations/{oid}/clip")
async def save_clip(oid: str, request: Request, seconds: float = Query(gt=0,le=5)):
    key = _by_id(oid)
    buf = bytearray()
    async for part in request.stream():
        if len(buf)+len(part)>2*1024*1024:
            raise HTTPException(413,"Video too large")
        buf.extend(part)
    if request.headers.get("content-type")!="video/mp4" or buf[4:8]!=b"ftyp":
        raise HTTPException(422,"Expected MP4")
    result = await run_in_threadpool(get_db().violations.update_one,
        {**key, "clip_mp4":{"$exists":False}},
        {"$set":{"clip_mp4":Binary(bytes(buf)), "clip_seconds":seconds}})
    return {"success":True, "updated":result.modified_count}


@router_v1.get("/violations/{oid}/clip")
def read_clip(oid: str):
    doc = get_db().violations.find_one(_by_id(oid), {"clip_mp4":1})
    if not doc or not doc.get("clip_mp4"):
        raise HTTPException(404,"Clip unavailable")
    return Response(bytes(doc["clip_mp4"]), media_type="video/mp4")


@router_v1.get("/violations/{track_id}")
async def get_violation_by_track_id(track_id: str):
    """Lấy một hồ sơ đầy đủ theo ObjectId hoặc track_id."""
    try:
        db = get_db()
        query = {"_id": ObjectId(track_id)} if ObjectId.is_valid(track_id) else {"track_id": track_id}
        violation = db.violations.find_one({**query, **_fault_filter()}, {"clip_mp4":0})
        if not violation:
            raise HTTPException(status_code=404, detail=f"Violation not found with track_id: {track_id}")
        violation["id"] = str(violation.pop("_id"))
        return {"success": True, "violation": _normalize_faults(violation)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router_v1.put("/violations/{track_id}")
async def update_violation_by_track_id(track_id: str, update_data: Dict[str, Any]):
    """Update violation by track_id"""
    try:
        db = get_db()

        # Chỉ cho phép update các field được chỉnh sửa
        allowed_fields = [
            "violation_tags",  # Chỉ dùng violation_tags
            "violation_history",  # Lịch sử vi phạm
            "vehicle_type",
            "license_plate",
            "status",
            "timestamp",
            "speed",
            "images",
        ]
        update_dict = {k: v for k, v in update_data.items() if k in allowed_fields}

        _normalize_faults(update_dict, writing=True)
        if not update_dict:
            raise HTTPException(status_code=400, detail="No valid fields to update")

        # Tìm violation theo track_id (không cần filter status để có thể update cả confirmed/skipped)
        result = db.violations.update_one(
            {"track_id": track_id, **_fault_filter()},
            {"$set": update_dict}
        )

        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail=f"Violation not found with track_id: {track_id}")

        return {"success": True, "updated": track_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Đăng ký router v1
app.include_router(router_v1, tags=["Database v1"])


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8002)

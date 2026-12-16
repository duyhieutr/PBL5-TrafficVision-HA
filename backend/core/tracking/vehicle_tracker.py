"""
Object Tracking Service - ByteTrack Implementation
Gán ID cố định cho mỗi xe, track qua nhiều frames
"""

from typing import List, Dict, Any, Optional, Tuple
import numpy as np
import secrets
from threading import Lock
from datetime import datetime



class TrackState:
    """Trạng thái của track"""
    New = 0
    Tracked = 1
    Lost = 2
    Removed = 3


class Track:
    """
    Single object track

    Attributes:
        track_id: ID duy nhất của track
        bbox: [x1, y1, x2, y2]
        class_name: Loại xe (car, motorcycle, bus, truck)
        confidence: Độ tin cậy
        state: Trạng thái track (New/Tracked/Lost/Removed)
        hits: Số lần được match
        age: Số frame từ khi tạo
        time_since_update: Số frame từ lần update cuối
    """

    def __init__(
        self,
        bbox: List[float],
        class_name: str,
        confidence: float,
        frame_id: int,
        track_id: str,
        min_hits: int,
        init_grace_frames: int,
        max_age: int
    ):
        # Gán ID từ tracker (riêng cho mỗi camera)
        self.velocity = (0.0, 0.0)
        self.track_id = track_id
        self.bbox = bbox
        self.class_name = class_name
        self.confidence = confidence
        self.state = TrackState.New
        self.hits = 1
        self.age = 1
        self.time_since_update = 0
        self.frame_id = frame_id
        self.created_at = datetime.now()
        self.min_hits = max(1, min_hits)
        self.init_grace_frames = max(1, init_grace_frames)
        self.max_age = max(1, max_age)

    def update(self, bbox: List[float], class_name: str, confidence: float, frame_id: int):
        """Update track với detection mới"""
        x, y = self.get_center()
        dt = max(frame_id - self.frame_id, 1)
        self.velocity = (((bbox[0] + bbox[2]) / 2 - x) / dt,
                         ((bbox[1] + bbox[3]) / 2 - y) / dt)
        self.bbox = bbox
        self.class_name = class_name
        self.confidence = confidence
        self.hits += 1
        self.time_since_update = 0
        self.frame_id = frame_id

        if self.state == TrackState.New and self.hits >= self.min_hits:
            self.state = TrackState.Tracked
        elif self.state == TrackState.Lost and self.hits >= self.min_hits:
            self.state = TrackState.Tracked

    def mark_missed(self):
        """Đánh dấu track bị miss trong frame này"""
        self.time_since_update += 1
        if self.state == TrackState.New:
            # Cho phép track mới bỏ lỡ một vài frame trước khi loại bỏ
            if self.time_since_update >= self.init_grace_frames:
                self.state = TrackState.Lost
        elif self.state == TrackState.Tracked and self.time_since_update >= self.init_grace_frames:
            self.state = TrackState.Lost

        if self.time_since_update > self.max_age:
            self.state = TrackState.Removed

    def get_center(self) -> Tuple[float, float]:
        """Lấy tọa độ center của bbox"""
        x1, y1, x2, y2 = self.bbox
        return ((x1 + x2) / 2, (y1 + y2) / 2)

    def is_active(self) -> bool:
        """Check track có active không"""
        return self.state in [TrackState.New, TrackState.Tracked]


class ObjectTracker:
    """
    ByteTrack-inspired object tracker

    Sử dụng IoU matching để track objects qua frames

    Config:
        - iou_threshold: Ngưỡng IoU để match (default 0.3)
        - max_age: Số frame tối đa giữ track lost (default 30)
        - min_hits: Số hits tối thiểu để confirm track (default 3)
    """

    def __init__(
        self,
        iou_threshold: float = 0.3,
        max_age: int = 30,
        min_hits: int = 3,
        center_distance_threshold: float = 120.0,
        init_grace_frames: int = 3
    ):
        self.iou_threshold = iou_threshold
        self.max_age = max_age
        self.min_hits = min_hits
        self.center_distance_threshold = center_distance_threshold
        self.init_grace_frames = max(1, init_grace_frames)

        self.tracks: List[Track] = []
        self.frame_count = 0
        self._lock = Lock()

    def update(self, detections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        # Live cameras can have more than one subscriber.
        with self._lock:
            self.frame_count += 1
            result = [d.copy() for d in detections]
            remaining = list(self.tracks)
            unmatched = []
            for high in (True, False):
                group = [d for d in result if bool(d["confidence"] >= 0.5) == high]
                pairs, missed, new = self._match(remaining, group)
                for i, j in pairs:
                    self._assign(remaining[i], group[j])
                remaining = [remaining[i] for i in missed]
                unmatched.extend(group[j] for j in new)

            # A fast vehicle in a low-FPS file can move farther than the IoU
            # threshold. Reassociate only unambiguous, recent, similar boxes.
            candidates = [[t for t in remaining if self._near_prediction(t, d)] for d in unmatched]
            for det, possible in zip(unmatched, candidates):
                if len(possible) == 1 and sum(possible[0] in c for c in candidates) == 1:
                    track = possible[0]
                    self._assign(track, det)
                    remaining.remove(track)
                else:
                    track = Track(det["bbox"], det["class_name"], det["confidence"],
                                  self.frame_count, self._generate_track_id(),
                                  self.min_hits, self.init_grace_frames, self.max_age)
                    self.tracks.append(track)
                    det["track_id"] = track.track_id

            for track in remaining:
                track.mark_missed()
            self.tracks = [t for t in self.tracks if t.state != TrackState.Removed]
            return result

    def _assign(self, track, det):
        track.update(det["bbox"], det["class_name"], det["confidence"], self.frame_count)
        det["track_id"] = track.track_id

    def _near_prediction(self, track, det):
        if track.time_since_update > 2 or track.class_name != det["class_name"]:
            return False
        a, b, c, d = track.bbox
        x1, y1, x2, y2 = det["bbox"]
        w, h = c - a, d - b
        if not (0.65*w <= x2-x1 <= 1.5*w and 0.65*h <= y2-y1 <= 1.5*h):
            return False
        vx, vy = track.velocity
        dt = track.time_since_update + 1
        predicted = [a+vx*dt, b+vy*dt, c+vx*dt, d+vy*dt]
        distance = self._calculate_center_distance(predicted, det["bbox"])
        return (distance <= self.center_distance_threshold
                and self._calculate_iou(predicted, det["bbox"]) >= 0.15)

    def _match(
        self,
        tracks: List[Track],
        detections: List[Dict[str, Any]]
    ) -> Tuple[List[Tuple[int, int]], List[int], List[int]]:
        """
        Match tracks với detections using IoU

        Returns:
            matched: List of (track_idx, detection_idx)
            unmatched_tracks: List of track indices
            unmatched_detections: List of detection indices
        """
        if len(tracks) == 0 or len(detections) == 0:
            return [], list(range(len(tracks))), list(range(len(detections)))

        # Calculate IoU matrix
        iou_matrix = np.zeros((len(tracks), len(detections)))
        for t_idx, track in enumerate(tracks):
            for d_idx, det in enumerate(detections):
                iou_matrix[t_idx, d_idx] = self._calculate_iou(track.bbox, det['bbox'])

        # Greedy matching
        matched = []
        unmatched_tracks = list(range(len(tracks)))
        unmatched_dets = list(range(len(detections)))

        while iou_matrix.size > 0 and iou_matrix.max() > self.iou_threshold:
            # Find best match
            max_idx = np.unravel_index(iou_matrix.argmax(), iou_matrix.shape)
            t_idx, d_idx = max_idx

            # Add to matched
            matched.append((unmatched_tracks[t_idx], unmatched_dets[d_idx]))

            # Remove from unmatched
            unmatched_tracks.pop(t_idx)
            unmatched_dets.pop(d_idx)

            # Remove row and column
            iou_matrix = np.delete(iou_matrix, t_idx, axis=0)
            iou_matrix = np.delete(iou_matrix, d_idx, axis=1)

        return matched, unmatched_tracks, unmatched_dets

    def _calculate_iou(self, bbox1: List[float], bbox2: List[float]) -> float:
        """Calculate IoU between 2 bboxes"""
        x1_1, y1_1, x2_1, y2_1 = bbox1
        x1_2, y1_2, x2_2, y2_2 = bbox2

        # Intersection
        x1_i = max(x1_1, x1_2)
        y1_i = max(y1_1, y1_2)
        x2_i = min(x2_1, x2_2)
        y2_i = min(y2_1, y2_2)

        if x2_i < x1_i or y2_i < y1_i:
            return 0.0

        inter_area = (x2_i - x1_i) * (y2_i - y1_i)

        # Union
        area1 = (x2_1 - x1_1) * (y2_1 - y1_1)
        area2 = (x2_2 - x1_2) * (y2_2 - y1_2)
        union_area = area1 + area2 - inter_area

        return inter_area / union_area if union_area > 0 else 0.0

    def _calculate_center_distance(self, bbox1: List[float], bbox2: List[float]) -> float:
        """Khoảng cách giữa tâm 2 bbox"""
        x1_1, y1_1, x2_1, y2_1 = bbox1
        x1_2, y1_2, x2_2, y2_2 = bbox2

        cx1 = (x1_1 + x2_1) / 2
        cy1 = (y1_1 + y2_1) / 2
        cx2 = (x1_2 + x2_2) / 2
        cy2 = (y1_2 + y2_2) / 2

        return ((cx1 - cx2) ** 2 + (cy1 - cy2) ** 2) ** 0.5

    def get_active_tracks(self) -> List[Track]:
        """Lấy tất cả tracks đang active"""
        return [t for t in self.tracks if t.is_active()]

    def get_track_count(self) -> int:
        """Đếm số tracks đang active"""
        return len(self.get_active_tracks())

    @staticmethod
    def _generate_track_id() -> str:
        # Independent across cameras, playbacks and restarts. Avoid the
        # 24-hex format reserved for Mongo ObjectId by the detail endpoint.
        return secrets.token_hex(10)

    def reset(self):
        with self._lock:
            self.tracks = []
            self.frame_count = 0


# Global trackers cho mỗi camera
_camera_trackers: Dict[str, ObjectTracker] = {}


def get_tracker(camera_id: str, **kwargs) -> ObjectTracker:
    """
    Get or create tracker cho camera

    Args:
        camera_id: ID camera
        **kwargs: Config cho tracker (iou_threshold, max_age, min_hits)
    """
    if camera_id not in _camera_trackers:
        _camera_trackers[camera_id] = ObjectTracker(**kwargs)
    return _camera_trackers[camera_id]


def reset_tracker(camera_id: str):
    """Reset tracker cho camera"""
    if camera_id in _camera_trackers:
        _camera_trackers[camera_id].reset()
        del _camera_trackers[camera_id]

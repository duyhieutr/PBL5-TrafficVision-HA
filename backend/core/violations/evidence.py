"""Bounded per-stream history. Encoding and uploads run outside the MJPEG loop."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

import cv2
import requests

from ...utils.image import crop_bbox, encode_image_base64
from ...utils.violations import find_plate_detection_for_vehicle
from ...utils.logger import app_logger as logger
from ..license_plate.detector import recognize_plate_text

_jobs = ThreadPoolExecutor(max_workers=2, thread_name_prefix="evidence")
_capacity = BoundedSemaphore(12)


def _submit(fn, *args):
    if not _capacity.acquire(blocking=False):
        logger.warning("Hàng đợi bằng chứng đầy, giữ ảnh của hồ sơ")
        return
    def run():
        try:
            fn(*args)
        except Exception:
            logger.exception("Không thể bổ sung bằng chứng cho hồ sơ")
        finally:
            _capacity.release()
    try:
        _jobs.submit(run)
    except RuntimeError:
        _capacity.release()


def _key(text):
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def choose_plate(readings):
    """Vote per frame, preserve original format and the crop that produced the winner."""
    groups = {}
    for text, crop, sharpness in readings:
        key = _key(text)
        if key:
            groups.setdefault(key, []).append((text, crop, sharpness))
    if not groups:
        return None, None, 0
    def rank(item):
        key, samples = item
        return (len(samples), bool(re.fullmatch(r"[0-9]{2}[A-Z][A-Z0-9]?[0-9]{4,5}",key)),
                max(s[2] for s in samples))
    _, group = max(groups.items(), key=rank)
    text, crop, _ = max(group, key=lambda s:s[2])
    return text, crop, len(group)


def _sharpness(img):
    if img is None or not img.size:
        return 0.
    return float(cv2.Laplacian(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),cv2.CV_32F).var())


def _ocr(api, oid, original, original_crop, images):
    readings = [(original, original_crop, 0.)]
    for region, is_plate in images:
        if not is_plate:
            from ..detection.yolo import get_yolo_detector
            plates = [d for d in get_yolo_detector().detect(region,conf=.25)
                      if d["class_name"] == "license_plate"]
            if not plates:
                continue
            region = crop_bbox(region, max(plates,key=lambda d:d["confidence"])["bbox"], padding=4)
        if region is not None and region.size:
            text = recognize_plate_text(region)
            readings.append((text, encode_image_base64(region,quality=95), _sharpness(region)))
    text, crop, votes = choose_plate(readings)
    if text and crop:
        r = requests.post(f"{api}/v1/violations/{oid}/ocr", json={
            "original": original, "text": text, "crop": crop, "votes": votes,
            "samples": len(readings)}, timeout=(2,5))
        r.raise_for_status()


def make_clip(samples):
    """Resample source timestamps so a slow recording is not played at 30 FPS."""
    from imageio_ffmpeg import get_ffmpeg_exe
    fps = 8
    duration = samples[-1][0] - samples[0][0]
    count = max(2, min(40, round(duration * fps)+1))
    frames = [min(samples, key=lambda s: abs(s[0]-samples[0][0]-i/fps))[1] for i in range(count)]
    with TemporaryDirectory(prefix="pbl5-clip-") as tmp:
        out = Path(tmp)/"clip.mp4"
        subprocess.run([get_ffmpeg_exe(), "-loglevel", "error", "-threads", "1", "-f", "image2pipe",
                        "-framerate", str(fps), "-vcodec", "mjpeg", "-i", "pipe:0", "-an",
                        "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "25",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)],
                       input=b"".join(frames), check=True, timeout=20, stderr=subprocess.PIPE)
        return out.read_bytes(), count/fps


def _encode_and_send(api, oid, samples):
    data, seconds = make_clip(samples)
    if len(data)>2*1024*1024:
        raise ValueError("Clip exceeds limit")
    r = requests.put(f"{api}/v1/violations/{oid}/clip", params={"seconds":seconds},
                     headers={"Content-Type":"video/mp4"}, data=data, timeout=(2,8))
    r.raise_for_status()


class Evidence:
    def __init__(self, api):
        self.api = api
        self.history = deque(maxlen=20)
        self.clips = {}
        self.reads = {}
        self.last_time = None

    def begin(self, oid, track, record):
        if len(self.clips)<12:
            self.clips[oid] = [None, list(self.history)]
        if len(self.reads)<12:
            self.reads[track] = (oid, record.get("license_plate"), record["images"].get("plate_crop"), [])

    def observe(self, frame, detections):
        if not self.reads:
            return
        for det in detections:
            track = det.get("track_id")
            if track not in self.reads:
                continue
            oid, original, crop, images = self.reads[track]
            plate = find_plate_detection_for_vehicle(det, detections)
            region = crop_bbox(frame,(plate or det)["bbox"], padding=4)
            if region is None or not region.size:
                continue
            if max(region.shape[:2])>640:
                scale = 640/max(region.shape[:2])
                region = cv2.resize(region,None,fx=scale,fy=scale)
            images.append((region.copy(), plate is not None))
            if len(images)>=2:
                self.reads.pop(track)
                _submit(_ocr, self.api, oid, original, crop, images)

    def _finish(self, oid):
        _, samples = self.clips.pop(oid)
        if len(samples)>=2:
            _submit(_encode_and_send, self.api, oid, samples)
        for track, (key, original, crop, images) in list(self.reads.items()):
            if key==oid:
                self.reads.pop(track)
                if images:
                    _submit(_ocr, self.api, oid, original, crop, images)

    def push(self, frame, t):
        # Always capture an event, even if adjacent to a regular sample.
        if self.last_time is not None and t-self.last_time<.115 and all(c[0] is not None for c in self.clips.values()):
            return
        self.last_time = t
        h,w = frame.shape[:2]
        scale = min(1,800/max(h,w))
        small = cv2.resize(frame, (max(2,int(w*scale)//2*2),max(2,int(h*scale)//2*2)))
        ok, buf = cv2.imencode(".jpg",small,[cv2.IMWRITE_JPEG_QUALITY,78])
        if not ok:
            return
        sample = (t,buf.tobytes())
        self.history.append(sample)
        while self.history and t-self.history[0][0]>2:
            self.history.popleft()
        for oid,(start,samples) in list(self.clips.items()):
            if start is None:
                self.clips[oid][0] = start = t
                samples[:] = [s for s in samples if t-s[0]<=2]
            samples.append(sample)
            if t-start>=2 or len(samples)>=44:
                self._finish(oid)

    def close(self):
        for oid in list(self.clips):
            self._finish(oid)
        self.history.clear()
        self.reads.clear()

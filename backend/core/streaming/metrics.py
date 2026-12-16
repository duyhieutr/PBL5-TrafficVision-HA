"""Bounded, process-local measurements for individual MJPEG connections.

Only JPEG metadata is retained. Emissions are recorded after the ASGI server
accepts a body chunk, not at camera capture time or browser animation time.
This measures server output and processing, not camera-to-screen latency.
"""
from collections import deque
import math
import re
from threading import RLock
import time


STREAM_ID_PATTERN = r"^[A-Za-z0-9_-]{8,80}$"
_TERMINAL = frozenset(("ended", "stopped", "error"))
_STATES = frozenset(("starting", "streaming", "reconnecting", "stalled")) | _TERMINAL


def valid_stream_id(stream_id):
    return isinstance(stream_id, str) and re.fullmatch(STREAM_ID_PATTERN, stream_id) is not None


def _empty(stream_id):
    return {"stream_id": stream_id, "state": "idle", "fps": None,
            "processing_ms": None, "bitrate_mbps": None, "width": None,
            "height": None, "frames": 0, "last_frame_age_ms": None}


class _Entry:
    def __init__(self, token, now, max_samples, view):
        self.sahi = {"sahi_state":"off", "sahi_tiles":0, "sahi_passes":0}
        self.view = view
        self.revision = 0
        self.token = token
        self.state = "starting"
        self.updated = now
        self.last_frame = None
        self.frames = 0
        self.width = None
        self.height = None
        self.pending = None
        self.samples = deque(maxlen=max_samples)


class StreamMetricsHandle:
    """Producer handle; stale generations cannot change replacement streams."""
    def __init__(self, registry, stream_id, token):
        self._registry = registry
        self._stream_id = stream_id
        self._token = token

    def sahi(self, state, tiles, passes):
        registry = self._registry
        with registry._lock:
            entry = registry._current(self, registry._clock())
            if entry:
                entry.sahi = {"sahi_state":state, "sahi_tiles":tiles, "sahi_passes":passes}

    def view(self, fallback):
        return self._registry._view(self, fallback)

    def frame_ready(self, jpeg_bytes, width, height, processing_ms):
        self._registry._frame_ready(self, jpeg_bytes, width, height, processing_ms)

    def emitted(self):
        self._registry._emitted(self)

    def set_state(self, state):
        self._registry._set_state(self, state)

    def finish(self, state="stopped"):
        if state not in _TERMINAL:
            raise ValueError("Expected a terminal stream state.")
        self._registry._set_state(self, state)


class StreamMetricsRegistry:
    def __init__(self, window_seconds=5.0, stale_seconds=3.0, ttl_seconds=120.0,
                 max_entries=128, max_samples=512, clock=None):
        if not (window_seconds > 0 and stale_seconds > 0 and ttl_seconds > 0
                and max_entries > 0 and max_samples >= 2):
            raise ValueError("Invalid stream metrics bounds.")
        self._window = window_seconds
        self._stale = stale_seconds
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._max_samples = max_samples
        self._clock = clock or time.monotonic
        self._entries = {}
        self._lock = RLock()

    def _prune(self, now):
        for stream_id in [key for key, value in self._entries.items()
                          if now - value.updated >= self._ttl]:
            del self._entries[stream_id]

    def begin(self, stream_id, view='native'):
        if not valid_stream_id(stream_id):
            raise ValueError("Invalid stream_id.")
        with self._lock:
            now = self._clock()
            self._prune(now)
            if stream_id not in self._entries and len(self._entries) >= self._max_entries:
                oldest = min(self._entries, key=lambda key: self._entries[key].updated)
                del self._entries[oldest]
            token = object()
            self._entries[stream_id] = _Entry(token, now, self._max_samples, view)
            return StreamMetricsHandle(self, stream_id, token)

    def set_view(self, stream_id, view, revision):
        # A slow response from an earlier double-click must not undo a newer one.
        if view not in ("grid", "focus") or revision < 1:
            raise ValueError("Invalid preview settings.")
        with self._lock:
            self._prune(self._clock())
            entry = self._entries.get(stream_id)
            if entry is None or entry.state in _TERMINAL or entry.view == "native":
                return False
            if revision > entry.revision:
                entry.view, entry.revision = view, revision
            return True

    def _view(self, handle, fallback):
        with self._lock:
            entry = self._entries.get(handle._stream_id)
            return entry.view if entry and entry.token is handle._token else fallback

    def _current(self, handle, now):
        self._prune(now)
        entry = self._entries.get(handle._stream_id)
        if entry is None or entry.token is not handle._token or entry.state in _TERMINAL:
            return None
        return entry

    def _frame_ready(self, handle, jpeg_bytes, width, height, processing_ms):
        if (not isinstance(jpeg_bytes, int) or jpeg_bytes <= 0
                or not isinstance(width, int) or width <= 0
                or not isinstance(height, int) or height <= 0
                or not isinstance(processing_ms, (int, float))
                or not math.isfinite(processing_ms) or processing_ms < 0):
            return
        with self._lock:
            now = self._clock()
            entry = self._current(handle, now)
            if entry is not None:
                entry.pending = (jpeg_bytes, width, height, float(processing_ms))
                entry.updated = now

    def _emitted(self, handle):
        with self._lock:
            now = self._clock()
            entry = self._current(handle, now)
            if entry is None or entry.pending is None:
                return
            size, width, height, processing = entry.pending
            entry.pending = None
            entry.state = "streaming"
            entry.updated = entry.last_frame = now
            entry.frames += 1
            entry.width, entry.height = width, height
            entry.samples.append((now, size, processing))
            while entry.samples and entry.samples[0][0] < now - self._window:
                entry.samples.popleft()

    def _set_state(self, handle, state):
        if state not in _STATES:
            raise ValueError("Invalid stream state.")
        with self._lock:
            now = self._clock()
            entry = self._current(handle, now)
            if entry is not None:
                entry.state = state
                entry.updated = now
                if state in _TERMINAL:
                    entry.pending = None
                    entry.samples.clear()

    def snapshot(self, stream_id):
        if not valid_stream_id(stream_id):
            raise ValueError("Invalid stream_id.")
        with self._lock:
            now = self._clock()
            self._prune(now)
            entry = self._entries.get(stream_id)
            result = _empty(stream_id)
            if entry is None:
                return result
            age = None if entry.last_frame is None else max(0.0, now - entry.last_frame)
            state = entry.state
            if state == "streaming" and age is not None and age >= self._stale:
                state = "stalled"
            result.update(**entry.sahi, state=state, width=entry.width, height=entry.height,
                          frames=entry.frames,
                          last_frame_age_ms=None if age is None else round(age * 1000))
            if state != "streaming":
                return result
            samples = [sample for sample in entry.samples if sample[0] >= now - self._window]
            if samples:
                result["processing_ms"] = round(sum(item[2] for item in samples) / len(samples), 1)
            if len(samples) >= 2:
                elapsed = samples[-1][0] - samples[0][0]
                if elapsed > 0:
                    result["fps"] = round((len(samples) - 1) / elapsed, 2)
                    # Exclude the baseline sample to align bytes with its interval.
                    result["bitrate_mbps"] = round(sum(item[1] for item in samples[1:]) * 8 / elapsed / 1_000_000, 3)
            return result


async def send_with_metrics(send, message, handle):
    """A failed/disconnected ASGI send must not count an emitted frame."""
    await send(message)
    if message.get("type") == "http.response.body" and message.get("body"):
        handle.emitted()


stream_metrics = StreamMetricsRegistry()

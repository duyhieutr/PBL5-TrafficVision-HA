"""Regression tests for the PBL5 browser stream. No live feeds or data writes."""
from threading import Event
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from fastapi import HTTPException

from backend.api.clients.mongodb_service import MongoDBService
from backend.api.v1 import cameras, streams
from backend.core.streaming import mjpeg
from backend.core.streaming.metrics import StreamMetricsRegistry


class Clip:
    def __init__(self):
        self.frames = 0
        self.released = False

    def get(self, prop):
        return 24 if prop == cv2.CAP_PROP_FPS else 3

    def read(self):
        if self.frames == 3:
            return False, None
        self.frames += 1
        return True, np.full((1200, 1600, 3), self.frames * 40, np.uint8)

    def release(self):
        self.released = True


class PreviewTests(unittest.TestCase):
    def test_zoom_uses_one_capture_and_reaches_eof(self):
        clip = Clip()
        key = "stream_test_01"
        registry = StreamMetricsRegistry()
        handle = registry.begin(key, "grid")
        with patch.object(mjpeg, "open_capture", return_value=clip) as opened, \
                patch.object(streams, "stream_metrics", registry):
            gen = mjpeg.generate_mjpeg("offline.mp4", fps=60, view="grid", metrics=handle,
                                       enable_detection=False, enable_violation_detection=False)
            for i, (view, width) in enumerate([("grid", 640), ("focus", 1280), ("grid", 640)]):
                if i:
                    streams.change_stream_view(view, key, i + 1)
                    streams.change_stream_view("focus" if view == "grid" else "grid", key, i)
                jpeg = next(gen).split(b"\r\n\r\n", 1)[1][:-2]
                handle.emitted()
                image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(image.shape[:2], (width * 3 // 4, width))
                self.assertAlmostEqual(image[0, 0, 0], (i + 1) * 40, delta=2)
                self.assertEqual(registry.snapshot(key)["frames"], i + 1)
            self.assertEqual(list(gen), [b"--frame--\r\n"])
            self.assertEqual(registry.snapshot(key)["state"], "ended")
            opened.assert_called_once()
            self.assertTrue(clip.released)
            with self.assertRaises(HTTPException):
                streams.change_stream_view("grid", key, 4)

    def test_quality_cap_no_upscale_and_native_compatibility(self):
        frame = np.zeros((180, 320, 3), np.uint8)
        for view, requested, expected in [("grid", 90, 74), ("focus", 95, 82),
                                          ("focus", 50, 50), ("native", 95, 95)]:
            result, quality = mjpeg._preview(frame, view, requested)
            self.assertIs(result, frame)
            self.assertEqual(quality, expected)

    def test_independent_sessions_stale_handle_and_stalled_frame(self):
        now = [1.0]
        registry = StreamMetricsRegistry(clock=lambda: now[0])
        old = registry.begin("session_1", "grid")
        a = registry.begin("session_1", "focus")
        b = registry.begin("session_2", "grid")
        old.finish()
        self.assertEqual(a.view("grid"), "focus")
        self.assertEqual(b.view("focus"), "grid")
        a.frame_ready(1200, 1280, 960, 12)
        self.assertEqual(registry.snapshot("session_1")["frames"], 0)
        a.emitted()
        now[0] += 4
        self.assertEqual(registry.snapshot("session_1")["state"], "stalled")
        a.finish()
        self.assertEqual(registry.snapshot("session_1")["state"], "stopped")

    def test_file_and_live_rates(self):
        self.assertFalse(mjpeg._is_live_source("http://host/a.mp4?t=1", 0))
        self.assertTrue(mjpeg._is_live_source("rtsp://host/live", 24))
        self.assertAlmostEqual(mjpeg._frame_period(Clip(), False, 60, "grid"), 1 / 24)
        self.assertAlmostEqual(mjpeg._frame_period(Clip(), False, 10, "grid"), 1 / 10)
        self.assertAlmostEqual(mjpeg._frame_period(Clip(), True, 60, "focus"), 1 / 30)

    def test_detectors_and_evidence_keep_source_coordinates(self):
        clip = Clip()
        with patch.object(mjpeg, "open_capture", return_value=clip), \
                patch.object(mjpeg, "get_yolo_detector") as get_model, \
                patch.object(mjpeg, "get_mongodb_service") as mongo, \
                patch.object(mjpeg, "process_stopline_violations") as record, \
                patch.object(mjpeg.settings, "TRAJECTORY_ENABLED", False):
            get_model.return_value.detect.return_value = []
            mongo.return_value.get_camera.return_value = None
            list(mjpeg.generate_mjpeg("offline.avi", camera_id="demo-test",
                                      stopline={"y": 0.5, "is_normalized": True}, view="grid"))
            self.assertEqual(get_model.return_value.detect.call_count, 3)
            self.assertEqual(record.call_count, 3)
            self.assertTrue(all(c.kwargs["frame"].shape == (1200, 1600, 3) for c in record.call_args_list))


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.service = MongoDBService()
        self.service._camera_cache_ttl = 2
        self.addCleanup(self.service._workers.shutdown)

    def test_service_failure_is_not_an_empty_list(self):
        with patch.object(cameras, "get_mongodb_service", return_value=self.service), \
                patch.object(self.service, "_get", side_effect=[None, {"cameras": []}]):
            with self.assertRaises(HTTPException) as failure:
                cameras.list_cameras()
            self.assertEqual(failure.exception.status_code, 503)
            self.assertEqual(cameras.list_cameras(), [])

    def test_stalled_refresh_is_single_and_cannot_overwrite_edits(self):
        original = {"id": "A", "detection_rules": {"minConfidence": 0.5}}
        started, resume = Event(), Event()
        def slow(_):
            started.set()
            resume.wait(3)
            return {"camera": original}
        with patch.object(self.service, "_get", return_value={"cameras": [original]}):
            self.service.get_cameras()
        self.assertEqual(self.service.get_camera("A", for_stream=True), original)
        self.service._camera_cache["A"] = (mjpeg.time.monotonic() - 0.1, original)
        with patch.object(self.service, "_get", side_effect=slow) as request:
            try:
                self.assertEqual(self.service.get_camera("A", for_stream=True), original)
                self.assertTrue(started.wait(1))
                for _ in range(10):
                    self.assertEqual(self.service.get_camera("A", for_stream=True), original)
                request.assert_called_once()
                self.service._invalidate_camera_cache("A")
            finally:
                resume.set()
                self.service._workers.shutdown()
        self.assertNotIn("A", self.service._camera_cache)


if __name__ == "__main__":
    unittest.main()

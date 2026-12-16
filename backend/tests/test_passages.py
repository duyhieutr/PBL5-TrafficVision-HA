"""One record per vehicle per playback. No MongoDB or model required."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from backend.core.streaming.violation_handler import process_stopline_violations
from backend.core.tracking.vehicle_tracker import ObjectTracker
from backend.core.violations import repository
from backend.core.violations.helmet import NoHelmetViolationRecorder


def bike(track_id="a", x=10):
    return dict(track_id=track_id, class_name="motorcycle", confidence=.9,
                bbox=[x, 10, x+70, 99])


class PassageTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.full((160, 320, 3), 80, np.uint8)
        self.writer = repository.PassageWriter("cam1", "test", None, file_source=True)
        self.writer.service = Mock()
        self.writer.service.record_violation.return_value = dict(
            success=True, id="doc", action="created", tags=["speed_violation"])
        self.save = self.writer.service.record_violation
        self.plate = None

        def create(**kw):
            return dict(vehicle_type="motorcycle", track_id=kw["track_id"], timestamp="T",
                        license_plate=self.plate, speed=kw["speed_kmh"])

        for name in ["create_violation_record", "emit_violation_event"]:
            p = patch.object(repository, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.create_violation_record.side_effect = create

    def observe(self, detection, tag="speed_violation", visible=None):
        self.writer.add(detection, tag)
        self.writer.flush(self.frame, visible or [detection])

    def test_normal_crossing_never_creates_evidence(self):
        tracker = Mock()
        self.writer.service.get_camera.return_value = {
            "detection_rules": {"enableSpeedCheck": True, "speedLimit": 40}}
        tracker.get_trajectory.return_value.get_speed_kmh_through_stopline_gate.return_value = 35
        dets = [bike(), dict(class_name="light_green"), dict(class_name="helmet")]
        for y in range(110, 90, -1):
            dets[0]["bbox"][3] = y
            process_stopline_violations(self.frame, dets, {"y": 100}, self.writer, tracker)
            NoHelmetViolationRecorder(self.writer).process(dets)
            self.writer.flush(self.frame, dets)
        for tag in ("detected", "stopline_crossing", "unknown"):
            self.observe(bike(), tag)
        self.create_violation_record.assert_not_called()
        self.save.assert_not_called()
        self.emit_violation_event.assert_not_called()
        self.observe(bike(), "no_helmet")
        self.save.assert_called_once()
        self.assertEqual(self.save.call_args.args[0]["violation_tags"], ["no_helmet"])

    def test_one_fault_even_when_multiple_rules_match(self):
        tracker = Mock()
        self.writer.service.get_camera.return_value = {
            "detection_rules": {"enableSpeedCheck": True, "speedLimit": 40}}
        helmet = NoHelmetViolationRecorder(self.writer)
        line = {"y": 100}
        dets = [bike(), dict(class_name="light_red"),
                dict(class_name="no_helmet", bbox=[20, 15, 25, 22])]
        trajectory = tracker.get_trajectory.return_value
        trajectory.points = []
        for i in range(20):
            dets[0]["bbox"][3] = 110 if i == 0 else 90
            trajectory.get_speed_kmh_through_stopline_gate.return_value = 30 if i == 0 else 55 + i
            process_stopline_violations(self.frame, dets, line, self.writer, tracker)
            if i:
                helmet.process(dets)
            self.writer.flush(self.frame, dets)
        self.save.assert_called_once()
        self.create_violation_record.assert_called_once()
        self.emit_violation_event.assert_called_once()
        record = self.save.call_args.args[0]
        self.assertCountEqual(record["violation_tags"],
                              ["red_light"])
        self.assertEqual(record["speed"], 56)
        self.assertEqual(len(record["violation_history"]), 1)

    def test_later_fault_ignored_other_vehicle_written(self):
        self.observe(bike())
        self.observe(bike(), "no_helmet")
        self.observe(bike(), "no_helmet")
        self.observe(bike("b", 140), "no_helmet")
        self.assertEqual([c.args[0]["track_id"] for c in self.save.call_args_list], ["a","b"])

    def test_replay_and_reacquisition_with_a_complete_plate(self):
        self.plate = "00Z-000.00"
        self.observe(bike())
        self.plate = "00z00000"
        self.observe(bike("b"))
        self.observe(bike("b"), "red_light")
        self.assertEqual([c.args[0]["track_id"] for c in self.save.call_args_list], ["a"])
        service = self.writer.service
        self.writer = repository.PassageWriter("cam1", "test", None, file_source=True)
        self.writer.service = service
        self.observe(bike("c"))
        self.assertEqual(self.save.call_args.args[0]["track_id"],"c")
        self.assertEqual(self.save.call_count,2)

    def test_partial_ocr_and_overlapping_visible_tracks_stay_distinct(self):
        self.plate = "00Z-00"
        self.observe(bike())
        self.observe(bike("b"))
        self.plate = "00Z-000.00"
        both = [bike("c"), bike("d", 120)]
        for d in both:
            self.observe(d, visible=both)
        self.assertEqual(self.save.call_count,4)

    def test_no_cross_visit_plate_alias_in_live_mode(self):
        service = self.writer.service
        self.writer = repository.PassageWriter("cam1", "test", None)
        self.writer.service = service
        self.plate = "00Z-000.00"
        self.observe(bike())
        self.observe(bike("b"))
        self.assertEqual(self.save.call_count,2)

    def test_lost_reply_retries_without_duplicate_notification(self):
        self.save.side_effect = [None, dict(success=True, id="doc", action="duplicate")]
        for _ in range(10):
            self.observe(bike())
        self.assertEqual(self.save.call_count,2)
        self.emit_violation_event.assert_not_called()

    def test_right_turn_can_still_correct_a_record_once(self):
        self.observe(bike(), "red_light")
        self.writer.retract_red_light("a")
        self.writer.retract_red_light("a")
        self.observe(bike(), "red_light")
        self.writer.service.retract_red_light.assert_called_once_with("cam1","a")
        self.save.assert_called_once()

    def test_passage_replaced_once(self):
        from backend.core.violations.crossing import PassageGate
        gate = PassageGate()
        for bottom in [110,110,90,92,90,110]:
            v=bike()
            v["bbox"][3]=bottom
            gate.process(self.frame,[v],{"y":100},self.writer)
            self.writer.flush(self.frame,[v])
        self.save.assert_called_once()
        self.observe(bike(),"wrong_way")
        self.observe(bike(),"no_helmet")
        self.observe(bike(),"passage")
        self.assertEqual([c.args[0]["violation_tags"] for c in self.save.call_args_list],[["passage"],["wrong_way"]])
        self.assertEqual([c.args[0]["track_id"] for c in self.save.call_args_list],["a","a"])

    def test_reverse_is_once_per_vehicle(self):
        for _ in range(18):
            self.writer.add(bike(), "no_helmet")
            self.observe(bike(), "wrong_way")
        self.observe(bike(), "red_light")
        self.save.assert_called_once()
        self.assertEqual(self.save.call_args.args[0]["violation_tags"], ["wrong_way"])

    def test_head_in_two_boxes_does_not_flag_both(self):
        helmet = NoHelmetViolationRecorder(self.writer)
        dets = [bike(), bike("other",40), dict(class_name="no_helmet",bbox=[45,10,55,20])]
        for _ in range(5):
            helmet.process(dets)
            self.writer.flush(self.frame,dets)
        self.save.assert_called_once()
        self.assertEqual(self.save.call_args.args[0]["track_id"],"a")

    def test_one_to_one_matching_and_fast_motion(self):
        tracker = ObjectTracker(iou_threshold=.3)
        def read(*xs):
            return [d['track_id'] for d in tracker.update([bike(x=x) for x in xs])]
        a,b = read(0,220)
        self.assertEqual(read(45,220),[a,b])
        self.assertEqual(read(220,92),[b,a])
        read()
        self.assertEqual(read(185,220)[0],a)
        self.assertNotEqual(a,b)
        tracker.reset()
        self.assertNotEqual(read(0)[0],a)


if __name__ == "__main__":
    unittest.main()

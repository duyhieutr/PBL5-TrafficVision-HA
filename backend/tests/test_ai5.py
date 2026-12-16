import unittest
from unittest.mock import Mock,patch
import numpy as np

from backend.core.violations.red_light import RedLightViolationRecorder
from backend.core.violations.evidence import choose_plate, Evidence
from backend.core.detection.sahi_detector import SlicedDetector
from backend.api.v1 import ha


class Crossing(unittest.TestCase):
    def setUp(self):
        self.writer = Mock()
        self.writer.seen.return_value=False
        self.gate=RedLightViolationRecorder(self.writer,None)
        self.frame=np.zeros((240,320,3),np.uint8)
        self.line={"points":[{"x":.2,"y":.5},{"x":.8,"y":.5}],"is_normalized":True}
    def send(self,y,light="light_red",x=160,**rules):
        self.gate.process(self.frame,[dict(track_id="v",bbox=[x-5,0,x+5,y],class_name="car"),
            dict(class_name=light,bbox=[12,20,24,36])],self.line,rules)
    def test_only_crossing(self):
        for y in [119,119,111,109,131,120,119,121,119,120]:
            self.send(y)
        self.writer.add.assert_not_called()
        self.send(108)
        self.writer.add.assert_called_once()
    def test_no_false_crossing(self):
        self.send(130,'light_green')
        self.send(110)
        self.send(130)
        self.send(110,'light_green')
        self.send(130,x=16)
        self.send(110,x=16)
        self.send(130,lightRoi=[.5,0,1,1])
        self.send(110,lightRoi=[.5,0,1,1])
        self.send(130,enableRedLightCheck=False)
        self.send(110,enableRedLightCheck=False)
        self.writer.add.assert_not_called()
    def test_direction_and_missed_red(self):
        self.send(130)
        self.gate.process(self.frame,[],self.line)
        self.send(110)
        self.writer.add.assert_not_called()
        for y in (110,131):
            self.send(y,crossingDirection="down")
        self.writer.add.assert_called_once()
    def test_recorder_resets(self):
        self.send(132)
        self.gate.reset()
        self.send(107)
        self.writer.add.assert_not_called()


class MoreEvidence(unittest.TestCase):
    def test_votes_use_distinct_frames_and_matching_crop(self):
        self.assertEqual(choose_plate([("ABC",1,90),("CD-E",2,7),("CDE",3,12)]),("CDE",3,2))
        self.assertEqual(choose_plate([(None,None,0)]),(None,None,0))
    def test_both_sides_and_eof(self):
        with patch('backend.core.violations.evidence._submit') as send:
            buf=Evidence("test")
            for i in range(50):
                if i in (24,48):
                    buf.begin(str(i),str(i),{"images":{}})
                buf.push(np.full((40,80,3),60,np.uint8),i/10)
            buf.close()
            self.assertEqual(send.call_count,2)
            a,b = [call.args[-1] for call in send.call_args_list]
            self.assertLess(a[0][0],1)
            self.assertGreaterEqual(a[-1][0],4.4)
            self.assertLessEqual(b[-1][0],4.9)
    def test_sahi_offsets_merge_before_tracker(self):
        d=Mock()
        d.detect.return_value=[dict(bbox=[30,30,100,100],class_name="car",confidence=.91)]
        full=[dict(bbox=[130,130,200,200],class_name="car",confidence=.86)]
        frame=np.zeros((1000,1000,3),np.uint8)
        s=SlicedDetector()
        rules={"sahiRoi":[.1,.1,.8,.6],"enableSahi":True, "sahiEvery":5}
        result=s.apply(d,frame,full,rules,1,None)
        self.assertEqual(s.state,'on')
        self.assertEqual(d.detect.call_count,2)
        self.assertEqual([r["bbox"] for r in result], [[130,130,200,200],[190,130,260,200]])
        self.assertIs(s.apply(d,frame,full,rules,2,None),full)
        self.assertIs(s.apply(d,frame,full,{},6,None),full)
        self.assertEqual(d.detect.call_count,2)
    def test_stale_ha_is_not_healthy(self):
        with patch.object(ha,'STATUS') as status:
            status.read_text.return_value='{"expected":"192.0.2.11","timestamp":1,"role":"MASTER"}'
            self.assertEqual(ha.local(),{})

"""One normal passage per track. A later fault replaces it."""
from .red_light import _segment
from ..constants import VEHICLE_CLASSES


class PassageGate:
    def __init__(self):
        self.active = {}
        self.tick = 0

    def process(self, frame, detections, stopline, writer):
        h,w = frame.shape[:2]
        line = _segment(stopline, w, h)
        if not line:
            return
        (x0,y0),(x1,y1) = line
        self.tick += 1
        self.active = {k:v for k,v in self.active.items() if self.tick-v[1]<=6}
        for det in detections:
            key = det.get('track_id')
            if not key or det.get('class_name') not in VEHICLE_CLASSES:
                continue
            left,_,right,bottom = det['bbox']
            x = (left+right)/2
            if not x0<=x<=x1:
                self.active.pop(key,None)
                continue
            dy = bottom - (y0+(y1-y0)*(x-x0)/(x1-x0))
            side = 0 if abs(dy)<max(3,h*.006) else (1 if dy>0 else -1)
            before,_,crossed = self.active.get(key,(0,self.tick,False))
            crossed = crossed or before*side<0
            self.active[key] = (side or before,self.tick,crossed)
            if crossed:
                writer.add(det,'passage')

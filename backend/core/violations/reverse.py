"""Camera 1 freeway: traffic on the near carriageway should move away."""
from collections import deque
import cv2
import numpy as np


class ReverseMotion:
    """Estimate road motion outside vehicle boxes to remove PTZ pan and zoom."""

    def __init__(self):
        self.previous = None
        self.points = {}
        self.history = {}
        self.confirmed = set()

    def process(self, frame, detections, writer):
        gray = cv2.cvtColor(cv2.resize(frame, (640, 360)), cv2.COLOR_BGR2GRAY)
        mask = np.full_like(gray, 255)
        mask[:32] = 0
        scale = np.array([640/frame.shape[1], 360/frame.shape[0]]*2)
        points = {}
        for det in detections:
            key = det.get('track_id')
            if not key:
                continue
            x,y,r,b = np.rint(np.asarray(det['bbox'])*scale).astype(int)
            mask[max(0,y-5):b+6,max(0,x-5):r+6] = 0
            # Ignore the opposing carriageway, small distant detections and clipped boxes.
            center = (x+r)/2
            if center >= 185 and b-y >= 43 and r < 635 and b < 355:
                points[key] = (center,b,b-y,det)
        transform = self._motion(gray)
        previous = self.points
        self.previous, self.points = (gray,mask), points
        if transform is None:
            self.history.clear()
            return
        self.history = {k:v for k,v in self.history.items() if k in points and k in previous}
        for key,(cx,b,height,det) in points.items():
            if key in self.confirmed:
                writer.add(det, 'wrong_way')
                continue
            if key not in previous:
                continue
            x,y,h,_ = previous[key]
            px,py = transform @ [x,y,1]
            dx,dy = cx-px,b-py
            hist = self.history.setdefault(key, deque(maxlen=15))
            if abs(dy) > .16*h or abs(dx) > .23*h or not .75*h <= height <= 1.25*h:
                hist.clear()
                continue
            hist.append((dy/height,dx/height))
            if len(hist) < 10:
                continue
            advance = sum(v for v,_ in hist)
            lateral = abs(sum(u for _,u in hist))
            if (advance >= .115 and advance >= .42*lateral
                    and sum(v>.003 for v,_ in hist)>=7):
                self.confirmed.add(key)
                writer.add(det, 'wrong_way')

    def _motion(self, gray):
        if self.previous is None:
            return None
        prev, mask = self.previous
        p = cv2.goodFeaturesToTrack(prev, 220, .008, 8, mask=mask)
        if p is None or len(p)<24:
            return None
        q,st,err = cv2.calcOpticalFlowPyrLK(prev, gray, p, None, winSize=(19,19), maxLevel=3)
        good = (st.ravel()>0) & (err.ravel()<30)
        if good.sum()<24:
            return None
        matrix, inliers = cv2.estimateAffinePartial2D(p[good], q[good], ransacReprojThreshold=2)
        if (matrix is None or inliers.sum()<24 or inliers.mean()<.5
                or not .94 <= matrix[0,0] <= 1.06):
            return None
        return matrix

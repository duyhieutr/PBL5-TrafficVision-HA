"""Reuse the existing YOLO model and its lock. Slice the original BGR image only."""
import numpy as np
from ...utils.logger import stream_logger as logger


class SlicedDetector:
    def __init__(self):
        self.cursor = self.passes = self.tiles = 0
        self.state = "off"

    def apply(self, detector, frame, full, rules, frame_number, confidence):
        if not rules.get("enableSahi"):
            self.state = "off"
            return full
        try:
            every = max(1, min(30, int(rules.get("sahiEvery", 5))))
            if (frame_number - 1) % every and self.state != "off":
                return full
            from sahi.slicing import get_slice_bboxes
            from sahi.postprocess.combine import batched_nms
            h, w = frame.shape[:2]
            roi = rules.get("sahiRoi") or [.30, .1, .70, .39]
            x, y, right, bottom = [round(v*s) for v, s in zip(roi, (w,h,w,h))]
            if not (0 <= x < right <= w and 0 <= y < bottom <= h):
                raise ValueError("Bad ROI")
            size = min(960, max(320, int(rules.get("sahiSize", 640))))
            overlap = min(.4, max(0., float(rules.get("sahiOverlap", .2))))
            boxes = get_slice_bboxes(bottom-y, right-x, size, size, False, overlap, overlap)
            # Bound the cost even if the user draws the full frame on a 4K source.
            self.tiles = min(2, len(boxes))
            merged = list(full)
            for i in range(self.tiles):
                a,b,c,d = boxes[(self.cursor+i) % len(boxes)]
                ox, oy = a+x, b+y
                tile = frame[oy:y+d, ox:x+c]
                for det in detector.detect(tile, conf=confidence):
                    x0,y0,x1,y1 = det["bbox"]
                    if x1 <= x0 or y1 <= y0:
                        continue
                    # Drop fragments cut on internal tile edges.
                    if ((x0 <= 1 and ox > 0) or (y0 <= 1 and oy > 0)
                            or (x1 >= c-a-1 and c+x < w) or (y1 >= d-b-1 and d+y < h)):
                        continue
                    merged.append({**det, "bbox": [x0+ox,y0+oy,x1+ox,y1+oy]})
            self.cursor = (self.cursor+self.tiles) % max(1,len(boxes))
            if len(merged) > len(full):
                names = {name:i for i,name in enumerate(sorted({d["class_name"] for d in merged}))}
                rows = np.array([[*d["bbox"], d["confidence"], names[d["class_name"]]]
                                 for d in merged], dtype=np.float32)
                keep = batched_nms(rows, match_metric="IOU", match_threshold=.5)
                merged = [merged[i] for i in keep]
            self.passes += 1
            self.state = "on"
            return merged
        except Exception:
            if self.state != "error":
                logger.exception("SAHI không khả dụng, tiếp tục YOLO toàn cảnh")
            self.state = "error"
            return full

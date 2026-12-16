"""Jetson Nano · Python 3.6. Loopback-only Edge AI video, one shared inference worker."""
import socket
import json, os, subprocess, threading, time, select
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from pathlib import Path
from collections import deque
import numpy as np
import cv2

BASE = Path('/mnt/sdcard/pbl5-edge')
recorder = None
W, H, SIZE = 960, 540, 416
cv2.setNumThreads(1)
clock = time.monotonic
class Engine:
    def __init__(self):
        import tensorrt as trt
        import pycuda.driver as cuda
        import pycuda.autoinit
        self.cuda = cuda
        self.logger = trt.Logger(trt.Logger.ERROR)
        self.rt = trt.Runtime(self.logger)
        self.engine = self.rt.deserialize_cuda_engine((BASE/'best1.engine').read_bytes())
        assert self.engine and self.engine.num_bindings == 2
        self.ctx = self.engine.create_execution_context()
        self.labels = json.loads((BASE/'classes.json').read_text())
        self.arr = [np.empty(tuple(self.engine.get_binding_shape(i)), dtype=trt.nptype(self.engine.get_binding_dtype(i))) for i in (0,1)]
        assert self.engine.binding_is_input(0) and self.arr[0].shape == (1,3,SIZE,SIZE)
        assert self.arr[1].shape == (1,4+len(self.labels),3549)
        self.gpu = [cuda.mem_alloc(int(x.nbytes)) for x in self.arr]
        self.ptrs = [int(x) for x in self.gpu]
        print('READY',cuda.Context.get_device().name(),self.arr[1].shape,flush=True)

    def detect(self, img, offset=(0, 0)):
        h, w = img.shape[:2]
        scale = SIZE / float(w)
        rh = int(round(h * scale))
        top = (SIZE - rh) // 2
        x, y = self.arr
        x.fill(114 / 255.)
        small = img if (w, h) == (SIZE, SIZE) else cv2.resize(img, (SIZE, rh))
        x[0, :, top:top+rh, :] = small[:, :, ::-1].transpose(2, 0, 1)
        x[0, :, top:top+rh, :] *= 1/255.
        self.cuda.memcpy_htod(self.gpu[0], x)
        if not self.ctx.execute_v2(self.ptrs):
            raise RuntimeError('TensorRT execution failed')
        self.cuda.memcpy_dtoh(y, self.gpu[1])
        return decode(y[0], self.labels, scale, top, offset, w, h)

    def predict(self, img, tile=None):
        # Both passes must see original pixels. Draw only after merging.
        full = self.detect(img)
        extra = []
        if tile is not None:
            left, top = TILES[tile]
            region = img[top:top+SIZE, left:left+SIZE]
            extra = self.detect(region, (left, top))
        boxes = merge(full, extra)
        if recorder is not None:
            try:
                recorder.update(img,boxes,self)
            except Exception as exc:
                recorder.errors += 1
                if recorder.errors <= 3:
                    print('event error',type(exc).__name__,flush=True)
        return render(img, boxes), len(boxes), len(boxes) - len(full)


# Three overlapping views along the upper road. Reuse the fixed 416x416 engine.
TILES = ((0, 0), ((W-SIZE)//2, 0), (W-SIZE, 0))
EVERY = 5
VEHICLES = ('car', 'truck', 'bus', 'motorcycle')


def decode(pred, labels, scale, top, offset, w, h):
    scores = pred[4:].max(axis=0)
    idx = np.flatnonzero(scores >= .50)
    if not len(idx):
        return []
    classes = pred[4:, idx].argmax(axis=0)
    xywh = pred[:4, idx].T.copy()
    xywh[:, 1] -= top
    xywh /= scale
    boxes = np.column_stack((xywh[:, :2]-xywh[:, 2:]/2, xywh[:, :2]+xywh[:, 2:]/2))
    boxes[:, ::2] = np.clip(boxes[:, ::2], 0, w-1)
    boxes[:, 1::2] = np.clip(boxes[:, 1::2], 0, h-1)
    area = np.prod(boxes[:, 2:]-boxes[:, :2], axis=1)
    ox, oy = offset
    valid = area > 0
    # Ignore fragments cut by a tile boundary inside the image.
    if ox: valid &= boxes[:, 0] > 1
    if oy: valid &= boxes[:, 1] > 1
    if ox+w < W: valid &= boxes[:, 2] < w-2
    if oy+h < H: valid &= boxes[:, 3] < h-2
    order = np.argsort(-scores[idx])
    order = order[valid[order]][:500]
    found = []
    while order.size and len(found) < 100:
        i = order[0]
        order = order[1:]
        a, b, c, d = map(int, boxes[i])
        if a < c and b < d:
            found.append((a+ox, b+oy, c+ox, d+oy, labels[str(classes[i])], float(scores[idx[i]])))
        extent = np.maximum(0, np.minimum(boxes[i, 2:], boxes[order, 2:]) -
                            np.maximum(boxes[i, :2], boxes[order, :2]))
        overlap = np.prod(extent, axis=1)
        iou = overlap / (area[i]+area[order]-overlap+1e-6)
        order = order[(iou <= .45) | (classes[order] != classes[i])]
    return found


def duplicate(p, q):
    a, b, c, d, name, _ = p
    x, y, u, v, other, _ = q
    if name != other and not (name in VEHICLES and other in VEHICLES):
        return False
    overlap = max(0, min(c, u)-max(a, x)) * max(0, min(d, v)-max(b, y))
    size, size2 = (c-a)*(d-b), (u-x)*(v-y)
    return (overlap > .45*(size+size2-overlap)
            or (name == other and overlap > .8*min(size, size2)))


def merge(full, extra):
    # Keep the full-frame result stable. Only supplement missing vehicles.
    kept = list(full)
    for box in extra:
        if box[4] in VEHICLES and not any(duplicate(box, p) for p in kept):
            kept.append(box)
    return kept


def render(img, boxes):
    vehicles = 0
    for a, b, c, d, name, score in boxes:
        vehicles += int(name in VEHICLES)
        color = (60, 200, 255) if name in ('no_helmet', 'light_red') else (90, 235, 120)
        cv2.rectangle(img, (a, b), (c, d), color, 2)
        text = '%s %.0f%%' % (name, score*100)
        pos = (min(a, W-145), max(b-5, 15))
        for col, weight in [((20, 25, 30), 3), (color, 1)]:
            cv2.putText(img, text, pos, cv2.FONT_HERSHEY_SIMPLEX, .44, col, weight, cv2.LINE_AA)
    return vehicles


def inputs():
    # A single decoder per playback, shared by all viewers.
    cmd=['ffmpeg','-nostdin','-loglevel','error','-threads','2','-re','-i',str(BASE/'jetson.mp4'),
         '-an','-threads','2','-f','rawvideo','-pix_fmt','bgr24','pipe:1']
    proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,bufsize=0)
    print('SOURCE jetson.MP4',flush=True)
    seen=False
    try:
        while True:
            b=bytearray()
            deadline=clock()+5
            while len(b)<W*H*3:
                if not select.select([proc.stdout],[],[],max(0,deadline-clock()))[0]: raise RuntimeError('decoder timeout')
                chunk=os.read(proc.stdout.fileno(),W*H*3-len(b))
                if not chunk: break
                b.extend(chunk)
            if len(b)!=W*H*3: break
            seen=True
            yield np.frombuffer(b,np.uint8).reshape(H,W,3)
    finally:
        if proc.poll() is None:
            try: proc.wait(timeout=.2)
            except subprocess.TimeoutExpired: proc.terminate()
        proc.stdout.close()
        try: proc.wait(timeout=1)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
    if not seen or proc.returncode:
        raise RuntimeError('decoder exited with %s' % proc.returncode)

state=threading.Condition()
packet=None
eof=False
start_playback=threading.Event()
restart=threading.Event()
generation=0
def capture():
    global packet,eof
    try:
        for img in inputs():
            with state:
                if restart.is_set(): break
                packet=img
                state.notify_all()
    finally:
        with state:
            eof=True
            state.notify_all()

cache=threading.Condition()
result=None
slicing=True


def status():
    with cache:
        return dict(result[1], sent=recorder.sent, pending=len(list(recorder.pending.glob('*.json'))),
                    event_errors=recorder.errors, slicing=slicing, slice_every=EVERY, tile_count=len(TILES))


def run():
    global result,packet,recorder
    from events import Recorder
    recorder = Recorder()
    model=Engine()
    global generation,eof
    while True:
        with state:
            packet=None
            eof=False
        recorder.reset_tracks()
        with cache:
            generation+=1
            restart.clear()
            start_playback.clear()
            result=(clock(),dict(source="video",device="Jetson Nano",state="ready",frame=0,fps=0,vehicles=0,
                inference_ms=0,slice_passes=0,extra_boxes=0,slice_frame_ms=None,generation=generation),None)
            cache.notify_all()
        start_playback.wait()
        if restart.is_set(): continue
        decoder=threading.Thread(target=capture,daemon=True)
        decoder.start()
        play(model)
        decoder.join()
        if not restart.is_set():
            del model
            restart.wait()
            model=Engine()
        restart.wait()

def play(model):
    global result,packet
    ticks=deque(maxlen=31)
    seq=passes=extra=0
    last_slice_ms=None
    countdown=0
    while True:
        with state:
            if not state.wait_for(lambda:packet is not None or eof or restart.is_set(),timeout=15): raise RuntimeError('capture stalled')
            if restart.is_set(): return
            if packet is None: break
            img=packet
            packet=None
        with cache:
            enabled=slicing
        tile=passes % len(TILES) if enabled and countdown==0 else None
        start=clock()
        count,n,added=model.predict(img,tile)
        ms=round((clock()-start)*1000,1)
        if tile is not None:
            last_slice_ms=ms
            passes+=1
            extra+=added
            countdown=EVERY-1
        else:
            countdown=max(0,countdown-1) if enabled else 0
        # Only shrink the browser preview after full-resolution inference.
        preview = cv2.resize(img, (576, 324), interpolation=cv2.INTER_AREA)
        ok,buf=cv2.imencode('.jpg',preview,[cv2.IMWRITE_JPEG_QUALITY,52])
        if not ok: continue
        now=clock(); ticks.append(now); seq+=1
        stats=dict(source="video",state="playing",generation=generation,frame=seq,vehicles=count,objects=n,inference_ms=ms,
                   slice_passes=passes,extra_boxes=extra,slice_frame_ms=last_slice_ms,
                   fps=round((len(ticks)-1)/max(.001,now-ticks[0]),1),model='best1 · TensorRT',device='Jetson Nano')
        with cache:
            result=(now,stats,buf.tobytes())
            cache.notify_all()
        if seq==1 or seq%300==0: print(json.dumps(stats),flush=True)

    with cache:
        stats=dict(result[1],state="ended",fps=0)
        result=(clock(),stats,result[2])
        cache.notify_all()
    print('FINISHED',seq,flush=True)

class Web(ThreadingMixIn,HTTPServer):
    daemon_threads=True
    allow_reuse_address=True

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def authorize(self, control=False):
        self.connection.settimeout(6)
        origin=self.headers.get('Origin','')
        allowed={'http://'+ip+':'+port for ip in ['localhost','127.0.0.1','192.0.2.11','192.0.2.12','192.0.2.100'] for port in ['3000','3001','3002','18093']}
        if self.headers.get('Host') not in ('127.0.0.1:18093','localhost:18093') or ((origin or control) and origin not in allowed):
            self.send_error(403)
            return False
        return True

    def control_reply(self, code):
        self.send_response(code)
        self.send_header('Access-Control-Allow-Origin', self.headers['Origin'])
        self.send_header('Access-Control-Allow-Methods', 'POST')
        self.send_header('Access-Control-Allow-Headers', 'X-PBL5-Slicing, X-PBL5-Replay')
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()

    def do_OPTIONS(self):
        if not self.authorize(True): return
        self.control_reply(204 if self.path in ('/slicing','/replay') else 404)

    def do_POST(self):
        global slicing
        if not self.authorize(True): return
        if self.path=='/replay':
            if self.headers.get('X-PBL5-Replay')!='reload':
                self.control_reply(400)
                return
            with cache:
                previous=generation
                restart.set()
                start_playback.set()
                with state:
                    state.notify_all()
                ready=cache.wait_for(lambda:generation>previous,timeout=10)
            self.control_reply(204 if ready else 503)
            return
        if self.path!='/slicing':
            self.control_reply(404)
            return
        value=self.headers.get('X-PBL5-Slicing')
        if value not in ('on','off'):
            self.control_reply(400)
            return
        with cache:
            locked=not result or result[1]['state']=='ended'
            if not locked:
                slicing=value=='on'
        self.control_reply(409 if locked else 204)

    def do_GET(self):
        if not self.authorize(): return
        origin=self.headers.get('Origin','')
        path=self.path.split('?')[0]
        if path not in ('/','/status','/stream','/frame.jpg'):
            self.send_error(404);return
        r=result
        if path=='/stream' and r and r[1]['state']=='ready':
            start_playback.set()
            with cache:
                cache.wait_for(lambda:result[1]['state']!='ready',timeout=12)
                r=result
        if path!="/" and (not r or (r[1]['state']=='playing' and clock()-r[0]>5) or (path!='/status' and not r[2])):
            self.send_error(503);return
        self.send_response(200)
        if origin:self.send_header('Access-Control-Allow-Origin',origin)
        self.send_header('Cache-Control','no-store')
        if path=='/stream':
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32768)
            self.send_header('Content-Type','multipart/x-mixed-replace; boundary=jetson')
            self.end_headers()
            try:
                while True:
                    if r[1]['state']!='playing':
                        self.wfile.write(b'--jetson--\r\n');return
                    buf=r[2]
                    self.wfile.write(b'--jetson\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n'%len(buf)+buf+b'\r\n')
                    with cache:
                        if not cache.wait_for(lambda: result is not r,timeout=5): return
                        r=result
            except OSError: return
        if path=='/': mime,body='text/html; charset=utf-8',(BASE/'index.html').read_bytes()
        elif path=='/status': mime,body='application/json',json.dumps(status()).encode()
        else: mime,body='image/jpeg',r[2]
        self.send_header('Content-Type',mime); self.send_header('Content-Length',str(len(body)))
        self.end_headers(); self.wfile.write(body)

if __name__=='__main__':
    server=Web(('127.0.0.1',18093),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    run()

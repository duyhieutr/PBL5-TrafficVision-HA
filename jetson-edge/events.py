"""Camera 3, fixed jetson.mp4 view at 960x540. No generic crossings."""
import base64, datetime, json, os, subprocess, threading, time, urllib.request, uuid
from collections import deque
from pathlib import Path
import cv2
import numpy as np

BASE = Path(__file__).resolve().parent
API = 'http://192.0.2.100:8002/v1/violations/record'
STOP_Y = 252
TYPES = ('car','truck','bus','motorcycle')

def jpeg(img):
    ok, data = cv2.imencode('.jpg',img,[cv2.IMWRITE_JPEG_QUALITY,84])
    return 'data:image/jpeg;base64,'+base64.b64encode(data).decode() if ok else None

def read_text(img):
    scale = 256./max(img.shape[:2])
    small = cv2.resize(img,None,fx=scale,fy=scale)
    x,y = (256-small.shape[1])//2,(256-small.shape[0])//2
    square = np.full((256,256,3),114,np.uint8)
    square[y:y+small.shape[0],x:x+small.shape[1]] = small
    env = dict(os.environ,PYTHONPATH=str(BASE/'packages'),OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    value = subprocess.check_output(['/usr/bin/python3.8','-S',str(BASE/'read_plate.py')],
                                    input=square.tobytes(),env=env,timeout=25)
    return value.decode().strip() or None

def red_signal(frame):
    # Straight signal on the right. Exclude the separate green turn arrow.
    b,g,r = cv2.split(frame[58:74,719:739].astype(np.int16))
    return np.count_nonzero((r>165)&(r-g>65)&(r-b>45)) >= 12

def match(old,new):
    if old[4] != new[4]: return 0
    x,y,a,b = old[:4]
    l,t,r,d = new[:4]
    overlap = max(0,min(a,r)-max(x,l))*max(0,min(b,d)-max(y,t))
    return overlap/float((a-x)*(b-y)+(r-l)*(d-t)-overlap+1)

def associate(vehicles,parts):
    linked = {}
    for p in parts:
        cx,cy = (p[0]+p[2])/2,(p[1]+p[3])/2
        targets = []
        for i,v in enumerate(vehicles):
            x,y,a,b = v[:4]
            if not x<cx<a: continue
            if p[4]=='license_plate':
                if not y<cy<b: continue
            elif v[4]!='motorcycle' or not y-(b-y)*.65<cy<y+(b-y)*.45:
                continue
            targets.append(i)
        if len(targets)==1:
            k=(targets[0],p[4])
            if k not in linked or linked[k][5]<p[5]: linked[k]=p
    return linked

class Recorder:
    def reset_tracks(self):
        self.session=uuid.uuid4().hex[:16]
        self.n=0
        self.tracks={}
        self.red=0
    def __init__(self):
        self.reset_tracks()
        self.pending=BASE/'pending'
        self.pending.mkdir(mode=0o700,exist_ok=True)
        self.sent=0
        self.errors=0
        self.wakeup=threading.Event()
        threading.Thread(target=self.deliver,daemon=True).start()

    def deliver(self):
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        delay=1
        while True:
            self.wakeup.wait(delay)
            self.wakeup.clear()
            for f in sorted(self.pending.glob('*.json')):
                try:
                    record=json.loads(f.read_text())
                    data=record['images']['plate_crop']
                    if data and 'license_plate' not in record:
                        try:
                            img=cv2.imdecode(np.frombuffer(base64.b64decode(data.split(',')[1]),np.uint8),1)
                            record['license_plate']=read_text(img)
                        except Exception as exc:
                            print('OCR unavailable',type(exc).__name__,flush=True)
                            record['license_plate']=None
                        tmp=f.with_suffix('.ocr')
                        tmp.write_text(json.dumps(record))
                        tmp.replace(f)
                    req=urllib.request.Request(API,data=json.dumps(record).encode(),
                                               headers={'Content-Type':'application/json'})
                    with opener.open(req,timeout=8) as resp:
                        if not json.load(resp).get('success'): raise ValueError()
                    f.unlink()
                    self.sent+=1
                    delay=1
                    print('Camera 3 delivered',self.sent,flush=True)
                except Exception as exc:
                    self.errors+=1
                    print('Camera 3 queued',type(exc).__name__,flush=True)
                    delay=min(15,delay*2)
                    break

    def update(self,img,boxes,model):
        self.n+=1
        self.red=self.red+1 if red_signal(img) else 0
        self.tracks={k:t for k,t in self.tracks.items() if self.n-t['last']<=8}
        vs=[v for v in boxes if v[4] in TYPES]
        parts=associate(vs,[p for p in boxes if p[4] in ('helmet','no_helmet','license_plate')])
        pairs=sorted(((match(t['box'],v),i,k) for i,v in enumerate(vs)
                      for k,t in self.tracks.items()),reverse=True)
        assigned={}
        for score,i,k in pairs:
            if score<.24: break
            if i not in assigned and k not in assigned.values(): assigned[i]=k
        for i,v in enumerate(vs):
            x,y,a,b,kind,conf=v
            k=assigned.get(i,'%s-%s-%s'%(self.session,self.n,i))
            t=self.tracks.setdefault(k,dict(helmet=deque(maxlen=5),sent=set(),armed=None,passed=0))
            t.update(box=v,last=self.n)
            tags=[]
            head=parts.get((i,'no_helmet'))
            t['helmet'].append(bool(head and head[5]>=.7 and (i,'helmet') not in parts))
            if sum(t['helmet'])>=3 and t['helmet'][-1]: tags.append('no_helmet')
            # Moving away, require prior approach and two observations across the line.
            cx=(a+x)/2
            if self.red<3 or not 335<cx<608:
                t.update(armed=None,passed=0)
            elif b>=STOP_Y+8:
                t.update(armed=(cx,self.n),passed=0)
            elif t['armed'] and self.n-t['armed'][1]<=25 and abs(cx-t['armed'][0])<45:
                t['passed']=t['passed']+1 if b<=STOP_Y-7 else 0
                if t['passed']>=2: tags.append('red_light')
            # Only a stable crossing on the near carriageway creates a preview.
            if 225 < cx < 690 and b >= STOP_Y+8:
                t['approach'] = self.n
            crossed = (225 < cx < 690 and b < STOP_Y-7 and
                       self.n-t.get('approach', -1000) <= 30)
            if t['sent'] - {'passage'}:
                continue
            if tags:
                tags = ['red_light' if 'red_light' in tags else 'no_helmet']
            elif crossed and not t['sent']:
                tags = ['passage']
            if not tags: continue
            if len(list(self.pending.glob('*.json')))>=48:
                self.errors+=1
                continue
            vehicle=img[y:b,x:a]
            plate=parts.get((i,'license_plate'))
            crop=None
            if tags == ['passage']:
                plate = None
            elif plate:
                l,h,r,d=plate[:4]
                crop=img[h:d,l:r]
            elif max(a-x,b-y)>=35:
                # One extra local pass only on a confirmed event.
                size=max(a-x,b-y)
                square=np.zeros((size,size,3),np.uint8)
                square[:b-y,:a-x]=vehicle
                found=[p for p in model.detect(square) if p[4]=='license_plate']
                if found:
                    l,h,r,d=max(found,key=lambda p:p[5])[:4]
                    crop=vehicle[h:d,l:r]
            has_plate=crop is not None and crop.shape[1]>=18 and crop.shape[0]>=7
            evidence=img.copy()
            cv2.rectangle(evidence,(x,y),(a,b),(0,0,255),2)
            if 'red_light' in tags: cv2.line(evidence,(335,STOP_Y),(608,STOP_Y),(0,200,255),2)
            if head and 'no_helmet' in tags: cv2.rectangle(evidence,head[:2],head[2:4],(0,0,255),2)
            if tags == ['passage']:
                evidence = cv2.resize(evidence,(480,270),interpolation=cv2.INTER_AREA)
            record=dict(timestamp=(datetime.datetime.utcnow()+datetime.timedelta(hours=7)).isoformat(),
                camera_id='jetson-edge-video',camera_name='Camera 3',location='Jetson Nano · jetson.mp4',
                vehicle_type=kind,track_id=k,status='detected',violation_tags=tags,
                confidence=float(conf),images=dict(full_frame=jpeg(evidence),vehicle_crop=jpeg(vehicle),
                plate_crop=jpeg(crop) if has_plate else None))
            tmp=self.pending/(k+'-'+tags[0]+'.tmp')
            tmp.write_text(json.dumps(record))
            tmp.replace(tmp.with_suffix('.json'))
            t['sent'].update(tags)
            self.wakeup.set()

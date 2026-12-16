"""Máy 1. Publish only fixed aggregate states. No inbound server or raw logs."""
import base64
import os
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import time
import requests
from cryptography.hazmat.primitives.serialization import load_pem_private_key

BACKEND = Path(__file__).resolve().parents[1]
URL = os.environ.get('PBL5_STATUS_URL', '')
KEY = Path.home()/'.config/pbl5/monitor.key'
def mark(ok):
    return 'pass' if ok else 'fail'

def probe(address):
    try:
        with requests.Session() as session:
            session.trust_env=False
            r=session.get('http://127.0.0.1:'+address,timeout=4,allow_redirects=False)
            if r.status_code==200:
                if address=='3000/':
                    return '<html' in r.text.lower()
                return r.json()
    except (ValueError,requests.RequestException):
        pass
    return None

def runtime():
    with ThreadPoolExecutor(7) as pool:
        web,api,db,cam,listing,ha,jet=pool.map(probe,[
            '3000/','8000/health','8002/health','8000/v1/cameras',
            '8000/v1/violations?limit=1&include_images=false','8000/v1/ha','18093/status'])
    ha=ha or {}
    hosts=ha.get('hosts',[])
    roles=[m.get('role') for m in ha.get('members',[]) if m.get('healthy')]
    master=[h for h in hosts if h.get('vip')]
    vip=len(master)==1 and master[0].get('role')=='MASTER'
    backup=len(hosts)==2 and sum(h.get('role')=='BACKUP' and not h.get('vip') for h in hosts)==1
    full=sorted(roles)==['ARBITER','PRIMARY','SECONDARY']
    js=(jet or {}).get('state')
    out=dict(web=mark(web),api=mark((api or {}).get('status')=='ok'),
             db=mark((db or {}).get('mongodb')=='connected'),
             camera=mark(isinstance(cam,list) and len(cam)>=2),
             list=mark(isinstance(listing,dict) and 'total' in listing),
             vip=mark(vip and len(hosts)==2),backup=mark(backup),
             primary=mark(roles.count('PRIMARY')==1),quorum=mark(full),
             ha=mark(full and vip and backup),
             tunnel=mark(js in ('ready','playing','ended')),stream='wait',edgeQueue='wait')
    if js=='ended':
        out['stream']='end'
    elif js=='playing':
        out['stream']=mark(jet.get('frame',0)>0 and jet.get('fps',0)>0)
    if jet and 'pending' in jet:
        out['edgeQueue']=mark(jet['pending']<48 and jet.get('event_errors',0)==0)
    return out

# Run the project's tests only in a disposable, network-isolated container.
TESTS="""
import json,unittest
class Result(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.passed=[]
    def addSuccess(self,t):
        self.passed.append(t.id())
r=Result()
unittest.defaultTestLoader.discover('backend/tests').run(r)
print(json.dumps(dict(ok=r.passed,failed=[t.id() for t,_ in r.failures+r.errors],passed=r.wasSuccessful() and not r.skipped and r.testsRun>=27)))
"""
GROUPS={'crossing':('test_ai5.Crossing.',4),'tracking':('test_passages.',12),
        'ocr':('test_ai5.MoreEvidence.test_votes',1),'sahi':('test_ai5.MoreEvidence.test_sahi',1),
        'evidence':('test_ai5.MoreEvidence.test_both',1),'retry':('test_passages.PassageTests.test_lost_reply',1),
        'jpeg':('test_video.PreviewTests.',5)}

def tests():
    try:
        image=subprocess.check_output(['docker','inspect','traffic_backend','--format','{{.Image}}'],text=True,timeout=5).strip()
        cmd=['docker','run','--rm','--pull','never','--network','none','--cap-drop','ALL',
             '--security-opt','no-new-privileges','--cpus','1','--memory','2g','--pids-limit','128',
             '-v',str(BACKEND)+':/app/backend:ro','--entrypoint','timeout',image,'70','python','-B','-c',TESTS]
        result=json.loads(subprocess.check_output(cmd,timeout=85,stderr=subprocess.DEVNULL).splitlines()[-1])
        out={'tests':mark(result['passed'])}
        for name,(prefix,count) in GROUPS.items():
            out[name]='fail' if any(i.startswith(prefix) for i in result['failed']) else (
                'pass' if sum(i.startswith(prefix) for i in result['ok'])>=count else 'wait')
        return out
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):
        return {'tests':'wait'}

def snapshot():
    return sorted((str(p),p.stat().st_mtime_ns) for pattern in ('*.py','*.yaml') for p in BACKEND.rglob(pattern) if p.is_file())

def main():
    if not URL.startswith('https://'):
        raise SystemExit('Set PBL5_STATUS_URL to your HTTPS status receiver.')
    key=load_pem_private_key(KEY.read_bytes(),None)
    retry_at=0
    previous=None
    checked={}
    future=None
    with ThreadPoolExecutor(1) as runner:
        while True:
            try:
                current=snapshot()
                if future and future.done():
                    checked=future.result()
                    retry_at=time.monotonic()+60
                    future=None
                if current!=previous or (checked.get('tests')=='wait' and time.monotonic()>=retry_at):
                    checked={}
                    if future is None:
                        previous=current
                        future=runner.submit(tests)
                checks={**runtime(),**checked}
                if future or current!=previous:
                    checks['tests']='wait'
                body=json.dumps(dict(time=int(time.time()*1000),checks=checks)).encode()
                headers={'X-Signature':base64.b64encode(key.sign(body)).decode(),'Content-Type':'application/json'}
                r=requests.post(URL,data=body,headers=headers,timeout=6,allow_redirects=False)
                print('HTTP',r.status_code,checks,flush=True)
            except Exception as exc:
                print(type(exc).__name__,flush=True)
            time.sleep(10)

if __name__=='__main__':
    main()

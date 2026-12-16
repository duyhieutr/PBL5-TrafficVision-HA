import edge,events,time,threading
import numpy as np
class Engine:
    def predict(self,*args): return 0,0,0
def frames():
    for _ in range(7):
        time.sleep(.06)
        yield np.zeros((36,64,3),np.uint8)
events.Recorder.__init__=lambda self:None
edge.Engine=Engine
edge.inputs=frames
threading.Thread(target=edge.run,daemon=True).start()
def wait(state):
    with edge.cache:
        assert edge.cache.wait_for(lambda:edge.result and edge.result[1]['state']==state,timeout=2)
class Request:
    path='/replay'
    headers={'X-PBL5-Replay':'reload'}
    def authorize(self,*args):return True
    def control_reply(self,code): assert code==204
def reload():
    previous=edge.recorder.session
    edge.Handler.do_POST(Request())
    assert edge.recorder.session!=previous and edge.result[1]['frame']==0
wait('ready')
reload()
edge.start_playback.set()
wait('playing')
reload()
edge.start_playback.set()
wait('ended')
time.sleep(.5)
assert edge.result[1]['state']=='ended'
reload()
edge.start_playback.set()
wait('playing')
assert edge.result[1]['frame']==1
wait('ended')
print('OK')

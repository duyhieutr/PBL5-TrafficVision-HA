"""CPU worker invoked only for a cropped plate, using python3.8 on Jetson."""
import json, sys, re
from pathlib import Path
import numpy as np
import onnxruntime as ort

base = Path(__file__).parent

def recognize():
    x = np.frombuffer(sys.stdin.buffer.read(), np.uint8).reshape(256,256,3)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    opts.enable_cpu_mem_arena = False
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    session = ort.InferenceSession(str(base/'ocr.onnx'), opts, providers=['CPUExecutionProvider'])
    inp = x[:,:,::-1].transpose(2,0,1)[None].astype(np.float32)/255.
    pred = session.run(None, {session.get_inputs()[0].name: inp})[0][0]
    alphabet = json.loads((base/'alphabet.json').read_text())
    chars = []
    for i in np.argsort(-pred[4:].max(axis=0)):
        col = pred[:,i]
        if max(col[4:]) < .45:
            break
        cx,cy,w,h = col[:4]
        if any(abs(a-cx)<min(w,c)*.55 and abs(b-cy)<min(h,d)*.55 for a,b,c,d,_ in chars):
            continue
        chars.append((cx,cy,w,h,alphabet[str(col[4:].argmax())]))
    if not 7 <= len(chars) <= 9:
        return ''
    height = np.median([c[3] for c in chars])
    rows = sorted(chars,key=lambda c:c[1])
    gaps = np.diff([c[1] for c in rows])
    cut = int(gaps.argmax()+1) if max(gaps) > height*.45 else len(rows)
    value = ''.join(c[4] for row in (rows[:cut],rows[cut:]) for c in sorted(row,key=lambda c:c[0]))
    return value if re.fullmatch('[0-9]{2}[A-Z][0-9A-Z]?[0-9]{4,5}',value) else ''

if __name__ == '__main__':
    print(recognize())

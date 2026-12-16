from ultralytics import YOLO
import json,os
m=YOLO('/work/best1.pt')
print(m.names,flush=True)
json.dump(m.names,open('/work/classes.json','w'))
m.export(format='onnx',imgsz=416,opset=12,simplify=False,dynamic=False,device='cpu')

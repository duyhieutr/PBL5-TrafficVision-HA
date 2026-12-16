from ultralytics import YOLO
import json
m=YOLO('/work/ocr.pt')
json.dump(m.names,open('alphabet.json','w'))
m.export(format='onnx',imgsz=256,opset=12,simplify=False,dynamic=False,device='cpu')

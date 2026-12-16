import { Modal, Form, InputNumber, Switch, Button, Select, Segmented, Alert } from 'antd'
import { useEffect, useRef, useState } from 'react'
import type { CameraDetectionRules, CameraRoi } from '../types/api'
import { config } from '../config'
export type { CameraDetectionRules } from '../types/api'

interface Props {
  open: boolean
  cameraId: string
  cameraName: string
  rules?: CameraDetectionRules
  onSave: (id: string, rules: CameraDetectionRules) => Promise<void>
  onCancel: () => void
}
type RoiKey = 'sahiRoi' | 'lightRoi'
const defaultFar: CameraRoi = [.3,.1,.7,.39]

function Regions({ id, areas, onChange }: {
  id: string
  areas: Partial<Record<RoiKey, CameraRoi>>
  onChange: (key: RoiKey, area?: CameraRoi) => void
}) {
  const [key,setKey] = useState<RoiKey>('sahiRoi')
  const [failed,setFailed] = useState(false)
  const [loaded,setLoaded] = useState(false)
  const [draft,setDraft] = useState<CameraRoi>()
  const down = useRef<number[]>()
  const xy = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    const clamp = (v:number) => Math.max(0,Math.min(1,v))
    return [clamp((e.clientX-rect.left)/rect.width),clamp((e.clientY-rect.top)/rect.height)]
  }
  const rectangle = (e: React.PointerEvent<HTMLDivElement>): CameraRoi => {
    const [x,y] = xy(e)
    const [a,b] = down.current || [x,y]
    return [Math.min(x,a),Math.min(y,b),Math.max(x,a),Math.max(y,b)]
  }
  return <div className="region-picker">
    <div className="ai5-row">
      <Segmented value={key} onChange={v=>setKey(v as RoiKey)} options={[
        {label:'Vùng xe ở xa',value:'sahiRoi'},{label:'Vùng đèn',value:'lightRoi'}]} />
      <Button type="link" size="small" onClick={()=>onChange(key)}>Đặt lại</Button>
    </div>
    {failed ? <Alert showIcon type="warning" message="Chưa lấy được ảnh. Kiểm tra nguồn và lưu camera trước khi vẽ." /> :
      <div className="region-board" onPointerDown={e=>{
        if (!loaded) return
        down.current=xy(e)
        e.currentTarget.setPointerCapture(e.pointerId)
      }} onPointerMove={e=>{ if (down.current) setDraft(rectangle(e)) }}
      onPointerCancel={()=>{down.current=undefined;setDraft(undefined)}}
      onPointerUp={e=>{
        if (!down.current) return
        const area=rectangle(e)
        if (area[2]-area[0]>.012 && area[3]-area[1]>.012) onChange(key,area)
        down.current=undefined
        setDraft(undefined)
      }}>
        <img draggable={false} alt="Khung hình tham chiếu" onLoad={()=>setLoaded(true)}
          src={config.apiBase+'/v1/cameras/'+encodeURIComponent(id)+'/reference'} onError={()=>setFailed(true)}/>
        {loaded && (['sahiRoi','lightRoi'] as const).map(k=>{
          const a = (k===key && draft) || areas[k] || (k==='sahiRoi' ? defaultFar : undefined)
          return a && <div key={k} className={'roi-box '+k} style={{ left:a[0]*100+'%',top:a[1]*100+'%',width:(a[2]-a[0])*100+'%',height:(a[3]-a[1])*100+'%' }}>
            <span>{k==='sahiRoi'?'SAHI':'Đèn'}</span>
          </div>
        })}
      </div>}
    <small>{key==='sahiRoi'?'Kéo để khoanh vùng có xe nhỏ. Khung xanh là vùng dùng khi bật SAHI.':'Khoanh đúng đèn của hướng xe cần giám sát. Nếu để trống, hệ thống xét toàn ảnh.'}</small>
  </div>
}

export default function CameraDetectionRulesModal({open,cameraId,cameraName,rules,onSave,onCancel}:Props) {
  const [form]=Form.useForm()
  const [busy,setBusy]=useState(false)
  const [areas,setAreas]=useState<Partial<Record<RoiKey,CameraRoi>>>({})
  const sahi=Form.useWatch('enableSahi',form)
  const red=Form.useWatch('enableRedLightCheck',form)
  useEffect(()=>{
    if (!open) return
    form.setFieldsValue({
      speedLimit:rules?.speedLimit??60, minConfidence:rules?.minConfidence??.6,
      enableHelmetCheck:rules?.enableHelmetCheck??true, enableSpeedCheck:rules?.enableSpeedCheck??false,
      enableRedLightCheck:rules?.enableRedLightCheck??true, crossingDirection:rules?.crossingDirection??'up',
      allowRightTurn:rules?.allowRightTurn??false, enableSahi:rules?.enableSahi??false,
      sahiSize:rules?.sahiSize??640,sahiEvery:rules?.sahiEvery??5,overlap:Math.round((rules?.sahiOverlap??.2)*100),
    })
    setAreas({sahiRoi:rules?.sahiRoi,lightRoi:rules?.lightRoi})
  },[open,rules,form,cameraId])
  return <Modal open={open} title={'Luật nhận diện · '+cameraName} onCancel={onCancel} width={880}
    okText="Lưu thiết lập" cancelText="Hủy" confirmLoading={busy} onOk={()=>form.submit()}>
    <Form form={form} layout="vertical" className="ai5-form" onFinish={async values=>{
      setBusy(true)
      const {overlap,...other}=values
      try { await onSave(cameraId,{...rules,...other,sahiOverlap:overlap/100,...areas}) }
      finally { setBusy(false) }
    }}>
      <div>
        <div className="ai5-row">
          <Form.Item name="minConfidence" label="Độ tin cậy" rules={[{required:true}]}><InputNumber min={0} max={1} step={.05}/></Form.Item>
          <Form.Item name="speedLimit" label="Giới hạn (km/h)" rules={[{required:true}]}><InputNumber min={1} max={200}/></Form.Item>
        </div>
        {[['enableSpeedCheck','Quá tốc độ'],['enableHelmetCheck','Không đội mũ'],['enableRedLightCheck','Vượt đèn đỏ'],['allowRightTurn','Bỏ qua xe rẽ phải']].map(([name,label])=>
          <div className="ai5-row rule-toggle" key={name}><span>{label}</span>
            <Form.Item name={name} valuePropName="checked" noStyle><Switch aria-label={label} disabled={!red && name==='allowRightTurn'}/></Form.Item>
          </div>)}
        <Form.Item name="crossingDirection" label="Hướng xe qua vạch">
          <Select disabled={!red} options={[{value:'up',label:'Từ dưới lên trên ↑'},{value:'down',label:'Từ trên xuống dưới ↓'}]} />
        </Form.Item>
        <div className="ai5-row rule-toggle"><strong>SAHI · Xe ở xa</strong>
          <Form.Item name="enableSahi" valuePropName="checked" noStyle><Switch aria-label="Bật SAHI" /></Form.Item>
        </div>
        <div className="ai5-row">
          <Form.Item label="Lát (px)" name="sahiSize"><Select disabled={!sahi} options={[480,640,800,960].map(value=>({value,label:value}))}/></Form.Item>
          <Form.Item label="Chồng (%)" name="overlap" rules={[{required:true}]}><InputNumber disabled={!sahi} min={0} max={40} precision={0}/></Form.Item>
          <Form.Item label="Mỗi (khung)" name="sahiEvery" rules={[{required:true}]}><InputNumber disabled={!sahi} min={1} max={30} precision={0}/></Form.Item>
        </div>
        <small>Luân phiên tối đa hai lát mỗi lượt để giảm tải GPU.</small>
      </div>
      {open && <Regions key={cameraId} id={cameraId} areas={areas} onChange={(k,a)=>setAreas(old=>({...old,[k]:a}))} />}
    </Form>
  </Modal>
}

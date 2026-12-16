import { useEffect, useState } from 'react'
import { Button, Popover, Tag } from 'antd'
import { ClusterOutlined } from '@ant-design/icons'
import { config } from '../config'

type Host = { expected:string; actual:string|null; vip:boolean; role:string }
type Member = { host:string; healthy:boolean; role:string }
type Status = { hosts:Host[]; members:Member[]; database:string; local?:string; vip:string }
const nodes = ['192.0.2.11','192.0.2.12','192.0.2.13']
const color = (role?:string) => {
  if (role==='PRIMARY' || role==='MASTER') return 'green'
  if (role==='SECONDARY' || role==='BACKUP') return 'blue'
  if (role==='ARBITER') return 'purple'
  return !role || role==='UNKNOWN' ? 'default' : 'volcano'
}

export default function HaIndicator() {
  const [state,setState]=useState<Status>()
  const [failed,setFailed]=useState(false)
  const [when,setWhen]=useState('')
  useEffect(()=>{
    const controller=new AbortController()
    let timer:number
    const poll=async()=>{
      const request=new AbortController()
      const stop=()=>request.abort()
      controller.signal.addEventListener('abort',stop)
      const timeout=window.setTimeout(stop,5000)
      try {
        const response=await fetch(config.apiBase+'/v1/ha',{cache:'no-store',signal:request.signal})
        if(!response.ok) throw Error()
        const data:Status=await response.json()
        if (!Array.isArray(data.hosts)||!Array.isArray(data.members)) throw Error()
        setState(data)
        setFailed(false)
        setWhen(new Date().toLocaleTimeString('vi-VN'))
      } catch {
        if (!controller.signal.aborted) { setFailed(true);setState(undefined) }
      } finally {
        window.clearTimeout(timeout)
        controller.signal.removeEventListener('abort',stop)
        if(!controller.signal.aborted) timer=window.setTimeout(poll,3500)
      }
    }
    void poll()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[])
  const demo=state?.database==='standalone'
  const holders=state?.hosts.filter(h=>h.vip) || []
  const ready=state && holders.length===1 && state.hosts.some(h=>h.role==='MASTER'&&h.vip)
    && state.hosts.some(h=>h.role==='BACKUP'&&!h.vip)
    && ['PRIMARY','SECONDARY','ARBITER'].every(role=>state.members.some(m=>m.role===role&&m.healthy))
  const fault=state?.hosts.find(h=>h.role==='IP_MISMATCH')
  const text=failed?'Mất kết nối':!state?'Đang kiểm tra':demo?'Bản thử':ready?'Đủ vai trò':'Cần kiểm tra'
  const detail=<div className="ha-content">
    <div className="ai5-row"><strong>Trạng thái dự phòng</strong><small>{when}</small></div>
    <p>{demo?'MongoDB riêng của bản thử. Không kiểm thử chuyển máy ở đây.':failed?'Chưa liên lạc được với máy chủ.':
      holders.length>1?'Cảnh báo hai máy cùng giữ IP ảo.':holders.length===1?
      'IP ảo '+state?.vip+' đang ở '+holders[0].expected:'Chưa xác định được máy giữ IP ảo.'}</p>
    <div className="ha-grid">
      <small>Thiết bị</small><small>Keepalived</small><small>MongoDB</small>
      {nodes.map((ip,i)=>{
        const host=state?.hosts.find(h=>h.expected===ip)
        const member=state?.members.find(m=>m.host===ip)
        return <div key={ip} style={{display:'contents'}}>
          <div><strong>{['Máy 1','Máy 2','Jetson'][i]}</strong>{state?.local===ip&&' · web'}<br/><small>{ip}</small></div>
          <div>{i===2?'—':<Tag color={color(host?.role)}>{host?.role==='IP_MISMATCH'?'Sai IP':host?.role || 'Chưa rõ'}</Tag>}</div>
          <div><Tag color={color(member?.healthy ? member.role : member?'DOWN':undefined)}>{member?.healthy?member.role:member?'Mất kết nối':'Chưa rõ'}</Tag></div>
        </div>
      })}
    </div>
    {fault&&<p>IP thực tế {fault.actual||'chưa có'}. Cấu hình yêu cầu {fault.expected}.</p>}
    {!demo&&state?.database==='unavailable'&&<p>Chưa lấy được trạng thái cụm MongoDB.</p>}
    <small>MASTER giữ IP ảo. PRIMARY nhận thao tác ghi. Hai vai trò có thể ở hai máy khác nhau.</small>
  </div>
  return <Popover content={detail} trigger="click" placement="bottomRight">
    <Button className="ha-trigger" shape="round" icon={<ClusterOutlined/>} aria-label="Trạng thái HA">HA
      <span style={{color:ready?'#16a34a':demo?'#6477e9':'#d68b16'}}>●</span>
      <span className="ha-note">{text}</span>
    </Button>
  </Popover>
}

import { useEffect, useState } from 'react'
import { Badge, Switch, Tag, Typography } from 'antd'

// The browser connects via the local SSH forward. Never send this URL to /v1/stream.
const base = 'http://127.0.0.1:18093'
export const edgeCamera = { id: 'jetson-edge-video', name: 'Camera 3', location: 'Jetson Nano', rtsp: '' }
// A new tab on takeover joins the current stream. Only a browser reload starts a new run.
const navigation = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
let replayRequest: Promise<boolean> | undefined
function replayOnReload() {
  if (navigation?.type !== 'reload' || new URL(navigation.name).pathname !== '/giam-sat') return true
  // Share one request across React StrictMode, zoom and remounts in this document.
  return replayRequest ??= fetch(base + '/replay', {
    method: 'POST', headers: { 'X-PBL5-Replay': 'reload' }, signal: AbortSignal.timeout(13000)
  }).then(response => response.ok).catch(() => false)
}
type Metrics = { generation?: number; source: 'video'; state: 'ready' | 'playing' | 'ended'; frame: number; fps: number; vehicles: number; inference_ms: number; rtt: number
  slicing?: boolean
  slice_every: number
  slice_passes: number
  slice_frame_ms: number | null
  extra_boxes: number
}

export default function EdgeCamera({ focused, toggle }: { focused: boolean; toggle: () => void }) {
  const [info, setInfo] = useState<Metrics>()
  const [error, setError] = useState(false)
  const [saving, setSaving] = useState(false)
  const [warning, setWarning] = useState('')
  async function changeSlices(enabled: boolean) {
    setSaving(true)
    setWarning('')
    try {
      const response = await fetch(base + '/slicing', {
        method: 'POST', headers: { 'X-PBL5-Slicing': enabled ? 'on' : 'off' },
        signal: AbortSignal.timeout(4000)
      })
      if (!response.ok) throw Error()
      setInfo(current => current && { ...current, slicing: enabled })
    } catch {
      setWarning('Chưa đổi được chế độ. Kiểm tra kết nối với Jetson.')
    } finally {
      setSaving(false)
    }
  }
  useEffect(() => {
    let disposed = false
    let timer: number | undefined
    let controller: AbortController | undefined
    async function poll() {
      const start = performance.now()
      controller = new AbortController()
      const timeout = window.setTimeout(() => controller?.abort(), 3500)
      try {
        const response = await fetch(base + '/status', { cache: 'no-store', signal: controller.signal })
        if (!response.ok) throw Error()
        const data = await response.json()
        if (data.device !== 'Jetson Nano' || data.source !== 'video') throw Error()
        if (!disposed) {
          setInfo({ ...data, rtt: Math.round(performance.now() - start) })
          setError(false)
        }
      } catch {
        if (!disposed) setInfo(undefined)
      } finally {
        clearTimeout(timeout)
        if (!disposed) timer = window.setTimeout(poll, 1500)
      }
    }
    async function begin() {
      const replayed = await replayOnReload()
      if (disposed) return
      if (!replayed) setWarning('Chưa phát lại được video Jetson. Kiểm tra kết nối rồi nhấn F5.')
      void poll()
    }
    void begin()
    return () => { disposed = true; controller?.abort(); clearTimeout(timer) }
  }, [])
  const ready = info && !error
  const source = 'jetson.MP4'
  return <div className={'camera-tile-layout' + (focused ? ' is-focused' : '')}>
    <div className={'camera-tile' + (focused ? ' focused' : '')} onDoubleClick={toggle}
      style={{ cursor: focused ? 'zoom-out' : 'zoom-in' }} title="Nhấp đúp để thay đổi kích thước">
      <div className="camera-stream">
        {ready ? <img src={base + (info.state === 'ended' ? '/frame.jpg' : '/stream') + '?run=' + (info.generation ?? 0)} alt="Camera 3 trên Jetson Nano"
          crossOrigin="anonymous" onError={() => setError(true)}
          style={{ width: '100%', height: '100%', objectFit: 'contain', display: 'block' }} />
          : <div className="camera-stream-inner"><div className="camera-stream-text">Đang chờ kết nối Jetson…</div></div>}
      </div>
      {ready && <div className="camera-density-overlay"><Tag color="cyan" style={{ margin: 0 }}>{info.vehicles} xe</Tag></div>}
      <div className="camera-footer">
        <div className="camera-name"><Typography.Text>Camera 3</Typography.Text>
          <Typography.Text type="secondary" style={{marginLeft: 8}}>{ready ? source : 'Jetson Nano'}</Typography.Text>
        </div>
        <Badge status={info?.state === 'ended' ? 'default' : ready ? 'success' : 'warning'} text={info?.state === 'ended' ? 'Đã phát hết' : 'Edge AI'} />
      </div>
    </div>
    {focused && <aside className="camera-performance-panel" aria-label="Hiệu năng Jetson Nano">
      <div className="camera-performance-heading">Jetson Nano</div>
      <div className="camera-performance-state">YOLO11s · TensorRT FP16</div>
      {ready && <dl className="camera-performance-metrics">
        {[['FPS Jetson', info.fps+' FPS'], ['Nhận diện', info.inference_ms+' ms'], ['Phản hồi HTTP', info.rtt+' ms'], ['Khung hình',info.frame]].map(([k,v]) =>
          <div key={k} className="camera-performance-row"><dt>{k}</dt><dd>{v}</dd></div>)}
      </dl>}
      {ready && typeof info.slicing === 'boolean' && <>
        <div className="camera-performance-row" style={{ fontSize: 13 }}>
          <strong>Chia lát (SAHI)</strong>
          <Switch aria-label="Chia lát Camera 3" checked={info.slicing} checkedChildren="Bật"
            unCheckedChildren="Tắt" loading={saving} disabled={info.state === 'ended'} onChange={changeSlices} />
        </div>
        <div className="camera-performance-note">
          {info.slicing ? `Quét thêm 1 vùng mỗi ${info.slice_every} khung hình.` : 'Chỉ nhận diện toàn cảnh.'}
          <div>Lượt quét trong video · {info.slice_passes}</div>
          {info.slice_frame_ms != null && <div>Khung có lát gần nhất · {info.slice_frame_ms} ms</div>}
          {warning && <div role="alert" style={{ color: 'var(--danger)' }}>{warning}</div>}
        </div>
      </>}
      <div className="camera-performance-note" style={{ marginTop: 8 }}>{ready ? source : 'Kiểm tra đường hầm SSH trên laptop.'}</div>
    </aside>}
  </div>
}

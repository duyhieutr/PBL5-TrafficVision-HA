import { useEffect, useState } from 'react'
import { Badge, Tooltip } from 'antd'
import { InfoCircleOutlined } from '@ant-design/icons'
import { getStreamMetrics, type StreamMetrics, type StreamMetricsState } from '../services/camera.service'

const streamStates: Record<StreamMetricsState, {
  label: string
  status: 'default' | 'processing' | 'success' | 'warning' | 'error'
}> = {
  idle: { label: 'Chưa có dữ liệu', status: 'default' },
  starting: { label: 'Đang mở luồng', status: 'processing' },
  streaming: { label: 'Đang phát', status: 'success' },
  reconnecting: { label: 'Đang kết nối lại', status: 'warning' },
  stalled: { label: 'Chưa có khung mới', status: 'warning' },
  ended: { label: 'Đã hết video', status: 'default' },
  stopped: { label: 'Đã dừng', status: 'default' },
  error: { label: 'Lỗi luồng', status: 'error' },
}

function displayNumber(value: number | null | undefined, digits: number): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '—'
  return value.toLocaleString('vi-VN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function Metric({ label, value, unit, description }: {
  label: string
  value: string
  unit?: string
  description?: string
}) {
  return (
    <div className="camera-performance-row">
      <dt>
        {description ? (
          <Tooltip title={description}>
            <span className="camera-performance-label" tabIndex={0}>
              {label} <InfoCircleOutlined aria-hidden="true" />
            </span>
          </Tooltip>
        ) : label}
      </dt>
      <dd>
        <span className="camera-performance-value">{value}</span>
        {unit && <span className="camera-performance-unit">{unit}</span>}
      </dd>
    </div>
  )
}

export default function CameraPerformancePanel({ streamId, cameraName }: {
  streamId: string
  cameraName: string
}) {
  const [metrics, setMetrics] = useState<StreamMetrics | null>(null)
  const [roundTripMs, setRoundTripMs] = useState<number | null>(null)
  const [unavailable, setUnavailable] = useState(false)
  const [paused, setPaused] = useState(false)

  useEffect(() => {
    let disposed = false
    let running = false
    let request: AbortController | null = null
    let pollTimer: number | undefined
    let requestTimer: number | undefined

    const clearPollTimer = () => {
      if (pollTimer !== undefined) window.clearTimeout(pollTimer)
      pollTimer = undefined
    }

    const poll = async () => {
      if (disposed || document.hidden || running) return
      running = true
      const controller = new AbortController()
      request = controller
      let timedOut = false
      const timeout = window.setTimeout(() => {
        timedOut = true
        controller.abort()
      }, 3500)
      requestTimer = timeout
      const started = performance.now()
      try {
        const sample = await getStreamMetrics(streamId, controller.signal)
        const elapsed = performance.now() - started
        if (disposed || document.hidden || controller.signal.aborted) return
        setMetrics(sample)
        setRoundTripMs(elapsed)
        setUnavailable(false)
      } catch {
        if (disposed || document.hidden || (controller.signal.aborted && !timedOut)) return
        setMetrics(null)
        setRoundTripMs(null)
        setUnavailable(true)
      } finally {
        window.clearTimeout(timeout)
        if (request === controller) request = null
        if (requestTimer === timeout) requestTimer = undefined
        running = false
        if (!disposed && !document.hidden) pollTimer = window.setTimeout(poll, 1000)
      }
    }

    const onVisibilityChange = () => {
      clearPollTimer()
      setPaused(document.hidden)
      setMetrics(null)
      setRoundTripMs(null)
      setUnavailable(false)
      if (document.hidden) request?.abort()
      else if (!running) void poll()
    }

    setMetrics(null)
    setRoundTripMs(null)
    setUnavailable(false)
    setPaused(document.hidden)
    document.addEventListener('visibilitychange', onVisibilityChange)
    if (!document.hidden) void poll()

    return () => {
      disposed = true
      clearPollTimer()
      if (requestTimer !== undefined) window.clearTimeout(requestTimer)
      request?.abort()
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [streamId])

  const state = paused
    ? { label: 'Tạm dừng đo khi ẩn tab', status: 'default' as const }
    : unavailable
      ? { label: 'Không nhận được số liệu', status: 'error' as const }
      : (metrics && streamStates[metrics.state]) || streamStates.idle
  const stopped = metrics?.state === 'ended' || metrics?.state === 'stopped'
  const fps = stopped ? 0 : metrics?.fps
  const resolution = metrics?.width && metrics?.height
    ? `${metrics.width} × ${metrics.height}` : '—'

  return (
    <aside className="camera-performance-panel" aria-label={`Hiệu năng luồng ${cameraName}`}>
      <div className="camera-performance-heading">Hiệu năng luồng</div>
      <div className="camera-performance-state"><Badge status={state.status} text={state.label} /></div>
      <dl className="camera-performance-metrics">
        <Metric label="SAHI" value={metrics?.sahi_state === 'on' ? `Bật · ${metrics.sahi_tiles} lát` : metrics?.sahi_state === 'error' ? 'Lỗi · YOLO' : metrics?.sahi_state === 'off' ? 'Tắt' : '—'} unit=""
          description="Số lát cắt bổ sung mỗi lần xử lý. Độ phân giải luồng hiển thị được điều chỉnh riêng." />
        <Metric label="FPS luồng" value={displayNumber(fps, 1)} unit="fps"
          description="Số khung JPEG backend gửi mỗi giây. Không phải tốc độ hiển thị khung hình đo tại trình duyệt." />
        <Metric label="Độ trễ API" value={displayNumber(roundTripMs, 0)} unit="ms"
          description="Thời gian từ lúc trình duyệt gửi yêu cầu lấy số liệu đến khi đọc xong phản hồi JSON. Không phải độ trễ đầu cuối của video." />
        <Metric label="Thời gian mỗi khung" value={displayNumber(metrics?.processing_ms, 1)} unit="ms"
          description="Thời gian đọc nguồn, nhận diện và mã hóa một khung tại backend. Không chỉ riêng thời gian nhận diện của mô hình." />
        <Metric label="Dữ liệu luồng" value={displayNumber(metrics?.bitrate_mbps, 2)} unit="Mbps"
          description="Lượng dữ liệu JPEG backend gửi mỗi giây. Không phải dung lượng đường truyền mạng." />
        <Metric label="Độ phân giải" value={resolution} />
      </dl>
      <div className="camera-performance-note">Cập nhật khoảng 1 giây</div>
    </aside>
  )
}

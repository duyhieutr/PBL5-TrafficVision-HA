import { Badge, Typography, Tag, Button, Tooltip } from 'antd'
import { useMemo, useState, useCallback, useEffect, useRef } from 'react'
import { EditOutlined } from '@ant-design/icons'
import { getStreamUrl, setStreamView, updateCameraRegions } from '../services/camera.service'
import RegionEditorModal from './RegionEditorModal'
import RegionOverlay from './RegionOverlay'
import { useStore } from '../store/useStore'
import { useElementScaler } from '../hooks/useElementScaler'
import CameraPerformancePanel from './CameraPerformancePanel'

const { Text } = Typography

export default function CameraTile({
  cameraId,
  name,
  location,
  rtsp,
  height,
  onDoubleClick,
  focused,
  vehicleDensity = 0 // Mật độ phương tiện mặc định là 0
}: {
  cameraId: string;
  name: string;
  location?: string;
  rtsp?: string;
  height?: number | string;
  onDoubleClick?: () => void;
  focused?: boolean;
  vehicleDensity?: number;
}) {
  const ready = useMemo(() => Boolean(rtsp), [rtsp])
  const { ref: containerRef, toPixel } = useElementScaler<HTMLDivElement>()
  const [editorOpen, setEditorOpen] = useState(false)
  const [snapshot, setSnapshot] = useState<string | undefined>(undefined)
  const [imgError, setImgError] = useState<string | null>(null)
  const [loadedId, setLoadedId] = useState('')
  const revisionRef = useRef(0)
  const regions = useStore((s) => s.settings.cameraRegions)
  const setCameraRegion = useStore((s) => s.setCameraRegion)
  const cameraRegion = regions[cameraId] || {}

  // Gắn số liệu với đúng kết nối MJPEG; phóng to không tạo lại luồng video.
  const streamId = useMemo(() => {
    const prefix = cameraId.replace(/[^A-Za-z0-9_-]/g, '-').slice(0, 40)
    const random = globalThis.crypto?.randomUUID?.()
      || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 14)}`
    return `${prefix}-${random}`
  }, [cameraId, rtsp])
  // Freeze the URL for this connection. A new src would rewind a video file.
  const view = focused ? 'focus' : 'grid'
  const initialView = useMemo(() => view, [streamId])
  const streamSrc = useMemo(() => (rtsp ? getStreamUrl(rtsp, streamId, initialView, cameraId) : undefined),
    [rtsp, streamId, initialView, cameraId])
  useEffect(() => {
    setImgError(null)
    revisionRef.current = 0
  }, [streamSrc])

  useEffect(() => {
    if (loadedId !== streamId || (revisionRef.current === 0 && view === initialView)) return
    const revision = ++revisionRef.current
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort(), 3500)
    void setStreamView(streamId, view, revision, controller.signal)
      .catch(() => { /* Keep the previous resolution on a slow or older server. */ })
      .finally(() => window.clearTimeout(timer))
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [loadedId, streamId, view, initialView])

  // MJPEG can deliver repeated load events. Run one bounded retry series per
  // source, and cancel the old one when the line appears or the tile disappears.
  const hasStopLine = Boolean(cameraRegion.stopLine)
  useEffect(() => {
    if (!rtsp || loadedId !== streamId || hasStopLine) return
    const controller = new AbortController()
    let timer: number | undefined
    let attempts = 0
    const tick = async () => {
      attempts++
      try {
        const img = containerRef.current?.querySelector('img')
        if (!img?.naturalWidth || !img.naturalHeight) throw new Error('Waiting for JPEG')
        const canvas = document.createElement('canvas')
        canvas.width = img.naturalWidth
        canvas.height = img.naturalHeight
        const context = canvas.getContext('2d')
        if (!context) return
        context.drawImage(img, 0, 0)
        const apiBase = (import.meta as any)?.env?.VITE_API_BASE || `${window.location.protocol}//${window.location.hostname}:8000`
        const response = await fetch(`${apiBase}/v1/detection/stopline`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ image: canvas.toDataURL('image/jpeg', 0.9) }),
          signal: controller.signal,
        })
        const line = response.ok && (await response.json())?.stopLine
        if (controller.signal.aborted || useStore.getState().settings.cameraRegions[cameraId]?.stopLine) return
        if (line?.length === 2) {
          const payload = { stopLine: line }
          setCameraRegion(cameraId, payload)
          void updateCameraRegions(cameraId, payload).catch(() => {})
          return
        }
      } catch { /* A later frame can still contain the stop line. */ }
      if (!controller.signal.aborted && attempts < 10) timer = window.setTimeout(tick, 500)
    }
    void tick()
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [cameraId, containerRef, hasStopLine, loadedId, rtsp, setCameraRegion, streamId])

  // Capture a snapshot via backend endpoint; fallback to canvas if needed
  const takeSnapshot = useCallback(async () => {
    if (!rtsp) return
    // Xóa ảnh cũ để tránh hiển thị ảnh trước đó khi mở modal
    setSnapshot(undefined)
    // Ưu tiên chụp trực tiếp từ khung stream đang hiển thị (nhanh, 0ms)
    const el = containerRef.current
    const img = el?.querySelector('img') as HTMLImageElement | null
    if (img && (img.naturalWidth || img.width) > 0) {
      try {
        const canvas = document.createElement('canvas')
        const w = img.naturalWidth || img.width
        const h = img.naturalHeight || img.height
        canvas.width = w
        canvas.height = h
        const ctx = canvas.getContext('2d')
        if (!ctx) throw new Error('No canvas context')
        ctx.drawImage(img, 0, 0, w, h)
        const data = canvas.toDataURL('image/jpeg', 0.92)
        setSnapshot(data)
        // Mở modal sau khi đã có ảnh để tránh race-condition
        setEditorOpen(true)
        return
      } catch {
        // ignore and fallback to backend fetch
      }
    }

    // Nếu không thể chụp từ stream, vẫn mở modal (không có ảnh) để người dùng biết
    setEditorOpen(true)
  }, [rtsp])

  // Revoke blob URL when modal closes or component unmounts
  useEffect(() => {
    return () => {
      if (snapshot && snapshot.startsWith('blob:')) {
        try { URL.revokeObjectURL(snapshot) } catch {}
      }
    }
  }, [snapshot])

  // Xác định màu badge dựa trên mật độ
  const getDensityColor = (density: number) => {
    if (density === 0) return 'default'
    if (density <= 5) return 'success'
    if (density <= 15) return 'warning'
    return 'error'
  }

  // Xác định text mô tả mật độ
  const getDensityText = (density: number) => {
    if (density === 0) return 'Vắng'
    if (density <= 5) return 'Thưa'
    if (density <= 15) return 'Đông'
    return 'Rất đông'
  }

  return (
    <>
    <div className={`camera-tile-layout ${focused ? 'is-focused' : ''}`}>
    <div className={`camera-tile ${focused ? 'focused' : ''}`} onDoubleClick={onDoubleClick} title="Nhấp đúp để phóng to/thu nhỏ" style={{ cursor: focused ? 'zoom-out' : 'zoom-in' }}>
      <div className="camera-stream" style={height ? { height } : undefined} ref={containerRef}>
        {ready && streamSrc && !imgError ? (
          <img
            crossOrigin="anonymous"
            src={streamSrc}
            alt={name}
            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
            onLoad={() => { if (loadedId !== streamId) setLoadedId(streamId) }}
            onError={() => setImgError('Không thể tải stream')}
          />
        ) : (
          <div className="camera-stream-inner">
            <div className="camera-stream-text">
              {imgError ? (
                <>
                  <div>Không thể tải stream</div>
                  {streamSrc && (
                    <div style={{ marginTop: 6 }}>
                      <a href={streamSrc} target="_blank" rel="noreferrer">Mở stream trong tab mới</a>
                    </div>
                  )}
                </>
              ) : (
                'Chưa cấu hình stream'
              )}
            </div>
          </div>
        )}

        {/* Hiển thị overlay vùng đã lưu (read-only) */}
        <RegionOverlay region={cameraRegion} toPixel={toPixel} readOnly />

        {ready && (
          <div className="edit-btn-overlay">
            <Tooltip title="Thiết lập vùng trên ảnh chụp">
              <Button size="small" icon={<EditOutlined />} onClick={takeSnapshot}>Bút</Button>
            </Tooltip>
          </div>
        )}
      </div>

      {/* Hiển thị mật độ phương tiện trên camera */}
      <div className="camera-density-overlay">
        <Tag color={getDensityColor(vehicleDensity)} style={{
          margin: 0,
          fontSize: '11px',
          fontWeight: 600,
          border: 'none',
          borderRadius: '4px'
        }}>
          {vehicleDensity} xe
        </Tag>
        <div className="density-text" style={{
          fontSize: '10px',
          color: 'rgba(255,255,255,0.8)',
          marginTop: '2px',
          textAlign: 'center'
        }}>
          {getDensityText(vehicleDensity)}
        </div>
      </div>

      <div className="camera-footer">
        <div className="camera-name">
          <Text>{name}</Text>
          {location && <Text type="secondary" style={{ marginLeft: 8 }}>• {location}</Text>}
        </div>
        <div>
          <Badge status={ready ? 'success' : 'default'} text={ready ? 'Ready' : 'Idle'} />
        </div>
      </div>
    </div>
    {focused && ready && <CameraPerformancePanel streamId={streamId} cameraName={name} />}
    </div>
    <RegionEditorModal open={editorOpen} cameraId={cameraId} imageSrc={snapshot} onClose={() => setEditorOpen(false)} rtsp={rtsp} />
    </>
  )
}

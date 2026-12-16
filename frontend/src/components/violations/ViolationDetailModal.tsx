import { Modal, Space, Row, Col, Tag, Button, Typography, Select, Input, Spin, Alert } from 'antd'
import toast from 'react-hot-toast'
import { useEffect, useState } from 'react'
import type { Violation, ViolationType } from '../../store/useStore'
import { isPlaceholder } from '../../utils/media'
import { STATUS_TAG_COLOR, violationTypeToTagColor, getViolationTypes } from '../../constants/violations'
import type { ViolationStatus } from '../../store/useStore'
import { clipUrl, getViolationDetail, updateViolation, violationCodes } from '../../services/violations'

const { Text } = Typography
const { Option } = Select

interface ConfirmPayload {
  types?: ViolationType[]
  vehicleType?: string | null
  plate?: string | null
}

export default function ViolationDetailModal({ open, onClose, data, onConfirm, onSkip, readOnly = false }: { open: boolean; onClose: () => void; data?: Violation; onConfirm?: (payload?: ConfirmPayload) => Promise<boolean>; onSkip?: (payload?: ConfirmPayload) => Promise<boolean>; readOnly?: boolean }) {
  const violationLabels = data ? getViolationTypes(data) : []
  const rawCameraName = (data?.cameraName ?? '').trim()
  const normalizedCamera = rawCameraName ? rawCameraName.toLowerCase() : ''
  const tagMatchesCamera = rawCameraName
    ? violationLabels.some((label) => label.toLowerCase() === normalizedCamera)
    : false
  const cameraLabel = tagMatchesCamera
    ? (data?.cameraId ? `Camera ${data.cameraId}` : '')
    : (rawCameraName || (data?.cameraId ? `Camera ${data.cameraId}` : ''))
  const [previewOpen, setPreviewOpen] = useState(false)
  const [previewSrc, setPreviewSrc] = useState<string | null>(null)
  const [acting, setActing] = useState<'confirm' | 'skip' | null>(null)
  const [finalStatus, setFinalStatus] = useState<string | null>(null)
  const [clipSeconds,setClipSeconds]=useState<number>()
  const [vote, setVote] = useState<{ count: number; samples: number }>()
  const needsReview = !!vote && (vote.count < 2 || vote.count * 2 <= vote.samples)
  const [videoOpen, setVideoOpen] = useState(false)
  const [images, setImages] = useState<Violation['images']>()
  const [imagesLoading, setImagesLoading] = useState(false)
  const [imagesError, setImagesError] = useState(false)

  useEffect(() => {
    setClipSeconds(undefined)
    setVote(undefined)
    setImages(undefined)
    setPreviewOpen(false)
    setPreviewSrc(null)
    setVideoOpen(false)
    setImagesError(false)
    setImagesLoading(false)
    if (!open || !data?.id) return
    const controller = new AbortController()
    setImagesLoading(true)
    getViolationDetail(data.id, controller.signal)
      .then((detail) => {
        if (!controller.signal.aborted) {
          setClipSeconds(detail.clip_seconds)
          if (detail.ocr_samples) setVote({count: detail.ocr_votes ?? 0, samples: detail.ocr_samples})
          if (detail.license_plate) setEditablePlate(previous => previous===data.plate || previous===(data.plate||'') ? detail.license_plate! : previous)
          setImages({ overview: detail.images?.full_frame || '',
            vehicle: detail.images?.vehicle_crop || '', plate: detail.images?.plate_crop || '' })
        }
      })
      .catch(() => { if (!controller.signal.aborted) setImagesError(true) })
      .finally(() => { if (!controller.signal.aborted) setImagesLoading(false) })
    return () => controller.abort()
  }, [open, data?.id])

  // State cho các field có thể chỉnh sửa
  const [editableTypes, setEditableTypes] = useState<ViolationType[]>([])
  const [editableVehicleType, setEditableVehicleType] = useState<string>('')
  const [editablePlate, setEditablePlate] = useState<string>('')

  // Reset trạng thái khi mở modal mới hoặc chuyển sang vi phạm khác
  useEffect(() => {
    if (open && data) {
      setActing(null)
      setFinalStatus(null)
      setEditableVehicleType(data.vehicleType || '')
      setEditablePlate(data.plate || '')
    }
  }, [open, data?.id])

  useEffect(() => {
    if (open && data) {
      setEditableTypes((violationLabels.length ? violationLabels : [data.type]) as ViolationType[])
    }
  }, [open, data?.id, violationLabels.join('|')])

  function openPreview(src?: string) {
    if (!src || isPlaceholder(src)) {
      setPreviewSrc(null)
      setPreviewOpen(true)
    } else {
      setPreviewSrc(src)
      setPreviewOpen(true)
    }
  }
  const status = finalStatus ?? data?.status ?? 'Mới'
  const isPending = status === 'Mới'
  const videoUrl = data?.id && clipSeconds ? clipUrl(data.id) : undefined
  async function playClip() {
    if (!data) return
    if (!clipSeconds) {
      try {
        const detail=await getViolationDetail(data.id)
        if (detail.ocr_samples) setVote({count: detail.ocr_votes ?? 0, samples: detail.ocr_samples})
        if (!detail.clip_seconds) {
          toast('Chưa có clip. Nếu hồ sơ vừa tạo, hãy thử lại sau vài giây.')
          return
        }
        setClipSeconds(detail.clip_seconds)
      } catch { toast.error('Không tải được video minh chứng');return }
    }
    setVideoOpen(true)
  }

  const handleConfirm = async () => {
    if (!isPending || readOnly || acting || !data?.trackId) return
    if (!editableTypes.length) {
      toast.error('Chọn ít nhất một lỗi hoặc bấm Bỏ qua.')
      return
    }
    try {
      setActing('confirm')

      // Gửi dữ liệu đã chỉnh sửa lên backend trước khi confirm
      const updateData: {
        violation_tags?: string[]  // Chỉ dùng violation_tags
        vehicle_type?: string
        license_plate?: string
      } = {}
      const payload: ConfirmPayload = {}

      // Map frontend type về backend violation_tags
      if (JSON.stringify(editableTypes) !== JSON.stringify(violationLabels)) {
        updateData.violation_tags = editableTypes.map(label => violationCodes[label])
      }
      payload.types = [...editableTypes]
      if (editableVehicleType !== (data.vehicleType || '')) {
        updateData.vehicle_type = editableVehicleType || undefined
        payload.vehicleType = editableVehicleType || null
      }
      if (editablePlate !== (data.plate || '')) {
        updateData.license_plate = editablePlate || undefined
        payload.plate = editablePlate
      }

      // Update violation nếu có thay đổi
      if (Object.keys(updateData).length > 0) {
        try {
          await updateViolation(data.trackId, updateData)
          toast.success('Đã cập nhật thông tin vi phạm')
        } catch (e) {
          console.error('Lỗi update violation:', e)
          toast.error('Lỗi cập nhật thông tin, vẫn tiếp tục xác nhận')
        }
      }

      // Gọi onConfirm để confirm violation
      // Backend sẽ tự động gửi Discord notification
      const ok = await Promise.resolve(onConfirm?.(payload))

      // Chỉ cập nhật cục bộ khi thao tác thành công
      if (ok === true) {
        setFinalStatus('Đã xác nhận')
        toast.success('Đã xác nhận vi phạm')
      }
    } finally {
      setActing(null)
    }
  }

  const handleSkip = async () => {
    if (!isPending || readOnly || acting) return
    try {
      setActing('skip')
      const payload: ConfirmPayload = {
        types: editableTypes.length
          ? [...editableTypes]
          : (violationLabels.length
            ? [...violationLabels] as ViolationType[]
            : (data ? [data.type] : undefined)),
        vehicleType: editableVehicleType !== (data?.vehicleType || '') ? (editableVehicleType || null) : undefined,
        plate: editablePlate !== (data?.plate || '') ? editablePlate : undefined,
      }
      const ok = await Promise.resolve(onSkip?.(payload))
      // Chỉ cập nhật cục bộ khi thao tác thành công
      if (ok === true) {
        setFinalStatus('Đã bỏ qua')
        toast.success('Đã bỏ qua vi phạm')
      }
    } finally {
      setActing(null)
    }
  }

  return (
    <Modal open={open} onCancel={onClose} width={900} footer={null} title="Chi tiết vi phạm">
      {open && data && (
        <div className="viol-modal">
          <div className="viol-header">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', justifyContent: 'space-between' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                  {violationLabels.length
                    ? violationLabels.map((label) => (
                      <Tag key={label} color={violationTypeToTagColor(label)}>{label}</Tag>
                    ))
                    : <Tag color={violationTypeToTagColor(data.type)}>{data.type}</Tag>}
                </div>
                {cameraLabel && <Text strong>{cameraLabel}</Text>}
                <Text type="secondary">
                  {cameraLabel ? '• ' : ''}
                  {data.location || '—'}
                </Text>
                {data.vehicleType && <Tag>{data.vehicleType}</Tag>}
                <Tag color={STATUS_TAG_COLOR[status as ViolationStatus]}>{status === 'Mới' ? 'Chờ duyệt' : status}</Tag>
              </div>
              <div>
                <Space wrap>
                  {vote && <Tag color={needsReview ? 'orange' : 'blue'}>
                    OCR · {vote.count}/{vote.samples} {needsReview ? '· Cần kiểm tra' : 'lần đọc trùng'}
                  </Tag>}
                  <Button size="small" onClick={playClip}>Xem video{clipSeconds ? ' · '+clipSeconds.toFixed(1)+' s' : ''}</Button>
                </Space>
              </div>
            </div>
          </div>

          <Row gutter={16}>
            <Col xs={24} md={13}>
              {imagesError && <Alert type="error" message="Không tải được ảnh minh chứng. Hãy đóng và mở lại hồ sơ." />}
              <Spin spinning={imagesLoading} tip="Đang tải ảnh minh chứng…">
              {/* Ảnh toàn cảnh mặc định, không cần Segmented */}
              <div className="img-tile zoomable" style={{ height: 280 }} onDoubleClick={() => openPreview(images?.overview)}>
                {isPlaceholder(images?.overview) ? (
                  <div className="img-blank" />
                ) : (
                  <img src={images?.overview} alt="overview" style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 12 }} />
                )}
              </div>

              {/* 2 ảnh nhỏ bên dưới */}
              <Row gutter={12} style={{ marginTop: 12 }}>
                <Col span={12}>
                  <div className="img-tile zoomable" style={{ height: 120 }} onDoubleClick={() => openPreview(images?.vehicle)}>
                    {isPlaceholder(images?.vehicle) ? (
                      <div className="img-blank" />
                    ) : (
                      <img src={images?.vehicle} alt="vehicle" style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 12 }} />
                    )}
                  </div>
                  <div className="section-title">Ảnh phương tiện</div>
                </Col>
                <Col span={12}>
                  <div className="img-tile zoomable" style={{ height: 120 }} onDoubleClick={() => openPreview(images?.plate)}>
                    {isPlaceholder(images?.plate) ? (
                      <div className="img-blank" />
                    ) : (
                      <img src={images?.plate} alt="plate" style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 12 }} />
                    )}
                  </div>
                  <div className="section-title">Ảnh biển số</div>
                </Col>
              </Row>
              </Spin>
            </Col>

            <Col xs={24} md={11}>
              {/* Thông tin được nhóm thành các card đẹp hơn */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                {/* Card thông tin chính */}
                <div className="info-card">
                  <div className="info-card-title">Thông tin vi phạm</div>
                  <div className="info-row">
                    <span className="info-label">Loại vi phạm</span>
                    {isPending && !readOnly ? (
                      <Select
                        mode="multiple"
                        value={editableTypes}
                        onChange={(values: ViolationType[]) => setEditableTypes(values.slice(-1))}
                        style={{ minWidth: 220, marginLeft: 'auto' }}
                        size="small"
                        tagRender={({ label }) => (
                          <Tag style={{ margin: 0 }} color={violationTypeToTagColor(String(label))}>
                            {label}
                          </Tag>
                        )}
                      >
                        <Option value="Vượt đèn đỏ">Vượt đèn đỏ</Option>
                        <Option value="Phát hiện">Phát hiện</Option>
                        <Option value="Lùi/ngược chiều">Lùi/ngược chiều</Option>
                        <Option value="Không đội mũ">Không đội mũ</Option>
                        <Option value="Quá tốc độ">Quá tốc độ</Option>
                      </Select>
                    ) : (
                      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginLeft: 'auto' }}>
                        {(violationLabels.length ? violationLabels : [data.type]).map((label) => (
                          <Tag key={label} color={violationTypeToTagColor(label)}>{label}</Tag>
                        ))}
                      </div>
                    )}
                  </div>
                  <div className="info-row">
                    <span className="info-label">Phương tiện</span>
                    {isPending && !readOnly ? (
                      <Select
                        value={editableVehicleType}
                        onChange={setEditableVehicleType}
                        style={{ width: 150, marginLeft: 'auto' }}
                        size="small"
                        allowClear
                      >
                        <Option value="car">Car</Option>
                        <Option value="motorcycle">Motorcycle</Option>
                        <Option value="bus">Bus</Option>
                        <Option value="truck">Truck</Option>
                      </Select>
                    ) : (
                      <span className="info-value">{data.vehicleType ?? '—'}</span>
                    )}
                  </div>
                  <div className="info-row">
                    <span className="info-label">Biển số</span>
                    {isPending && !readOnly ? (
                      <Input
                        value={editablePlate}
                        onChange={(e) => setEditablePlate(e.target.value)}
                        style={{ width: 150, marginLeft: 'auto' }}
                        size="small"
                        placeholder="Nhập biển số"
                      />
                    ) : (
                      <span className="info-value">{data.plate ?? '—'}</span>
                    )}
                  </div>
                  <div className="info-row">
                    <span className="info-label">Tốc độ</span>
                    <span className="info-value">{typeof data.speed === 'number' ? `${data.speed.toFixed(1)} km/h` : '—'}</span>
                  </div>
                  {data.trackId && (
                    <div className="info-row">
                      <span className="info-label">Track ID</span>
                      <span className="info-value" style={{ fontFamily: 'monospace' }}>{data.trackId}</span>
                    </div>
                  )}
                </div>

                {/* Card thông tin hệ thống */}
                <div className="info-card">
                  <div className="info-card-title">Thông tin hệ thống</div>
                  <div className="info-row">
                    <span className="info-label">Thời gian</span>
                    <span className="info-value">{new Date(data.time).toLocaleString('vi-VN')}</span>
                  </div>
                  <div className="info-row">
                    <span className="info-label">Camera</span>
                    <span className="info-value">{data.cameraName}</span>
                  </div>
                  <div className="info-row">
                    <span className="info-label">Vị trí địa điểm</span>
                    <span className="info-value">{data.location || '—'}</span>
                  </div>
                  <div className="info-row">
                    <span className="info-label">Trạng thái</span>
                    <Tag color={STATUS_TAG_COLOR[status as ViolationStatus]} style={{ marginLeft: 'auto' }}>
                      {status === 'Mới' ? 'Chờ duyệt' : status}
                    </Tag>
                  </div>
                </div>
              </div>
            </Col>
          </Row>

          {/* 2 nút hành động ở giữa modal */}
          {!readOnly && (
            <div style={{ marginTop: 20, display: 'flex', gap: 16, justifyContent: 'center' }}>
              <Button onClick={handleConfirm} type="primary" size="large" style={{ minWidth: 140 }} disabled={!isPending || editableTypes.includes('Phát hiện') || acting === 'confirm'} loading={acting === 'confirm'}>
                Xác nhận
              </Button>
              <Button onClick={handleSkip} danger size="large" style={{ minWidth: 140 }} disabled={!isPending || acting === 'skip'} loading={acting === 'skip'}>
                Bỏ qua
              </Button>
            </div>
          )}

          {/* Preview toàn màn hình hơn, hỗ trợ double click để đóng */}
          <Modal
            open={previewOpen}
            onCancel={() => setPreviewOpen(false)}
            footer={null}
            width="auto"
            centered
            className="preview-modal"
            styles={{
              body: { padding: 0, background: 'transparent' },
              content: { padding: 0, background: 'transparent', border: 'none' }
            }}
          >
            {previewSrc ? (
              <img
                className={previewSrc === images?.overview ? "preview-img-overview" : "preview-img"}
                src={previewSrc}
                alt="preview"
                onDoubleClick={() => setPreviewOpen(false)}
              />
            ) : (
              <div className="preview-blank" onDoubleClick={() => setPreviewOpen(false)} />
            )}
          </Modal>
          {videoOpen && videoUrl && (
            <Modal open={videoOpen} onCancel={() => setVideoOpen(false)} footer={null} width={900} title="Video minh chứng">
              <video src={videoUrl} controls autoPlay muted playsInline onError={()=>toast.error("Không thể phát clip minh chứng")} style={{ width: '100%', borderRadius: 8 }} />
            </Modal>
          )}
        </div>
      )}
    </Modal>
  )
}

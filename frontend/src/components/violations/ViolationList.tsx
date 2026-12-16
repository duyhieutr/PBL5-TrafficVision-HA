import { Card, List, Tag, Typography } from 'antd'
import { useEffect, useState } from 'react'
import type { Violation } from '../../store/useStore'
import { isPlaceholder } from '../../utils/media'
import { STATUS_TAG_COLOR, getViolationTypes, violationTypeToTagColor } from '../../constants/violations'

const { Text } = Typography

export default function ViolationList({ items, onClick, height }: { items: Violation[]; onClick: (v: Violation) => void; height?: number | string }) {
  const [page, setPage] = useState(1)
  const pageSize = 10
  const lastPage = Math.max(1, Math.ceil(items.length / pageSize))
  const currentPage = Math.min(page, lastPage)
  useEffect(() => { setPage((value) => Math.min(value, lastPage)) }, [lastPage])
  return (
    <Card className="right-sticky" style={height ? { height } : undefined} bodyStyle={{ height: '100%', padding: 8 }}>
      <div className="scroll-body" style={{ height: '100%', overflow: 'auto' }}>
        <List
          rowKey="id"
          dataSource={items}
          pagination={{ current: currentPage, pageSize, onChange: setPage, size: 'small',
            showSizeChanger: false, showQuickJumper: true, showTotal: (total) => `${total} hồ sơ` }}
          renderItem={(v) => {
            const types = getViolationTypes(v)
            const thumbSrc = isPlaceholder(v.images?.overview) ? undefined : v.images.overview
            const hasImg = Boolean(thumbSrc)
            const rawCameraName = (v.cameraName || '').trim()
            const normalizedCamera = rawCameraName.toLowerCase()
            const tagMatchesCamera = rawCameraName
              ? types.some((label) => label.toLowerCase() === normalizedCamera)
              : false
            const cameraLabel = tagMatchesCamera
              ? (v.cameraId ? `Camera ${v.cameraId}` : '')
              : (rawCameraName || (v.cameraId ? `Camera ${v.cameraId}` : ''))
            return (
              <div key={v.id} onClick={() => onClick(v)} className="vl-item-new" style={{ cursor: 'pointer' }}>
                {/* Thumbnail nhỏ gọn hơn */}
                <div className={`vl-thumb-new ${hasImg ? 'has-img' : ''}`}>
                  {thumbSrc && <img src={thumbSrc} alt="Ảnh vi phạm" loading="lazy" decoding="async"
                    style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 6 }} />}
                </div>

                {/* Nội dung chính - compact layout */}
                <div className="vl-main">
                  <div className="vl-header">
                    <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                      {types.length ? (
                        types.map((label) => (
                          <Tag key={label} color={violationTypeToTagColor(label)}>{label}</Tag>
                        ))
                      ) : (
                        <Tag color={violationTypeToTagColor(v.type)}>{v.type}</Tag>
                      )}
                    </div>
                    {cameraLabel && (
                      <Text strong style={{ fontSize: 13 }}>{cameraLabel}</Text>
                    )}
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {cameraLabel ? '• ' : ''}
                      {v.location || '—'}
                    </Text>
                  </div>

                  <div className="vl-details">
                    <div className="vl-time">{new Date(v.time).toLocaleString('vi-VN', {
                      hour: '2-digit',
                      minute: '2-digit',
                      day: '2-digit',
                      month: '2-digit'
                    })}</div>
                    <div className="vl-plate">{v.plate ?? 'Chưa nhận diện'}</div>
                    {v.vehicleType && <div className="vl-vehicle">{v.vehicleType}</div>}
                    {typeof v.speed === 'number' && <div className="vl-speed">{v.speed.toFixed(1)} km/h</div>}
                  </div>
                </div>

                {/* Status ở góc phải */}
                <div className="vl-status-new">
                  <Tag color={STATUS_TAG_COLOR[v.status]}>
                    {v.status === 'Mới' ? 'Chờ duyệt' : v.status}
                  </Tag>
                </div>
              </div>
            )
          }}
        />
      </div>
    </Card>
  )
}

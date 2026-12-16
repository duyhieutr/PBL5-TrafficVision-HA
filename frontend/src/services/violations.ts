import type { Violation, ViolationType } from '../store/useStore'
import { apiClient } from './api-client'
import { config } from '../config'

export interface ViolationAPIResponse {
  total: number
  limit: number
  offset: number
  data: Array<{
    id: string
    timestamp: string
    camera_id: string
    camera_name?: string
    location?: string
    vehicle_type: string
    license_plate?: string
    track_id?: string  // Track ID string (format: 5 ký tự alphanumeric + hhmmss)
    speed?: number  // Tốc độ tính bằng km/h
    bbox: number[]
    clip_seconds?: number
    ocr_samples?: number
    ocr_votes?: number
    confidence: number
    violation_tags: string[]  // Chỉ dùng violation_tags
    violation_history?: Array<{
      type?: string
      timestamp?: string
      speed?: number
    }>
    status: string
    images?: {
      full_frame: string
      vehicle_crop?: string
      plate_crop?: string
    }
  }>
}

export const violationCodes: Record<ViolationType, string> = {
  'Vượt đèn đỏ': 'red_light',
  'Không đội mũ': 'no_helmet',
  'Lùi/ngược chiều': 'wrong_way',
  'Phát hiện': 'passage',
  'Quá tốc độ': 'speed_violation',
}

const labelsByCode = new Map(
  (Object.keys(violationCodes) as ViolationType[]).map(label => [violationCodes[label], label]),
)

// Máy dự phòng có thể còn trả mục qua vạch của bản cũ. Chỉ đếm hồ sơ có lỗi cụ thể.
export function toViolationRows(records: ViolationAPIResponse['data']): Violation[] {
  return records.flatMap<Violation>(v => {
    const tags = Array.isArray(v.violation_tags) ? v.violation_tags : []
    const types = [...new Set(tags.map(tag => labelsByCode.get(tag))
      .filter((label): label is ViolationType => label !== undefined))]
    if (!types.length) return []
    const violationHistory = Array.isArray(v.violation_history)
      ? v.violation_history.flatMap(entry => {
          const type = entry?.type && labelsByCode.get(entry.type)
          return type ? [{ type, timestamp: entry.timestamp, speed: entry.speed }] : []
        })
      : undefined
    return [{
      id: v.id,
      time: v.timestamp,
      cameraId: v.camera_id,
      cameraName: v.camera_name || `Camera ${v.camera_id}`,
      location: v.location || 'Không rõ',
      vehicleType: v.vehicle_type,
      plate: v.license_plate || '',
      confidence: v.confidence,
      trackId: v.track_id,
      speed: v.speed,
      type: types[0],
      types,
      status: v.status === 'detected' ? 'Mới' : (v.status === 'confirmed' ? 'Đã xác nhận' : 'Đã bỏ qua'),
      images: { overview: getViolationThumbnailUrl(v.id), vehicle: '', plate: '' },
      violationHistory,
    }]
  })
}

export async function getViolations(params?: {
  camera_id?: string
  vehicle_type?: string
  status?: string
  limit?: number
  offset?: number
}): Promise<ViolationAPIResponse> {
  const query = new URLSearchParams()
  query.set('include_images', 'false')
  if (params?.camera_id) query.append('camera_id', params.camera_id)
  if (params?.vehicle_type) query.append('vehicle_type', params.vehicle_type)
  if (params?.status) query.append('status', params.status)
  if (params?.limit) query.append('limit', params.limit.toString())
  if (params?.offset) query.append('offset', params.offset.toString())

  const response = await apiClient.get<ViolationAPIResponse>(`/v1/violations?${query.toString()}`)
  return response
}

// Đọc đủ các trang metadata, không giữ hàng trăm ảnh gốc trong bộ nhớ.
export async function getAllViolations(params?: { status?: string; camera_id?: string }) {
  const records = new Map<string, ViolationAPIResponse['data'][number]>()
  const pageSize = 500
  let offset = 0
  while (true) {
    const page = await getViolations({ ...params, limit: pageSize, offset })
    for (const record of page.data) records.set(record.id, record)
    offset += page.data.length
    if (page.data.length < pageSize || offset >= page.total) break
  }
  return Array.from(records.values())
}

export function clipUrl(id: string) {
  return `${config.apiBase}/v1/violations/${encodeURIComponent(id)}/clip`
}

export function getViolationThumbnailUrl(id: string) {
  return `${config.apiBase}/v1/violations/${encodeURIComponent(id)}/thumbnail`
}

export async function getViolationDetail(id: string, signal?: AbortSignal) {
  const result = await apiClient.get<{ violation: ViolationAPIResponse['data'][number] }>(
    `/v1/violations/${encodeURIComponent(id)}`, { signal },
  )
  return result.violation
}

export async function updateViolation(trackId: string, updateData: {
  violation_tags?: string[]  // Chỉ dùng violation_tags
  vehicle_type?: string
  license_plate?: string
}) {
  const response = await apiClient.put(`/v1/violations/${trackId}`, updateData)
  return response
}

export async function confirmViolation(trackId: string, updateData?: {
  violation_tags?: string[]  // Chỉ dùng violation_tags
  vehicle_type?: string
  license_plate?: string
}) {
  // Nếu có updateData, update trước khi confirm
  if (updateData) {
    await updateViolation(trackId, updateData)
  }
  // Update status thành confirmed
  // Backend sẽ tự động gửi Discord notification
  await apiClient.put(`/v1/violations/${trackId}`, { status: 'confirmed' })
}

export async function skipViolation(trackId: string) {
  // Update status thành skipped
  await apiClient.put(`/v1/violations/${trackId}`, { status: 'skipped' })
}

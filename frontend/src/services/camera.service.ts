/**
 * Camera Service - API for camera management
 */

import { apiClient } from './api-client'
import { config } from '../config'
import type { Camera, CameraRegion, VehicleDensity } from '../types/api'

/**
 * Lấy stream URL cho camera
 */
export type PreviewView = 'grid' | 'focus'

export function getStreamUrl(rtsp: string, streamId?: string, view?: PreviewView, cameraId?: string): string {
  const metricsQuery = streamId ? `&stream_id=${encodeURIComponent(streamId)}` : ''
  const camera = cameraId ? '&camera=' + encodeURIComponent(cameraId) : ''
  const preview = view ? `&view=${view}` : ''
  return `${config.apiBase}/v1/stream?src=${encodeURIComponent(rtsp)}${metricsQuery}${preview}${camera}`
}

export async function setStreamView(streamId: string, view: PreviewView, revision: number, signal: AbortSignal) {
  const params = new URLSearchParams({ stream_id: streamId, view, revision: String(revision) })
  const response = await fetch(`${config.apiBase}/v1/stream/view?${params}`, { method: 'PUT', signal })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
}

export type StreamMetricsState = 'idle' | 'starting' | 'streaming' | 'reconnecting'
  | 'stalled' | 'ended' | 'stopped' | 'error'

export interface StreamMetrics {
  stream_id: string
  state: StreamMetricsState
  fps: number | null
  processing_ms: number | null
  bitrate_mbps: number | null
  width: number | null
  height: number | null
  sahi_state?: 'off' | 'on' | 'error'
  sahi_tiles?: number
  sahi_passes?: number
  frames: number
  last_frame_age_ms: number | null
}

export async function getStreamMetrics(streamId: string, signal: AbortSignal): Promise<StreamMetrics> {
  const response = await fetch(
    `${config.apiBase}/v1/stream/metrics?stream_id=${encodeURIComponent(streamId)}`,
    { signal, cache: 'no-store', headers: { Accept: 'application/json' } },
  )
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json()
}

/**
 * Lấy danh sách tất cả cameras
 */
export async function listCameras(): Promise<Camera[]> {
  return apiClient.get<Camera[]>('/v1/cameras')
}

/**
 * Lấy chi tiết một camera theo ID
 */
export async function getCamera(id: string): Promise<Camera> {
  return apiClient.get<Camera>(`/v1/cameras/${encodeURIComponent(id)}`)
}

/**
 * Tạo hoặc cập nhật camera
 */
export async function upsertCamera(camera: Camera): Promise<void> {
  await apiClient.post('/v1/cameras', camera)
}

/**
 * Cập nhật ROI/stopline cho camera
 */
export async function updateCameraRegions(
  id: string,
  regions: CameraRegion
): Promise<void> {
  await apiClient.put(`/v1/cameras/${encodeURIComponent(id)}/regions`, regions)
}

/**
 * Xóa camera theo ID
 */
export async function deleteCamera(id: string): Promise<void> {
  try {
    await apiClient.delete(`/v1/cameras/${encodeURIComponent(id)}`)
  } catch (error: any) {
    // 404 = already deleted, treat as success
    if (error.status !== 404) throw error
  }
}

/**
 * Lấy mật độ phương tiện cho stream
 */
export async function getCameraDensity(rtsp: string): Promise<VehicleDensity> {
  return apiClient.get<VehicleDensity>(
    `/v1/stream/density?src=${encodeURIComponent(rtsp)}`
  )
}

/**
 * Cập nhật detection rules cho camera
 */
export async function updateCameraDetectionRules(
  id: string,
  rules: {
    speedLimit?: number
    minConfidence?: number
    enableRedLightCheck?: boolean
    enableHelmetCheck?: boolean
    enableSpeedCheck?: boolean
  }
): Promise<void> {
  await apiClient.put(`/v1/cameras/${encodeURIComponent(id)}/detection-rules`, rules)
}

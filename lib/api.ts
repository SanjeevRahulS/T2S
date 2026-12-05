/**
 * Client for the Transform2Shape FastAPI backend.
 *
 * Contract (mounted at both `/` and `/api` on the FastAPI backend):
 *   GET  /health          -> { status: "ok", version?: string, provider?: string, model?: string }
 *   POST /generate        -> multipart/form-data with field "image" -> { id, job_id, status }
 *   GET  /status/{id}     -> { id, status: "pending" | "processing" | "done" | "failed", error?, glb_url?, stl_url? }
 *   GET  /model/{id}      -> binary GLB
 *   GET  /model/{id}/stl  -> binary STL (converted by backend via trimesh)
 */

function normalizeBaseUrl(raw?: string | null): string {
  return (raw ?? '').trim().replace(/\/+$/, '')
}

// Default to same-origin `/api` in the browser so Vercel Services rewrites
// (`/api/(.*)` -> `backend`) and the Next.js `/api/[...path]` proxy (`BACKEND_URL`)
// work automatically without CORS or hardcoded localhost ports.
export const API_BASE_URL = normalizeBaseUrl(process.env.NEXT_PUBLIC_API_BASE_URL) || '/api'

export function getApiBaseUrl(): string {
  if (typeof window === 'undefined') {
    const internalUrl = normalizeBaseUrl(process.env.BACKEND_URL)
    if (internalUrl) return internalUrl
    const externalUrl = normalizeBaseUrl(process.env.NEXT_PUBLIC_API_BASE_URL)
    return externalUrl || 'http://127.0.0.1:8000'
  }
  return API_BASE_URL
}

// Kept only for the static marketing hero preview on `/`, never used in the Studio generation flow.
export const PLACEHOLDER_MODEL_URL = '/models/placeholder.glb'

export const ACCEPTED_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/jpg'] as const
export const ACCEPTED_IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg'] as const
export const MAX_IMAGE_BYTES = 10 * 1024 * 1024

export type JobStatus = 'pending' | 'processing' | 'done' | 'failed'

export interface GenerateResponse {
  id: string
  job_id: string
  status: JobStatus
}

export interface GenerationStatus {
  id: string
  status: JobStatus
  error?: string | null
  provider?: string | null
  created_at?: string | null
  completed_at?: string | null
  glb_url?: string | null
  stl_url?: string | null
}

export interface HealthResponse {
  status: string
  version?: string
  provider?: string
  model?: string
}

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function readApiErrorDetail(response: Response): Promise<string> {
  let detail = response.statusText
  try {
    const body = await response.json()
    const raw = body?.detail ?? body?.error ?? body
    detail = typeof raw === 'string' ? raw : JSON.stringify(raw)
  } catch {
    // Non-JSON error body; keep the status text.
  }
  return detail || `Request failed with status ${response.status}`
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const base = getApiBaseUrl()
  let response: Response
  try {
    response = await fetch(`${base}${path}`, init)
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(`Could not reach the backend at ${base}.`, 0)
  }

  if (!response.ok) {
    const detail = await readApiErrorDetail(response)
    throw new ApiError(detail, response.status)
  }

  return response.json() as Promise<T>
}

export function getHealth() {
  return request<HealthResponse>('/health', { cache: 'no-store' })
}

export function createGenerationJob(image: File, signal?: AbortSignal) {
  const form = new FormData()
  form.append('image', image)
  return request<GenerateResponse>('/generate', { method: 'POST', body: form, signal })
}

export function getJobStatus(jobId: string) {
  return request<GenerationStatus>(`/status/${encodeURIComponent(jobId)}`, { cache: 'no-store' })
}

export function getModelGlbUrl(jobId: string) {
  return `${getApiBaseUrl()}/model/${encodeURIComponent(jobId)}`
}

export function getModelStlUrl(jobId: string) {
  return `${getApiBaseUrl()}/model/${encodeURIComponent(jobId)}/stl`
}

export function resolveModelUrl(modelUrl: string) {
  if (/^https?:\/\//i.test(modelUrl)) return modelUrl
  const base = getApiBaseUrl()
  const path = modelUrl.startsWith('/') ? modelUrl : `/${modelUrl}`
  if (!base) return path
  if (path === base || path.startsWith(`${base}/`)) {
    return path
  }
  return `${base}${path}`
}

export type DocumentInfo = { id: string; name: string; file_type: string; size: number; created_at: string }
const base = import.meta.env.VITE_API_URL || 'http://localhost:8000'

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try { response = await fetch(`${base}${path}`, options) }
  catch { throw new Error('Cannot reach the backend. Check that FastAPI is running.') }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(body.detail || `Request failed (${response.status})`)
  }
  return response.json()
}

export const api = {
  list: () => request<DocumentInfo[]>('/documents'),
  upload: (file: File) => { const form = new FormData(); form.append('file', file); return request<DocumentInfo>('/documents/upload', { method: 'POST', body: form }) },
  delete: (id: string) => request<{ deleted: boolean }>(`/documents/${id}`, { method: 'DELETE' }),
  summarize: (id: string) => request<{ text: string }>(`/documents/${id}/summarize`, { method: 'POST' }),
  chat: (document_id: string, question: string) => request<{ text: string }>('/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ document_id, question }) }),
}

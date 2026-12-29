import type { Citation, Conversation, Document, Message, Page, Preview } from '../types'

const base = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

async function response(path: string, options: RequestInit = {}): Promise<Response> {
  let result: Response
  try { result = await fetch(`${base}${path}`, options) }
  catch { throw new Error('Cannot reach the backend. Check that the API is running.') }
  if (!result.ok) {
    const detail = await result.json().catch(() => null) as { detail?: string }|null
    throw new Error(detail?.detail || `Request failed (${result.status})`)
  }
  return result
}
async function json<T>(path: string, options?: RequestInit): Promise<T> { return (await response(path, options)).json() as Promise<T> }
function body(data: unknown): RequestInit { return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) } }

export const api = {
  documents: (offset = 0) => json<Page<Document>>(`/api/v1/documents?limit=100&offset=${offset}`),
  upload: (file: File) => { const form = new FormData(); form.append('file', file); return json<Document>('/api/v1/documents/upload', { method: 'POST', body: form }) },
  deleteDocument: (id: string) => response(`/api/v1/documents/${id}`, { method: 'DELETE' }),
  clearAll: () => json<{ deleted_count: number; failed_ids: string[] }>('/api/v1/documents', { method: 'DELETE' }),
  reprocess: (id: string) => json<Document>(`/api/v1/documents/${id}/reprocess`, { method: 'POST' }),
  preview: (id: string, offset = 0) => json<Preview>(`/api/v1/documents/${id}/preview?offset=${offset}`),
  original: (id: string) => response(`/api/v1/documents/${id}/download?inline=true`).then(r => r.blob()),
  download: async (id: string, filename: string) => { const blob = await (await response(`/api/v1/documents/${id}/download`)).blob(); const url = URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = filename; link.click(); setTimeout(() => URL.revokeObjectURL(url), 60000) },
  createConversation: (document_ids: string[]) => json<Conversation>('/api/v1/conversations', body({ document_ids })),
  messages: (id: string, offset = 0) => json<Page<Message>>(`/api/v1/conversations/${id}/messages?limit=100&offset=${offset}`),
  deleteConversation: (id: string) => response(`/api/v1/conversations/${id}`, { method: 'DELETE' }),
  regenerate: (conversation_id: string, user_message_id: string, document_ids: string[]) => json<{ message: Message }>('/api/v1/chat/regenerate', body({ conversation_id, user_message_id, document_ids })),
  stream: (conversation_id: string, question: string, document_ids: string[], client_request_id: string, signal: AbortSignal) => response('/api/v1/chat/stream', { ...body({ conversation_id, question, document_ids, client_request_id }), signal }),
}

export type StreamEvent = { event: 'status'|'token'|'citations'|'done'|'error'; data: { message?: Message|string; text?: string; items?: Citation[] } }
export async function* readEvents(stream: ReadableStream<Uint8Array>): AsyncGenerator<StreamEvent> {
  const reader = stream.getReader(); const decoder = new TextDecoder(); let buffer = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const frames = buffer.split('\n\n'); buffer = frames.pop() || ''
      for (const frame of frames) {
        const event = frame.match(/^event: (.+)$/m)?.[1] as StreamEvent['event']|undefined
        const data = frame.match(/^data: (.+)$/m)?.[1]
        if (event && data) yield { event, data: JSON.parse(data) as StreamEvent['data'] }
      }
    }
  } finally { reader.releaseLock() }
}

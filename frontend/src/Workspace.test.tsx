import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'
import { api, readEvents } from './services/api'
import { Markdown } from './components/Markdown'
import type { Document } from './types'

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear() })
const doc: Document = { id: '11111111-1111-1111-1111-111111111111', original_filename: 'report.pdf', file_type: 'pdf', mime_type: 'application/pdf', file_size: 1200, status: 'completed', processing_stage: null, error_message: null, chunk_count: 3, page_count: 2, created_at: '2026-01-01T00:00:00Z' }

describe('shared workspace', () => {
  it('shows the recorded reason for a failed document', async () => {
    vi.spyOn(api, 'documents').mockResolvedValue({ items: [{ ...doc, status: 'failed', error_message: 'No extractable text; scanned documents require OCR' }], limit: 100, offset: 0 })
    render(<App/>)
    await waitFor(() => expect(screen.getByText('No extractable text; scanned documents require OCR')).toBeTruthy())
    expect(screen.getByText('Retry processing')).toBeTruthy()
  })
  it('opens directly and lists documents from the API', async () => {
    vi.spyOn(api, 'documents').mockResolvedValue({ items: [doc], limit: 100, offset: 0 })
    render(<App/>)
    await waitFor(() => expect(screen.getByText('report.pdf')).toBeTruthy())
    expect(screen.getByLabelText('Select report.pdf')).toBeTruthy()
    expect(screen.getByText(/Active sources: report.pdf/)).toBeTruthy()
  })
  it('deselects all without falling back to all documents', async () => {
    vi.spyOn(api, 'documents').mockResolvedValue({ items: [doc], limit: 100, offset: 0 })
    render(<App/>)
    await waitFor(() => expect(screen.getByText('report.pdf')).toBeTruthy())
    fireEvent.click(screen.getByText('Deselect all'))
    expect(screen.getByText('Upload or select a document to start asking questions.')).toBeTruthy()
    expect((screen.getByLabelText('Ask your documents') as HTMLTextAreaElement).disabled).toBe(true)
  })
  it('parses SSE and renders safe citation buttons', async () => {
    let citation = ''
    render(<Markdown text={'Evidence [S1]\n\n<script>alert(1)</script>'} onCitation={id => citation = id}/>)
    expect(document.querySelector('script')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '[S1]' }))
    expect(citation).toBe('S1')
    const encoder = new TextEncoder(); const stream = new ReadableStream<Uint8Array>({ start(c) { c.enqueue(encoder.encode('event: token\ndata: {"text":"A"}\n\n')); c.close() } })
    const events = []; for await (const item of readEvents(stream)) events.push(item.event)
    expect(events).toEqual(['token'])
  })
  it('confirms bulk deletion and calls the backend', async () => {
    vi.spyOn(api, 'documents').mockResolvedValue({ items: [doc], limit: 100, offset: 0 })
    const clear = vi.spyOn(api, 'clearAll').mockResolvedValue({ deleted_count: 1, failed_ids: [] })
    render(<App/>)
    await waitFor(() => expect(screen.getByText('report.pdf')).toBeTruthy())
    fireEvent.click(screen.getByText('Clear All Files'))
    expect(screen.getByText(/permanently delete all 1 uploaded documents/)).toBeTruthy()
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Clear All Files' }))
    await waitFor(() => expect(clear).toHaveBeenCalledOnce())
  })
})

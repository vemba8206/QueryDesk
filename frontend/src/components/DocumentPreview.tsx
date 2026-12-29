import { useEffect, useState } from 'react'
import { Download, X } from 'lucide-react'
import { api } from '../services/api'
import { Markdown } from './Markdown'
import type { Document, Preview } from '../types'

export function DocumentPreview({ document, page, onClose }: { document: Document; page?: number|null; onClose: () => void }) {
  const [url, setUrl] = useState('')
  const [preview, setPreview] = useState<Preview|null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    let active = true
    let objectUrl = ''
    if (document.file_type === 'pdf') {
      api.original(document.id).then(blob => {
        objectUrl = URL.createObjectURL(blob)
        if (active) setUrl(objectUrl)
      }).catch(e => active && setError(e.message))
    } else {
      api.preview(document.id).then(result => active && setPreview(result)).catch(e => active && setError(e.message))
    }
    return () => { active = false; if (objectUrl) URL.revokeObjectURL(objectUrl) }
  }, [document.id, document.file_type])

  async function loadMore() {
    if (!preview?.has_more || preview.next_offset === null || loading) return
    setLoading(true)
    try {
      const next = await api.preview(document.id, preview.next_offset)
      setPreview({ ...next, blocks: [...preview.blocks, ...next.blocks] })
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load more text')
    } finally { setLoading(false) }
  }

  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <section className="preview-dialog" role="dialog" aria-modal="true" aria-label={`Preview ${document.original_filename}`}>
      <header><div><span className="eyebrow">DOCUMENT PREVIEW</span><h2>{document.original_filename}</h2></div>
        <div className="header-actions"><button className="icon" title="Download" aria-label="Download document" onClick={() => api.download(document.id, document.original_filename).catch(e => setError(e.message))}><Download size={17}/></button><button className="icon" aria-label="Close preview" onClick={onClose}><X size={19}/></button></div>
      </header>
      {error && <p className="notice error">{error}</p>}
      {document.file_type === 'pdf'
        ? url ? <iframe title={document.original_filename} className="pdf-frame" src={`${url}#page=${page || 1}`}/> : <p className="muted dialog-status">Loading PDF…</p>
        : preview ? <div className="preview-blocks">
            {preview.blocks.map((block, index) => <article key={index}><div className="muted small">{block.slide_number ? `Slide ${block.slide_number}` : block.page_number ? `Page ${block.page_number}` : block.section_title || 'Document text'}</div>{document.file_type === 'md' ? <Markdown text={block.text}/> : <p>{block.text}</p>}</article>)}
            {preview.has_more && <button className="button" disabled={loading} onClick={() => void loadMore()}>{loading ? 'Loading…' : 'Load more text'}</button>}
          </div> : <p className="muted dialog-status">Loading preview…</p>}
    </section>
  </div>
}

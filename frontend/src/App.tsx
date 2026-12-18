import { useEffect, useRef, useState } from 'react'
import { FileText, Plus, Send, Trash2, Upload, Sparkles } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import { api, type DocumentInfo } from './api'

type Message = { role: 'user' | 'assistant'; text: string }

export default function App() {
  const [documents, setDocuments] = useState<DocumentInfo[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [chats, setChats] = useState<Record<string, Message[]>>({})
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => { api.list().then(setDocuments).catch(e => setError(e.message)) }, [])
  const active = documents.find(d => d.id === selected)
  const messages = selected ? chats[selected] || [] : []
  const append = (id: string, message: Message) => setChats(c => ({ ...c, [id]: [...(c[id] || []), message] }))
  async function upload(file?: File) {
    if (!file) return
    setBusy('Uploading document…'); setError('')
    try { const doc = await api.upload(file); setDocuments(d => [...d, doc]); setSelected(doc.id) }
    catch (e) { setError((e as Error).message) }
    finally { setBusy(''); if (input.current) input.current.value = '' }
  }
  async function remove(id: string) {
    setBusy('Deleting document…'); setError('')
    try { await api.delete(id); setDocuments(d => d.filter(x => x.id !== id)); if (selected === id) setSelected(null); setChats(c => { const next = { ...c }; delete next[id]; return next }) }
    catch (e) { setError((e as Error).message) }
    finally { setBusy('') }
  }
  async function summarize() {
    if (!selected) return
    const id = selected; setBusy('Generating summary…'); setError('')
    try { const result = await api.summarize(id); append(id, { role: 'assistant', text: result.text }) }
    catch (e) { setError((e as Error).message) }
    finally { setBusy('') }
  }
  async function send() {
    const text = question.trim(); if (!selected || !text || busy) return
    const id = selected; setQuestion(''); append(id, { role: 'user', text }); setBusy('Finding answer…'); setError('')
    try { const result = await api.chat(id, text); append(id, { role: 'assistant', text: result.text }) }
    catch (e) { setError((e as Error).message) }
    finally { setBusy('') }
  }
  return <div className="layout">
    <aside className="sidebar"><div className="brand"><span className="brand-icon"><FileText size={19}/></span>QueryDesk</div>
      <button className="side-action" onClick={() => { if (selected) setChats(c => ({ ...c, [selected]: [] })); setError('') }}><Plus size={17}/> New chat</button>
      <button className="side-action" onClick={() => input.current?.click()} disabled={!!busy}><Upload size={17}/> Upload document</button>
      <input ref={input} type="file" accept=".pdf,.docx,.pptx,.txt" hidden onChange={e => upload(e.target.files?.[0])}/>
      <div className="section-label">DOCUMENTS</div><div className="document-list">{documents.map(doc => <div key={doc.id} className={`document-row ${selected === doc.id ? 'active' : ''}`}><button className="document-select" onClick={() => { setSelected(doc.id); setError('') }}><FileText size={16}/><span title={doc.name}>{doc.name}</span></button><button className="delete" aria-label={`Delete ${doc.name}`} title="Delete document" onClick={() => remove(doc.id)} disabled={!!busy}><Trash2 size={15}/></button></div>)}</div>
      <div className="sidebar-foot">Local document workspace</div>
    </aside>
    <main className="main"><header className="topbar"><div>{active ? <><strong>{active.name}</strong><span className="file-type">{active.file_type}</span></> : <strong>Workspace</strong>}</div>{busy && <span className="loading" role="status">{busy}</span>}{active && <button className="summary-button" onClick={summarize} disabled={!!busy}><Sparkles size={16}/> Generate summary</button>}</header>
      {error && <div className="error" role="alert">{error}</div>}
      {!active ? <div className="empty"><div className="empty-icon"><FileText size={29}/></div><h1>Work with your documents</h1><p>Upload a PDF, Word document, presentation, or text file to get started.</p><button className="primary" onClick={() => input.current?.click()}><Upload size={17}/> Upload document</button></div> : <><div className="conversation">{messages.length === 0 && <div className="conversation-start"><h1>{active.name}</h1><p>Ask a question about this document or generate a summary.</p></div>}{messages.map((m, i) => <div key={i} className={`message ${m.role}`}><div className="message-label">{m.role === 'user' ? 'You' : 'QueryDesk'}</div><div className="markdown"><ReactMarkdown>{m.text}</ReactMarkdown></div></div>)}{busy && <div className="loading">{busy}</div>}</div><form className="composer" onSubmit={e => { e.preventDefault(); send() }}><input aria-label="Ask about this document" placeholder="Ask a question about this document…" value={question} onChange={e => setQuestion(e.target.value)} disabled={!!busy}/><button aria-label="Send question" disabled={!!busy || !question.trim()}><Send size={18}/></button></form></>}
    </main>
  </div>
}

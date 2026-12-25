import ReactMarkdown from 'react-markdown'
import rehypeSanitize from 'rehype-sanitize'
import type { Components } from 'react-markdown'

export function Markdown({ text, onCitation }: { text: string; onCitation?: (id: string) => void }) {
  const cite = (children: React.ReactNode) => (Array.isArray(children) ? children : [children]).map((part, index) => typeof part === 'string' ? part.split(/(\[S\d+\])/).map((piece, i) => /^\[S\d+\]$/.test(piece) && onCitation ? <button className="citation-inline" key={`${index}-${i}`} onClick={() => onCitation(piece.slice(1, -1))}>{piece}</button> : piece) : part)
  const components: Components = {
    a: ({ href, children }) => href?.startsWith('https://') ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
    p: ({ children }) => <p>{cite(children)}</p>,
    li: ({ children }) => <li>{cite(children)}</li>,
  }
  return <div className="markdown"><ReactMarkdown rehypePlugins={[rehypeSanitize]} components={components}>{text}</ReactMarkdown></div>
}

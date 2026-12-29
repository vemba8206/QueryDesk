export type Document = { id: string; original_filename: string; file_type: string; mime_type: string; file_size: number; status: 'pending'|'processing'|'completed'|'failed'|'deleting'; processing_stage: string|null; error_message: string|null; chunk_count: number; page_count: number|null; created_at: string }
export type Citation = { source_id: string; document_id: string; document_filename: string; chunk_id: string; page_number: number|null; slide_number: number|null; section_title: string|null; excerpt: string; rank_score: number }
export type Message = { id: string; role: 'user'|'assistant'; content: string; citations: Citation[]; created_at: string; parent_message_id?: string|null }
export type Conversation = { id: string; title: string; document_ids?: string[] }
export type Preview = { text: string; blocks: { text: string; page_number: number|null; slide_number: number|null; section_title: string|null }[]; has_more: boolean; next_offset: number|null }
export type Page<T> = { items: T[]; limit: number; offset: number }

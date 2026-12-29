"""Server-only access to the shared Supabase workspace."""
from functools import lru_cache
from fastapi import HTTPException
from supabase import Client, create_client
from config import settings

@lru_cache
def admin() -> Client:
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(503, 'Supabase server configuration is missing')
    return create_client(settings.supabase_url, settings.supabase_service_role_key)

def document(document_id: str) -> dict:
    rows = admin().table('documents').select('*').eq('id', document_id).limit(1).execute().data
    if not rows: raise HTTPException(404, 'Document not found')
    return rows[0]

def conversation(conversation_id: str) -> dict:
    rows = admin().table('conversations').select('*').eq('id', conversation_id).limit(1).execute().data
    if not rows: raise HTTPException(404, 'Conversation not found')
    return rows[0]

def selected_documents(conversation_id: str) -> list[str]:
    conversation(conversation_id)
    selected: list[str] = []
    while True:
        rows = admin().table('conversation_documents').select('document_id').eq('conversation_id', conversation_id).order('document_id').range(len(selected), len(selected) + 99).execute().data
        selected.extend(str(row['document_id']) for row in rows)
        if len(rows) < 100:
            return selected

def require_completed(document_ids: list[str]) -> None:
    for identifier in document_ids:
        row = document(identifier)
        if row['status'] != 'completed':
            raise HTTPException(409, 'Selected documents must be ready')
        if row.get('embedding_model') != settings.gemini_embedding_model:
            raise HTTPException(409, 'Document was indexed with a different embedding model; re-indexing is required')

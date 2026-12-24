"""Server-side Supabase access. User-facing queries also filter by owner."""
from functools import lru_cache
from fastapi import HTTPException
from supabase import Client, create_client
from config import settings

@lru_cache
def admin() -> Client:
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(503, "Supabase server configuration is missing")
    return create_client(settings.supabase_url, settings.supabase_service_role_key)

@lru_cache
def auth_client() -> Client:
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(503, "Supabase authentication configuration is missing")
    return create_client(settings.supabase_url, settings.supabase_anon_key)

def owned_document(document_id: str, user_id: str) -> dict:
    result = admin().table("documents").select("*").eq("id", document_id).eq("user_id", user_id).limit(1).execute()
    if not result.data:
        raise HTTPException(404, "Document not found")
    return result.data[0]

def owned_conversation(conversation_id: str, user_id: str) -> dict:
    result = admin().table('conversations').select('*').eq('id', conversation_id).eq('user_id', user_id).limit(1).execute()
    if not result.data:
        raise HTTPException(404, 'Conversation not found')
    return result.data[0]

def selected_documents(conversation_id: str, user_id: str) -> list[str]:
    owned_conversation(conversation_id, user_id)
    rows = admin().table('conversation_documents').select('document_id').eq('conversation_id', conversation_id).eq('user_id', user_id).execute().data
    return [str(row['document_id']) for row in rows]

def require_completed(document_ids: list[str], user_id: str) -> None:
    for identifier in document_ids:
        row = owned_document(identifier, user_id)
        if row['status'] != 'completed':
            raise HTTPException(409, 'Selected documents must be completed')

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

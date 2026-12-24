from uuid import UUID
import hashlib
from fastapi import APIRouter, Depends, HTTPException
from auth import current_user
from config import settings
from database import admin, owned_document
from schemas import SummaryRequest
from services.summarizer import generate_summary
from rate_limit import check_ai_quota

router = APIRouter(prefix='/documents', tags=['summaries'])

@router.get('/{document_id}/summaries')
def list_summaries(document_id: UUID, user_id: str = Depends(current_user)):
    owned_document(str(document_id), user_id)
    rows = admin().table('document_summaries').select('*').eq('document_id', str(document_id)).eq('user_id', user_id).order('created_at', desc=True).execute().data
    return {'items': rows}

@router.post('/{document_id}/summaries')
def create_summary(document_id: UUID, body: SummaryRequest, user_id: str = Depends(current_user)):
    document = owned_document(str(document_id), user_id)
    if document['status'] != 'completed': raise HTTPException(409, 'Document is not ready')
    db = admin()
    config_hash = hashlib.sha256(f'{settings.gemini_generation_model}:{settings.max_context_tokens}:{settings.max_answer_tokens}:{document["processed_at"]}'.encode()).hexdigest()
    filter_query = db.table('document_summaries').select('*').eq('document_id', str(document_id)).eq('user_id', user_id).eq('summary_type', body.summary_type).eq('generation_model', settings.gemini_generation_model).eq('configuration_hash', config_hash)
    cached = filter_query.limit(1).execute().data
    if cached: return {'summary': cached[0], 'cached': True}
    check_ai_quota(user_id)
    rows = []
    while True:
        batch = db.table('document_chunks').select('id,chunk_index,content,page_number,slide_number').eq('document_id', str(document_id)).eq('user_id', user_id).order('chunk_index').range(len(rows), len(rows)+499).execute().data
        rows.extend(batch)
        if len(batch) < 500: break
    try:
        content, references = generate_summary(rows, body.summary_type)
        saved = db.table('document_summaries').insert({'document_id': str(document_id), 'user_id': user_id, 'summary_type': body.summary_type,
            'summary_content': content, 'generation_model': settings.gemini_generation_model, 'configuration_hash': config_hash, 'source_references': references}).execute().data[0]
        return {'summary': saved, 'cached': False}
    except Exception as exc:
        raise HTTPException(502, 'Summary generation failed') from exc

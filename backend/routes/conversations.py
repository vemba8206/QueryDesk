from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Query
from fastapi.responses import Response
from database import admin, conversation, require_completed, selected_documents
from schemas import ConversationCreate, ConversationUpdate, DocumentSelection

router = APIRouter(prefix='/conversations', tags=['conversations'])

@router.post('', status_code=201)
def create(body: ConversationCreate):
    ids = list(dict.fromkeys(str(i) for i in body.document_ids))
    require_completed(ids)
    db = admin(); row = db.table('conversations').insert({'title': body.title}).execute().data[0]
    if ids: db.rpc('set_workspace_documents', {'p_conversation_id': row['id'], 'p_document_ids': ids}).execute()
    return {**row, 'document_ids': ids}

@router.get('')
def list_conversations(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    rows = admin().table('conversations').select('*').order('updated_at', desc=True).range(offset, offset+limit-1).execute().data
    return {'items': rows, 'limit': limit, 'offset': offset}

@router.get('/{conversation_id}')
def detail(conversation_id: UUID):
    identifier = str(conversation_id)
    return {**conversation(identifier), 'document_ids': selected_documents(identifier)}

@router.patch('/{conversation_id}')
def rename(conversation_id: UUID, body: ConversationUpdate):
    conversation(str(conversation_id))
    return admin().table('conversations').update({'title': body.title, 'updated_at': datetime.now(timezone.utc).isoformat()}).eq('id', str(conversation_id)).execute().data[0]

@router.delete('/{conversation_id}', status_code=204)
def delete(conversation_id: UUID):
    conversation(str(conversation_id))
    admin().table('conversations').delete().eq('id', str(conversation_id)).execute()
    return Response(status_code=204)

@router.get('/{conversation_id}/messages')
def messages(conversation_id: UUID, limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0)):
    conversation(str(conversation_id))
    rows = admin().table('messages').select('*').eq('conversation_id', str(conversation_id)).order('created_at').range(offset,offset+limit-1).execute().data
    return {'items': rows, 'limit': limit, 'offset': offset}

@router.put('/{conversation_id}/documents')
def set_documents(conversation_id: UUID, body: DocumentSelection):
    identifier = str(conversation_id)
    conversation(identifier)
    ids = list(dict.fromkeys(str(i) for i in body.document_ids))
    require_completed(ids)
    admin().rpc('set_workspace_documents', {'p_conversation_id': identifier, 'p_document_ids': ids}).execute()
    return {'document_ids': ids}

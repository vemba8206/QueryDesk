from uuid import UUID
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from auth import current_user
from database import admin, owned_conversation, require_completed, selected_documents
from schemas import ConversationCreate, ConversationUpdate, DocumentSelection

router = APIRouter(prefix='/conversations', tags=['conversations'])

@router.post('', status_code=201)
def create(body: ConversationCreate, user_id: str = Depends(current_user)):
    ids = list(dict.fromkeys(str(i) for i in body.document_ids))
    require_completed(ids, user_id)
    db = admin(); row = db.table('conversations').insert({'user_id': user_id, 'title': body.title}).execute().data[0]
    try:
        if ids: db.table('conversation_documents').insert([{'conversation_id': row['id'], 'document_id': i, 'user_id': user_id} for i in ids]).execute()
    except Exception:
        db.table('conversations').delete().eq('id', row['id']).eq('user_id', user_id).execute()
        raise
    return {**row, 'document_ids': ids}

@router.get('')
def list_conversations(user_id: str = Depends(current_user), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    rows = admin().table('conversations').select('*').eq('user_id', user_id).order('updated_at', desc=True).range(offset, offset+limit-1).execute().data
    return {'items': rows, 'limit': limit, 'offset': offset}

@router.get('/{conversation_id}')
def detail(conversation_id: UUID, user_id: str = Depends(current_user)):
    identifier = str(conversation_id)
    return {**owned_conversation(identifier, user_id), 'document_ids': selected_documents(identifier, user_id)}

@router.patch('/{conversation_id}')
def rename(conversation_id: UUID, body: ConversationUpdate, user_id: str = Depends(current_user)):
    owned_conversation(str(conversation_id), user_id)
    return admin().table('conversations').update({'title': body.title, 'updated_at': datetime.now(timezone.utc).isoformat()}).eq('id', str(conversation_id)).eq('user_id', user_id).execute().data[0]

@router.delete('/{conversation_id}', status_code=204)
def delete(conversation_id: UUID, user_id: str = Depends(current_user)):
    owned_conversation(str(conversation_id), user_id)
    admin().table('conversations').delete().eq('id', str(conversation_id)).eq('user_id', user_id).execute()
    return Response(status_code=204)

@router.get('/{conversation_id}/messages')
def messages(conversation_id: UUID, user_id: str = Depends(current_user), limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    owned_conversation(str(conversation_id), user_id)
    rows = admin().table('messages').select('*').eq('conversation_id', str(conversation_id)).eq('user_id', user_id).order('created_at').range(offset,offset+limit-1).execute().data
    return {'items': rows, 'limit': limit, 'offset': offset}

@router.put('/{conversation_id}/documents')
def set_documents(conversation_id: UUID, body: DocumentSelection, user_id: str = Depends(current_user)):
    identifier = str(conversation_id)
    owned_conversation(identifier, user_id)
    ids = list(dict.fromkeys(str(i) for i in body.document_ids))
    require_completed(ids, user_id)
    admin().rpc('set_conversation_documents', {'p_user_id': user_id, 'p_conversation_id': identifier, 'p_document_ids': ids}).execute()
    return {'document_ids': ids}

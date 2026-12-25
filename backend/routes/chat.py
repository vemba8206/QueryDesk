import json
from uuid import UUID
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from google.genai import types
from config import settings
from database import admin, conversation, require_completed
from schemas import ChatRequest, RegenerateRequest
from services.rag import SYSTEM, GenerationError, answer, build_prompt, client, rewrite_query, validate_citations
from services.retrieval import retrieve
from rate_limit import check_ai_quota

router = APIRouter(prefix='/chat', tags=['chat'])

def _history(conversation_id: str) -> list[dict]:
    rows = admin().table('messages').select('id,role,content,status').eq('conversation_id', conversation_id).eq('status','completed').order('created_at', desc=True).limit(settings.max_history_messages).execute().data
    return list(reversed(rows))

def _prepare(conversation_id: str, document_ids: list[UUID]):
    conversation(conversation_id)
    ids = list(dict.fromkeys(str(i) for i in document_ids))
    if not ids: raise HTTPException(422, 'Select at least one document')
    require_completed(ids)
    return ids, _history(conversation_id)

def _save_answer(conversation_id: str, text: str, citations: list[dict], parent_id: str):
    return admin().table('messages').insert({'conversation_id': conversation_id, 'role': 'assistant', 'content': text, 'citations': citations, 'status': 'completed', 'parent_message_id': parent_id}).execute().data[0]

def _save_question(conversation_id: str, question: str, request_id: UUID | None = None):
    try:
        row = admin().table('messages').insert({'conversation_id': conversation_id, 'role': 'user', 'content': question, 'status': 'completed', 'client_request_id': str(request_id) if request_id else None}).execute().data[0]
    except Exception as exc:
        if request_id: raise HTTPException(409, 'Request ID already used') from exc
        raise
    current = conversation(conversation_id)
    if current['title'] == 'New conversation':
        admin().table('conversations').update({'title': question[:100]}).eq('id', conversation_id).execute()
    return row

def _existing_request(request_id: UUID | None):
    if request_id is None: return None
    rows = admin().table('messages').select('*').eq('client_request_id', str(request_id)).limit(1).execute().data
    return rows[0] if rows else None

@router.post('')
def chat(body: ChatRequest):
    identifier = str(body.conversation_id)
    ids, history = _prepare(identifier, body.document_ids)
    check_ai_quota()
    existing = _existing_request(body.client_request_id)
    if existing:
        if existing['conversation_id'] != identifier or existing['content'] != body.question: raise HTTPException(409, 'Request ID already used')
        prior = admin().table('messages').select('*').eq('parent_message_id', existing['id']).order('created_at', desc=True).limit(1).execute().data
        if prior: return {'message': prior[0]}
        raise HTTPException(409, 'Request is already in progress')
    question = _save_question(identifier, body.question, body.client_request_id)
    try:
        text, citations = answer(body.question, history, ids)
        return {'message': _save_answer(identifier, text, citations, question['id'])}
    except Exception as exc: raise HTTPException(502, 'Answer generation failed') from exc

@router.post('/regenerate')
def regenerate(body: RegenerateRequest):
    identifier = str(body.conversation_id)
    ids, _ = _prepare(identifier, body.document_ids)
    check_ai_quota()
    rows = admin().table('messages').select('*').eq('id', str(body.user_message_id)).eq('conversation_id', identifier).eq('role', 'user').limit(1).execute().data
    if not rows: raise HTTPException(404, 'User message not found')
    messages = admin().table('messages').select('id,role,content').eq('conversation_id', identifier).order('created_at').execute().data
    position = next(i for i,m in enumerate(messages) if m['id'] == str(body.user_message_id))
    if any(m['role'] != 'assistant' for m in messages[position+1:]): raise HTTPException(409, 'Only the latest question can be regenerated')
    try:
        text, citations = answer(rows[0]['content'], messages[max(0,position-settings.max_history_messages):position], ids)
        return {'message': _save_answer(identifier, text, citations, rows[0]['id'])}
    except Exception as exc: raise HTTPException(502, 'Answer regeneration failed') from exc

def event(kind: str, payload: dict) -> str:
    return f'event: {kind}\ndata: {json.dumps(payload)}\n\n'

@router.post('/stream')
def stream(body: ChatRequest):
    identifier = str(body.conversation_id)
    ids, history = _prepare(identifier, body.document_ids)
    check_ai_quota()
    if _existing_request(body.client_request_id): raise HTTPException(409, 'Request ID already used')
    question = _save_question(identifier, body.question, body.client_request_id)
    def events():
        try:
            yield event('status', {'message': 'Understanding question'})
            query = rewrite_query(body.question, history)
            yield event('status', {'message': 'Searching documents'})
            sources = retrieve(query, ids)
            if not sources:
                text = 'The selected documents do not contain enough relevant information to answer this question.'
                yield event('done', {'message': _save_answer(identifier, text, [], question['id'])})
                return
            yield event('status', {'message': 'Generating answer'})
            prompt = build_prompt(body.question, history, sources)
            parts = []
            for response in client().models.generate_content_stream(model=settings.gemini_generation_model, contents=prompt,
                config=types.GenerateContentConfig(system_instruction=SYSTEM, temperature=0.1, max_output_tokens=settings.max_answer_tokens)):
                token = response.text or ''
                if token:
                    parts.append(token); yield event('token', {'text': token})
            text = ''.join(parts).strip()
            if not text: raise GenerationError('Empty model stream')
            valid, citations = validate_citations(text, sources)
            if not valid: raise GenerationError('Citation validation failed')
            saved = _save_answer(identifier, text, citations, question['id'])
            yield event('citations', {'items': citations})
            yield event('done', {'message': saved})
        except GeneratorExit: return
        except Exception: yield event('error', {'message': 'Answer generation failed; the partial answer was not saved'})
    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

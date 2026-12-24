from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from auth import current_user
from config import settings
from database import admin, owned_document
from schemas import DocumentInfo, DocumentPage, Preview
from services.uploads import MIME, validate_upload
from services.extractor import extract

router = APIRouter(prefix='/documents', tags=['documents'])

@router.post('/upload', response_model=DocumentInfo, status_code=202)
async def upload(file: UploadFile = File(...), user_id: str = Depends(current_user)):
    data = await file.read(settings.max_upload_size_mb * 1024 * 1024 + 1)
    name, extension, digest = validate_upload(file.filename or '', data, file.content_type)
    db = admin()
    existing = await run_in_threadpool(lambda: db.table('documents').select('*').eq('user_id', user_id).eq('content_hash', digest).limit(1).execute().data)
    if existing: return existing[0]
    document_id = str(uuid4()); path = f'{user_id}/{document_id}/{name}'
    row = {'id': document_id, 'user_id': user_id, 'filename': name, 'original_filename': name, 'file_type': extension, 'mime_type': MIME[extension], 'file_size': len(data), 'storage_path': path, 'content_hash': digest, 'status': 'pending'}
    try:
        await run_in_threadpool(lambda: db.storage.from_(settings.supabase_storage_bucket).upload(path, data, {'content-type': MIME[extension], 'upsert': 'false'}))
        result = await run_in_threadpool(lambda: db.table('documents').insert(row).execute().data[0])
        await run_in_threadpool(lambda: db.table('processing_jobs').insert({'document_id': document_id, 'user_id': user_id}).execute())
        return result
    except Exception as exc:
        await run_in_threadpool(lambda: db.table('documents').delete().eq('id', document_id).eq('user_id', user_id).execute())
        await run_in_threadpool(lambda: db.storage.from_(settings.supabase_storage_bucket).remove([path]))
        raise HTTPException(503, 'Upload could not be completed') from exc

@router.get('', response_model=DocumentPage)
def list_documents(user_id: str = Depends(current_user), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    rows = admin().table('documents').select('*').eq('user_id', user_id).order('created_at', desc=True).range(offset, offset + limit - 1).execute().data
    return {'items': rows, 'limit': limit, 'offset': offset}

@router.get('/{document_id}', response_model=DocumentInfo)
def detail(document_id: UUID, user_id: str = Depends(current_user)):
    return owned_document(str(document_id), user_id)

@router.get('/{document_id}/status', response_model=DocumentInfo)
def status(document_id: UUID, user_id: str = Depends(current_user)):
    return owned_document(str(document_id), user_id)

@router.get('/{document_id}/preview', response_model=Preview)
def preview(document_id: UUID, user_id: str = Depends(current_user)):
    document = owned_document(str(document_id), user_id)
    if document['status'] != 'completed': raise HTTPException(409, 'Document is not ready')
    data = admin().storage.from_(settings.supabase_storage_bucket).download(document['storage_path'])
    content = '\n\n'.join(block.text for block in extract(data, document['file_type']).blocks)
    return {'text': content[:20000]}

@router.get('/{document_id}/download')
def download(document_id: UUID, user_id: str = Depends(current_user)):
    document = owned_document(str(document_id), user_id)
    data = admin().storage.from_(settings.supabase_storage_bucket).download(document['storage_path'])
    safe = document['filename'].replace('"', '')
    return Response(data, media_type=document['mime_type'], headers={'Content-Disposition': f'attachment; filename="{safe}"'})

@router.post('/{document_id}/reprocess', response_model=DocumentInfo, status_code=202)
def reprocess(document_id: UUID, user_id: str = Depends(current_user)):
    document = owned_document(str(document_id), user_id)
    if document['status'] != 'failed': raise HTTPException(409, 'Only failed documents can be reprocessed')
    db = admin()
    db.table('processing_jobs').update({'status': 'pending', 'attempt_count': 0, 'run_after': 'now()', 'lease_until': None, 'worker_id': None, 'error_message': None}).eq('document_id', str(document_id)).eq('user_id', user_id).execute()
    return db.table('documents').update({'status': 'pending', 'error_message': None}).eq('id', str(document_id)).eq('user_id', user_id).execute().data[0]

@router.delete('/{document_id}', status_code=204)
def delete(document_id: UUID, user_id: str = Depends(current_user)):
    document = owned_document(str(document_id), user_id)
    db = admin()
    db.table('documents').delete().eq('id', str(document_id)).eq('user_id', user_id).execute()
    db.storage.from_(settings.supabase_storage_bucket).remove([document['storage_path']])
    return Response(status_code=204)

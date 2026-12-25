from datetime import datetime, timezone
from uuid import UUID, uuid4
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from config import settings
from database import admin, document
from schemas import DocumentInfo, DocumentPage, Preview
from services.uploads import MIME, validate_upload
from services.extractor import extract

router = APIRouter(prefix='/documents', tags=['documents'])

def remove_document(document_id: str) -> None:
    row = document(document_id)
    db = admin()
    db.table('documents').update({'status': 'deleting', 'processing_stage': None}).eq('id', document_id).execute()
    if not row.get('storage_deleted'):
        try:
            db.storage.from_(settings.supabase_storage_bucket).remove([row['storage_path']])
            db.table('documents').update({'storage_deleted': True}).eq('id', document_id).execute()
        except Exception as exc:
            raise HTTPException(502, 'Storage cleanup failed. Retry deletion.') from exc
    try:
        db.table('documents').delete().eq('id', document_id).execute()
    except Exception as exc:
        raise HTTPException(502, 'Database cleanup failed. Retry deletion.') from exc

@router.post('/upload', response_model=DocumentInfo, status_code=202)
async def upload(file: UploadFile = File(...)):
    data = await file.read(settings.max_upload_size_mb * 1024 * 1024 + 1)
    name, extension, digest = validate_upload(file.filename or '', data, file.content_type)
    db = admin()
    existing = await run_in_threadpool(lambda: db.table('documents').select('*').eq('content_hash', digest).limit(1).execute().data)
    if existing:
        if existing[0]['status'] == 'deleting': raise HTTPException(409, 'Identical document is being deleted; retry shortly')
        return existing[0]
    document_id = str(uuid4()); path = f'{document_id}/{name}'
    row = {'id': document_id, 'filename': name, 'original_filename': name, 'file_type': extension, 'mime_type': MIME[extension], 'file_size': len(data), 'storage_path': path, 'content_hash': digest, 'status': 'pending'}
    try:
        await run_in_threadpool(lambda: db.storage.from_(settings.supabase_storage_bucket).upload(path, data, {'content-type': MIME[extension], 'upsert': 'false'}))
        saved = await run_in_threadpool(lambda: db.table('documents').insert(row).execute().data[0])
        await run_in_threadpool(lambda: db.table('processing_jobs').insert({'document_id': document_id}).execute())
        return saved
    except Exception as exc:
        storage_removed = False
        try:
            await run_in_threadpool(lambda: db.storage.from_(settings.supabase_storage_bucket).remove([path]))
            storage_removed = True
        except Exception:
            pass
        try:
            if storage_removed: await run_in_threadpool(lambda: db.table('documents').delete().eq('id', document_id).execute())
            else: await run_in_threadpool(lambda: db.table('documents').update({'status': 'deleting', 'error_message': 'Upload cleanup required'}).eq('id', document_id).execute())
        except Exception:
            await run_in_threadpool(lambda: db.table('documents').update({'status': 'deleting', 'storage_deleted': storage_removed, 'error_message': 'Upload cleanup required'}).eq('id', document_id).execute())
        raise HTTPException(503, 'Upload could not be completed') from exc

@router.get('', response_model=DocumentPage)
def list_documents(limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0)):
    rows = admin().table('documents').select('*').order('created_at', desc=True).range(offset, offset+limit-1).execute().data
    return {'items': rows, 'limit': limit, 'offset': offset}

@router.delete('')
def clear_all():
    db = admin(); deleted = 0; failed = []
    while True:
        rows = db.table('documents').select('id').order('created_at').limit(100).execute().data
        if not rows: break
        before = deleted
        for row in rows:
            try: remove_document(row['id']); deleted += 1
            except HTTPException: failed.append(row['id'])
        if deleted == before: break
    remaining = {row['id'] for row in db.table('documents').select('id').execute().data}
    return {'deleted_count': deleted, 'failed_ids': [identifier for identifier in dict.fromkeys(failed) if identifier in remaining]}

@router.get('/{document_id}', response_model=DocumentInfo)
def detail(document_id: UUID): return document(str(document_id))

@router.get('/{document_id}/status', response_model=DocumentInfo)
def status(document_id: UUID): return document(str(document_id))

@router.get('/{document_id}/preview', response_model=Preview)
def preview(document_id: UUID):
    row = document(str(document_id))
    if row['status'] != 'completed': raise HTTPException(409, 'Document is not ready')
    data = admin().storage.from_(settings.supabase_storage_bucket).download(row['storage_path'])
    extracted = extract(data, row['file_type'])
    return {'text': '\n\n'.join(b.text for b in extracted.blocks)[:20000], 'blocks': [b.__dict__ for b in extracted.blocks[:100]]}

@router.get('/{document_id}/download')
def download(document_id: UUID, inline: bool = False):
    row = document(str(document_id))
    if row['status'] == 'deleting': raise HTTPException(409, 'Document is being deleted')
    data = admin().storage.from_(settings.supabase_storage_bucket).download(row['storage_path'])
    filename = row['filename'].replace('"', '')
    disposition = 'inline' if inline and row['file_type'] == 'pdf' else 'attachment'
    return Response(data, media_type=row['mime_type'], headers={'Content-Disposition': f'{disposition}; filename="{filename}"'})

@router.post('/{document_id}/reprocess', response_model=DocumentInfo, status_code=202)
def reprocess(document_id: UUID):
    row = document(str(document_id))
    if row['status'] != 'failed': raise HTTPException(409, 'Only failed documents can be retried')
    db = admin()
    db.table('processing_jobs').update({'status': 'pending', 'attempt_count': 0, 'run_after': datetime.now(timezone.utc).isoformat(), 'lease_until': None, 'worker_id': None, 'error_message': None}).eq('document_id', str(document_id)).execute()
    return db.table('documents').update({'status': 'pending', 'error_message': None, 'processing_stage': None}).eq('id', str(document_id)).execute().data[0]

@router.delete('/{document_id}', status_code=204)
def delete(document_id: UUID):
    remove_document(str(document_id))
    return Response(status_code=204)

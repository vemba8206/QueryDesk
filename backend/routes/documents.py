from datetime import datetime, timezone
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from storage3.exceptions import StorageApiError
from config import settings
from database import admin, document
from schemas import DocumentInfo, DocumentPage, Preview
from services.uploads import MIME, original_name, spool_upload, validate_upload
from services.storage_io import iter_download

router = APIRouter(prefix='/documents', tags=['documents'])
log = logging.getLogger(__name__)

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
    with TemporaryDirectory(prefix='querydesk-upload-') as directory:
        source = Path(directory) / 'source'
        await run_in_threadpool(spool_upload, file, source)
        name, extension, digest = await run_in_threadpool(validate_upload, file.filename or '', source, file.content_type)
        db = admin()
        existing = await run_in_threadpool(lambda: db.table('documents').select('*').eq('content_hash', digest).limit(1).execute().data)
        if existing:
            if existing[0]['status'] == 'deleting': raise HTTPException(409, 'Identical document is being deleted; retry shortly')
            return existing[0]
        document_id = str(uuid4()); path = f'{document_id}/{name}'
        row = {'id': document_id, 'filename': name, 'original_filename': original_name(file.filename or ''), 'file_type': extension,
               'mime_type': MIME[extension], 'file_size': source.stat().st_size, 'storage_path': path, 'content_hash': digest, 'status': 'pending'}
        stage = 'storage'
        try:
            await run_in_threadpool(lambda: db.storage.from_(settings.supabase_storage_bucket).upload(path, source, {'content-type': MIME[extension], 'upsert': 'false'}))
            stage = 'document'
            saved = await run_in_threadpool(lambda: db.table('documents').insert(row).execute().data[0])
            stage = 'job'
            await run_in_threadpool(lambda: db.table('processing_jobs').insert({'document_id': document_id}).execute())
            log.info('Upload queued document=%s bytes=%s type=%s', document_id, row['file_size'], extension)
            return saved
        except Exception as exc:
            log.exception('Upload failed document=%s stage=%s category=%s', document_id, stage, type(exc).__name__)
            storage_removed = False
            try:
                await run_in_threadpool(lambda: db.storage.from_(settings.supabase_storage_bucket).remove([path]))
                storage_removed = True
            except Exception:
                log.exception('Upload cleanup failed document=%s stage=storage', document_id)
            try:
                if storage_removed: await run_in_threadpool(lambda: db.table('documents').delete().eq('id', document_id).execute())
                else: await run_in_threadpool(lambda: db.table('documents').update({'status': 'deleting', 'error_message': 'Upload cleanup required'}).eq('id', document_id).execute())
            except Exception:
                log.exception('Upload cleanup failed document=%s stage=database', document_id)
            if stage == 'storage' and isinstance(exc, StorageApiError):
                code = int(exc.status) if str(exc.status).isdigit() else 502
                if code == 413:
                    raise HTTPException(413, 'Supabase Storage rejected the file size; check project and bucket file limits') from exc
                if code in (401, 403):
                    raise HTTPException(503, 'Supabase Storage denied the upload; check the server key and bucket permissions') from exc
            raise HTTPException(503, f'Upload failed while saving the {stage}; inspect backend logs for document {document_id}') from exc

@router.get('', response_model=DocumentPage)
def list_documents(limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0)):
    rows = admin().table('documents').select('*').order('created_at', desc=True).range(offset, offset+limit-1).execute().data
    return {'items': rows, 'limit': limit, 'offset': offset}

@router.delete('')
def clear_all():
    db = admin(); deleted = 0; failed = []; identifiers = []; offset = 0
    while True:
        rows = db.table('documents').select('id').order('created_at').range(offset, offset + 99).execute().data
        identifiers.extend(row['id'] for row in rows)
        if len(rows) < 100: break
        offset += len(rows)
    for identifier in identifiers:
        try: remove_document(identifier); deleted += 1
        except HTTPException: failed.append(identifier)
    return {'deleted_count': deleted, 'failed_ids': failed}

@router.get('/{document_id}', response_model=DocumentInfo)
def detail(document_id: UUID): return document(str(document_id))

@router.get('/{document_id}/status', response_model=DocumentInfo)
def status(document_id: UUID): return document(str(document_id))

@router.get('/{document_id}/preview', response_model=Preview)
def preview(document_id: UUID, offset: int = Query(0, ge=0)):
    row = document(str(document_id))
    if row['status'] != 'completed': raise HTTPException(409, 'Document is not ready')
    rows = admin().table('document_chunks').select('content,page_number,slide_number,section_title').eq('document_id', str(document_id)).order('chunk_index').range(offset, offset + 100).execute().data
    has_more = len(rows) > 100
    blocks = [{'text': item['content'], 'page_number': item['page_number'], 'slide_number': item['slide_number'], 'section_title': item['section_title']} for item in rows[:100]]
    return {'text': '\n\n'.join(item['text'] for item in blocks), 'blocks': blocks,
            'has_more': has_more, 'next_offset': offset + len(blocks) if has_more else None}

@router.get('/{document_id}/download')
def download(document_id: UUID, inline: bool = False):
    row = document(str(document_id))
    if row['status'] == 'deleting': raise HTTPException(409, 'Document is being deleted')
    filename = row['filename'].replace('"', '')
    disposition = 'inline' if inline and row['file_type'] == 'pdf' else 'attachment'
    return StreamingResponse(iter_download(row['storage_path']), media_type=row['mime_type'],
                             headers={'Content-Disposition': f'{disposition}; filename="{filename}"'})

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

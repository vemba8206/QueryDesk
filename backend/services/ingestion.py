"""Durable PostgreSQL job worker started by the API process."""
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4
import httpx
from config import settings
from database import admin
from services.chunker import iter_chunks
from services.embeddings import EmbeddingError, embed_documents
from services.extractor import extract_for_processing
from services.storage_io import download_to_file

log = logging.getLogger(__name__)


def retry_delay(attempt: int) -> int:
    return min(300, 2 ** min(attempt, 8))


def explain_failure(stage: str, exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if stage == 'downloading':
            return f'Storage download failed (HTTP {code}); check the private bucket, object, and server key'
        return f'Storage request failed (HTTP {code})'
    if isinstance(exc, EmbeddingError):
        return f'Embedding failed: {exc}'
    if isinstance(exc, ValueError) and (stage == 'extracting' or 'extractable text' in str(exc) or 'PDF requires a password' in str(exc)):
        return f'Text extraction failed: {str(exc)[:250]}'
    if stage == 'chunking' and isinstance(exc, ValueError):
        return f'Chunk preparation failed: {str(exc)[:250]}'
    if stage in ('saving', 'indexing'):
        return f'Database index write failed ({type(exc).__name__}); inspect Render logs'
    return f'{stage.capitalize()} failed ({type(exc).__name__}); inspect Render logs'


def process_job(job: dict, worker_id: str) -> bool:
    db = admin()
    document_id = job['document_id']
    rows = db.table('documents').select('*').eq('id', document_id).limit(1).execute().data
    if not rows or rows[0]['status'] == 'deleting':
        return False
    document = rows[0]
    stage = 'starting'
    try:
        started = db.table('documents').update({
            'status': 'processing', 'processing_stage': 'downloading',
            'processing_attempts': job['attempt_count'], 'error_message': None,
        }).eq('id', document_id).neq('status', 'deleting').execute().data
        if not started:
            return False
        with TemporaryDirectory(prefix='querydesk-processing-') as directory:
            source = Path(directory) / 'original'
            stage = 'downloading'
            log.info('Processing document=%s stage=%s attempt=%s', document_id, stage, job['attempt_count'])
            download_to_file(document['storage_path'], source)
            stage = 'extracting'
            db.table('documents').update({'processing_stage': stage}).eq('id', document_id).eq('status', 'processing').execute()
            extracted = extract_for_processing(source, document['file_type'])
            stage = 'chunking'
            db.table('documents').update({'page_count': extracted.page_count, 'processing_stage': stage}).eq('id', document_id).eq('status', 'processing').execute()
            parts = iter_chunks(extracted.blocks, settings.chunk_size, settings.chunk_overlap, settings.max_chunk_size)
            first = next(parts, None)
            if first is None: raise ValueError('No nonempty text chunks were extracted')
            stage = 'indexing'
            if not db.rpc('reset_processing_chunks', {'p_job_id': job['id'], 'p_worker_id': worker_id}).execute().data:
                return False  # Lease expired or deletion began; do not recreate chunks.
            count = 0
            pending = [first]
            def save_batch(batch):
                nonlocal stage, count
                stage = 'embedding'
                db.table('documents').update({'processing_stage': stage}).eq('id', document_id).eq('status', 'processing').execute()
                vectors = embed_documents([f"title: {document['original_filename']} | text: {part.content}" for part in batch])
                if len(vectors) != len(batch):
                    raise EmbeddingError('Embedding response count mismatch')
                stage = 'saving'
                db.table('documents').update({'processing_stage': stage}).eq('id', document_id).eq('status', 'processing').execute()
                payload = [{**part.__dict__, 'embedding': vector} for part, vector in zip(batch, vectors)]
                if not db.rpc('append_processing_chunks', {
                    'p_job_id': job['id'], 'p_worker_id': worker_id, 'p_chunks': payload,
                }).execute().data:
                    return False
                count += len(batch)
                log.info('Processing document=%s stage=saving chunks=%s', document_id, count)
                return True

            for part in parts:
                pending.append(part)
                if len(pending) == settings.embedding_batch_size:
                    if not save_batch(pending): return False
                    pending = []
            if pending and not save_batch(pending): return False
            if not count: raise ValueError('No nonempty text chunks were extracted')

            if not db.rpc('finish_processing_job', {
                'p_job_id': job['id'], 'p_worker_id': worker_id,
                'p_count': count, 'p_model': settings.gemini_embedding_model,
            }).execute().data:
                return False
            log.info('Processing document=%s stage=ready chunks=%s', document_id, count)
            return True
    except Exception as exc:
        message = explain_failure(stage, exc)
        log.exception('Processing document=%s stage=%s category=%s', document_id, stage, type(exc).__name__)
        terminal = (job['attempt_count'] >= settings.job_max_attempts or isinstance(exc, ValueError)
                    or isinstance(exc, EmbeddingError) and not exc.retryable
                    or isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (400, 401, 403, 404, 413))
        if terminal:
            try:
                db.table('document_chunks').delete().eq('document_id', document_id).execute()
            except Exception:
                log.exception('Processing document=%s stage=cleanup category=DatabaseError', document_id)
        db.table('processing_jobs').update({
            'status': 'failed' if terminal else 'pending',
            'run_after': (datetime.now(timezone.utc) + timedelta(seconds=retry_delay(job['attempt_count']))).isoformat(),
            'lease_until': None, 'worker_id': None, 'error_message': message[:500],
        }).eq('id', job['id']).eq('worker_id', worker_id).execute()
        db.table('documents').update({
            'status': 'failed' if terminal else 'pending', 'processing_stage': None, 'error_message': message[:500],
        }).eq('id', document_id).eq('status', 'processing').execute()
        return False


def run_worker(stop: Event | None = None) -> None:
    logging.basicConfig(level=logging.INFO)
    worker_id = str(uuid4())
    stop = stop or Event()
    while not stop.is_set():
        try:
            jobs = admin().rpc('claim_processing_job', {
                'p_worker_id': worker_id, 'p_max_attempts': settings.job_max_attempts,
            }).execute().data or []
            if jobs:
                process_job(jobs[0], worker_id)
            else:
                stop.wait(settings.worker_poll_seconds)
        except Exception:
            log.exception('Worker polling failed category=DatabaseError')
            stop.wait(settings.worker_poll_seconds)


if __name__ == '__main__':
    run_worker()

"""Durable worker driven by PostgreSQL jobs; run separately from the API."""
import logging
from threading import Event
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from config import settings
from database import admin
from services.extractor import extract
from services.chunker import chunk
from services.embeddings import embed_documents

log = logging.getLogger(__name__)

def retry_delay(attempt: int) -> int:
    return min(300, 2 ** min(attempt, 8))

def process_job(job: dict, worker_id: str) -> bool:
    db = admin(); document_id = job['document_id']
    rows = db.table('documents').select('*').eq('id', document_id).limit(1).execute().data
    if not rows or rows[0]['status'] == 'deleting': return False
    document = rows[0]
    started = db.table('documents').update({'status': 'processing', 'processing_stage': 'extracting', 'processing_attempts': job['attempt_count'], 'error_message': None}).eq('id', document_id).neq('status', 'deleting').execute().data
    if not started: return False
    try:
        data = db.storage.from_(settings.supabase_storage_bucket).download(document['storage_path'])
        extracted = extract(data, document['file_type'])
        db.table('documents').update({'page_count': extracted.page_count, 'processing_stage': 'chunking'}).eq('id', document_id).eq('status', 'processing').execute()
        parts = chunk(extracted, settings.chunk_size, settings.chunk_overlap, settings.max_chunk_size)
        db.table('documents').update({'processing_stage': 'embedding'}).eq('id', document_id).eq('status', 'processing').execute()
        vectors = embed_documents([f"title: {document['original_filename']} | text: {p.content}" for p in parts])
        payload = [{**p.__dict__, 'embedding': vector} for p, vector in zip(parts, vectors)]
        completed = db.rpc('complete_processing_job', {'p_job_id': job['id'], 'p_worker_id': worker_id, 'p_chunks': payload, 'p_model': settings.gemini_embedding_model}).execute().data
        if completed:
            db.table('document_summaries').delete().eq('document_id', document_id).execute()
            db.table('documents').update({'processing_stage': None}).eq('id', document_id).execute()
            log.info('Document indexed %s chunks=%s', document_id, len(parts))
        return bool(completed)
    except Exception as exc:
        log.exception('Document processing failed id=%s', document_id)
        terminal = job['attempt_count'] >= settings.job_max_attempts
        db.table('processing_jobs').update({'status': 'failed' if terminal else 'pending', 'run_after': (datetime.now(timezone.utc) + timedelta(seconds=retry_delay(job['attempt_count']))).isoformat(), 'lease_until': None, 'worker_id': None, 'error_message': str(exc)[:500]}).eq('id', job['id']).eq('worker_id', worker_id).execute()
        db.table('documents').update({'status': 'failed' if terminal else 'pending', 'processing_stage': None, 'error_message': str(exc)[:500]}).eq('id', document_id).eq('status', 'processing').execute()
        return False

def run_worker(stop: Event | None = None) -> None:
    logging.basicConfig(level=logging.INFO)
    worker_id = str(uuid4())
    stop = stop or Event()
    while not stop.is_set():
        try:
            jobs = admin().rpc('claim_processing_job', {'p_worker_id': worker_id, 'p_max_attempts': settings.job_max_attempts}).execute().data or []
            if jobs: process_job(jobs[0], worker_id)
            else: stop.wait(settings.worker_poll_seconds)
        except Exception:
            log.exception('Worker polling failed')
            stop.wait(settings.worker_poll_seconds)

if __name__ == '__main__':
    run_worker()

from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from datetime import datetime, timezone
from main import app

client = TestClient(app)
DOC_ID = '00000000-0000-0000-0000-000000000001'

def test_health_and_unconfigured_database():
    assert client.get('/health').json() == {'status': 'ok'}
    with patch('config.Settings.missing', return_value=['supabase_url']):
        assert client.get('/ready').status_code == 503

def test_upload_validation():
    assert client.post('/api/v1/documents/upload', files={'file': ('bad.exe', b'x')}).status_code == 415
    assert client.post('/api/v1/documents/upload', files={'file': ('empty.txt', b'')}).status_code == 400
    assert client.post('/api/v1/documents/upload', files={'file': ('bad.pdf', b'bad')}).status_code == 422

def test_duplicate_upload_reuses_existing_document():
    row = {'id': DOC_ID, 'original_filename': 'note.txt', 'file_type': 'txt', 'mime_type': 'text/plain', 'file_size': 5,
           'status': 'completed', 'chunk_count': 1, 'processing_attempts': 1, 'created_at': datetime.now(timezone.utc).isoformat(), 'updated_at': datetime.now(timezone.utc).isoformat()}
    with patch('routes.documents.admin') as provider:
        provider.return_value.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [row]
        result = client.post('/api/v1/documents/upload', files={'file': ('note.txt', b'hello', 'text/plain')})
        assert result.status_code == 202 and result.json()['id'] == DOC_ID
        provider.return_value.storage.from_.assert_not_called()


def test_upload_stores_file_and_queues_processing_job():
    now = datetime.now(timezone.utc).isoformat()
    with patch('routes.documents.admin') as provider:
        db = provider.return_value
        documents = MagicMock()
        jobs = MagicMock()
        db.table.side_effect = lambda name: {'documents': documents, 'processing_jobs': jobs}[name]
        documents.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
        def inserted():
            data = documents.insert.call_args.args[0]
            return MagicMock(data=[{**data, 'created_at': now, 'updated_at': now}])
        documents.insert.return_value.execute.side_effect = inserted
        result = client.post('/api/v1/documents/upload', files={'file': ('notes.txt', b'A useful fact.', 'text/plain')})
        assert result.status_code == 202
        assert result.json()['status'] == 'pending'
        assert db.storage.from_.return_value.upload.call_count == 1
        assert jobs.insert.call_args.args[0]['document_id'] == result.json()['id']

def test_missing_document_and_chat_scope():
    with patch('database.admin') as provider:
        provider.return_value.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
        assert client.get(f'/api/v1/documents/{DOC_ID}').status_code == 404
    assert client.post('/api/v1/chat', json={'conversation_id': DOC_ID, 'question': 'What?', 'document_ids': []}).status_code == 422


def test_document_selection_has_no_twenty_document_cap():
    from schemas import ChatRequest
    ids = [f'00000000-0000-0000-0000-{index:012d}' for index in range(25)]
    request = ChatRequest(conversation_id=DOC_ID, question='Compare documents', document_ids=ids)
    assert len(request.document_ids) == 25

def test_preview_and_download():
    row = {'id': DOC_ID, 'status': 'completed', 'storage_path': 'doc/file.txt', 'file_type': 'txt', 'filename': 'file.txt', 'mime_type': 'text/plain'}
    with patch('routes.documents.document', return_value=row), patch('routes.documents.admin') as provider, patch('routes.documents.iter_download', return_value=iter([b'Actual ', b'text'])):
        provider.return_value.table.return_value.select.return_value.eq.return_value.order.return_value.range.return_value.execute.return_value.data = [
            {'content': 'Actual text', 'page_number': None, 'slide_number': None, 'section_title': None}]
        assert client.get(f'/api/v1/documents/{DOC_ID}/preview').json()['text'] == 'Actual text'
        assert client.get(f'/api/v1/documents/{DOC_ID}/download').content == b'Actual text'


def test_preview_exposes_next_page_instead_of_truncating():
    row = {'id': DOC_ID, 'status': 'completed'}
    chunks = [{'content': f'Chunk {i}', 'page_number': i + 1, 'slide_number': None, 'section_title': None} for i in range(101)]
    with patch('routes.documents.document', return_value=row), patch('routes.documents.admin') as provider:
        provider.return_value.table.return_value.select.return_value.eq.return_value.order.return_value.range.return_value.execute.return_value.data = chunks
        result = client.get(f'/api/v1/documents/{DOC_ID}/preview').json()
        assert len(result['blocks']) == 100
        assert result['has_more'] and result['next_offset'] == 100

def test_storage_failure_keeps_deleting_record():
    row = {'id': DOC_ID, 'status': 'completed', 'storage_deleted': False, 'storage_path': 'doc/file.txt'}
    with patch('routes.documents.document', return_value=row), patch('routes.documents.admin') as provider:
        provider.return_value.storage.from_.return_value.remove.side_effect = RuntimeError('offline')
        assert client.delete(f'/api/v1/documents/{DOC_ID}').status_code == 502
        assert provider.return_value.table.return_value.update.called

def test_bulk_delete_returns_partial_failures():
    with patch('routes.documents.admin') as provider, patch('routes.documents.remove_document') as remove:
        provider.return_value.table.return_value.select.return_value.order.return_value.range.return_value.execute.return_value.data = [{'id': DOC_ID}]
        from fastapi import HTTPException
        remove.side_effect = HTTPException(502, 'offline')
        result = client.delete('/api/v1/documents').json()
        assert result == {'deleted_count': 0, 'failed_ids': [DOC_ID]}


def test_bulk_delete_visits_later_pages_after_failures():
    identifiers = [f'00000000-0000-0000-0000-{index:012d}' for index in range(102)]
    with patch('routes.documents.admin') as provider, patch('routes.documents.remove_document') as remove:
        query = provider.return_value.table.return_value.select.return_value.order.return_value.range
        query.return_value.execute.return_value.data = []
        query.side_effect = lambda start, end: MagicMock(execute=lambda: MagicMock(data=[{'id': value} for value in identifiers[start:end + 1]]))
        remove.side_effect = lambda identifier: (_ for _ in ()).throw(__import__('fastapi').HTTPException(502)) if identifier == identifiers[0] else None
        result = client.delete('/api/v1/documents').json()
        assert result == {'deleted_count': 101, 'failed_ids': [identifiers[0]]}
        assert remove.call_count == 102

def test_stream_error_event():
    with patch('routes.chat._prepare', return_value=(['doc'], [])), patch('routes.chat._save_question', return_value={'id': 'question'}), patch('routes.chat.retrieve', side_effect=RuntimeError('offline')):
        result = client.post('/api/v1/chat/stream', json={'conversation_id': DOC_ID, 'question': 'What?', 'document_ids': [DOC_ID]})
        assert 'event: error' in result.text and 'event: done' not in result.text

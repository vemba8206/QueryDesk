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

def test_missing_document_and_chat_scope():
    with patch('database.admin') as provider:
        provider.return_value.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
        assert client.get(f'/api/v1/documents/{DOC_ID}').status_code == 404
    assert client.post('/api/v1/chat', json={'conversation_id': DOC_ID, 'question': 'What?', 'document_ids': []}).status_code == 422

def test_preview_and_download():
    row = {'id': DOC_ID, 'status': 'completed', 'storage_path': 'doc/file.txt', 'file_type': 'txt', 'filename': 'file.txt', 'mime_type': 'text/plain'}
    with patch('routes.documents.document', return_value=row), patch('routes.documents.admin') as provider:
        provider.return_value.storage.from_.return_value.download.return_value = b'Actual text'
        assert client.get(f'/api/v1/documents/{DOC_ID}/preview').json()['text'] == 'Actual text'
        assert client.get(f'/api/v1/documents/{DOC_ID}/download').content == b'Actual text'

def test_storage_failure_keeps_deleting_record():
    row = {'id': DOC_ID, 'status': 'completed', 'storage_deleted': False, 'storage_path': 'doc/file.txt'}
    with patch('routes.documents.document', return_value=row), patch('routes.documents.admin') as provider:
        provider.return_value.storage.from_.return_value.remove.side_effect = RuntimeError('offline')
        assert client.delete(f'/api/v1/documents/{DOC_ID}').status_code == 502
        assert provider.return_value.table.return_value.update.called

def test_bulk_delete_returns_partial_failures():
    with patch('routes.documents.admin') as provider, patch('routes.documents.remove_document') as remove:
        provider.return_value.table.return_value.select.return_value.order.return_value.limit.return_value.execute.return_value.data = [{'id': DOC_ID}]
        provider.return_value.table.return_value.select.return_value.execute.return_value.data = [{'id': DOC_ID}]
        from fastapi import HTTPException
        remove.side_effect = HTTPException(502, 'offline')
        result = client.delete('/api/v1/documents').json()
        assert result == {'deleted_count': 0, 'failed_ids': [DOC_ID]}

def test_stream_error_event():
    with patch('routes.chat._prepare', return_value=(['doc'], [])), patch('routes.chat._save_question', return_value={'id': 'question'}), patch('routes.chat.retrieve', side_effect=RuntimeError('offline')):
        result = client.post('/api/v1/chat/stream', json={'conversation_id': DOC_ID, 'question': 'What?', 'document_ids': [DOC_ID]})
        assert 'event: error' in result.text and 'event: done' not in result.text

from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)

def test_health_and_auth():
    assert client.get('/health').json() == {'status': 'ok'}
    assert client.get('/api/v1/documents').status_code == 401

def test_invalid_token():
    with patch('auth.auth_client') as provider:
        provider.return_value.auth.get_user.side_effect = ValueError('bad')
        assert client.get('/api/v1/documents', headers={'Authorization': 'Bearer bad'}).status_code == 401

def test_document_ownership():
    from auth import current_user
    app.dependency_overrides[current_user] = lambda: 'user-1'
    try:
        with patch('database.admin') as provider:
            provider.return_value.table.return_value.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
            assert client.get('/api/v1/documents/00000000-0000-0000-0000-000000000001').status_code == 404
    finally:
        app.dependency_overrides.clear()

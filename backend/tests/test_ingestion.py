from io import BytesIO
from unittest.mock import MagicMock, patch
import pytest
from fastapi import HTTPException
from docx import Document
from pptx import Presentation
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from services.extractor import Block, Extraction, extract, extract_for_processing, normalize
from services.chunker import chunk
from services.embeddings import EmbeddingError, validate_vector, _embed
from services.ingestion import retry_delay, process_job, explain_failure
from services.uploads import validate_upload
from config import Settings
from pathlib import Path
import httpx

def test_text_and_normalization():
    assert normalize('A\x00   B\n\n\nC') == 'A B\n\nC'
    result = extract(b'# Heading\n\nSome text', 'md')
    assert result.blocks[0].section_title == 'Heading'
    assert 'Some text' in result.blocks[1].text

def test_pdf_docx_pptx():
    pdf = PdfWriter(); pdf.add_blank_page(100, 100)
    data = BytesIO(); pdf.write(data)
    with pytest.raises(ValueError, match='OCR'): extract(data.getvalue(), 'pdf')
    doc = Document(); doc.add_heading('Section'); doc.add_paragraph('Body'); doc.add_table(rows=1, cols=1).cell(0, 0).text = 'Cell'
    data = BytesIO(); doc.save(data)
    blocks = extract(data.getvalue(), 'docx').blocks
    assert [b.text for b in blocks] == ['Section', 'Body', 'Cell']
    assert blocks[-1].section_title == 'Section'
    deck = Presentation(); slide = deck.slides.add_slide(deck.slide_layouts[6]); slide.shapes.add_textbox(0, 0, 100, 100).text = 'Slide'
    data = BytesIO(); deck.save(data)
    assert extract(data.getvalue(), 'pptx').blocks[0].slide_number == 1


def test_pdf_with_owner_password_and_empty_user_password_is_readable():
    pdf = PdfWriter()
    pdf.add_blank_page(100, 100)
    pdf.encrypt(user_password='', owner_password='owner-secret')
    data = BytesIO()
    pdf.write(data)
    with pytest.raises(ValueError, match='OCR'):
        extract(data.getvalue(), 'pdf')


def test_pdf_requiring_user_password_is_rejected():
    pdf = PdfWriter()
    pdf.add_blank_page(100, 100)
    pdf.encrypt(user_password='required-secret', owner_password='owner-secret')
    data = BytesIO()
    pdf.write(data)
    with pytest.raises(ValueError, match='requires a password'):
        extract(data.getvalue(), 'pdf')


def test_pdf_processes_text_on_hundreds_of_pages(tmp_path):
    pdf = PdfWriter()
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    font_ref = pdf._add_object(font)
    for page_number in range(1, 221):
        page = pdf.add_blank_page(300, 300)
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font_ref})})
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 12 Tf 30 150 Td (Page fact {page_number}) Tj ET'.encode())
        page[NameObject('/Contents')] = pdf._add_object(stream)
    data = BytesIO()
    pdf.write(data)
    extracted = extract(data.getvalue(), 'pdf')
    assert extracted.page_count == 220
    assert len(extracted.blocks) == 220
    assert extracted.blocks[0].text == 'Page fact 1'
    assert extracted.blocks[-1].text == 'Page fact 220'
    parts = chunk(extracted)
    assert any('Page fact 220' in part.content for part in parts)
    path = tmp_path / 'long.pdf'
    path.write_bytes(data.getvalue())
    streamed = extract_for_processing(path, 'pdf')
    assert streamed.page_count == 220
    assert len(list(streamed.blocks)) == 220

def test_chunk_metadata_and_overlap():
    source = Extraction([Block('First sentence. ' * 40, page_number=2, section_title='A'), Block('Second sentence. ' * 40, page_number=2, section_title='A')])
    parts = chunk(source, target=100, overlap=10, maximum=120)
    assert len(parts) >= 2
    assert all(p.token_count <= 120 and p.page_number == 2 and p.section_title == 'A' for p in parts)
    assert parts[0].content[-15:] in parts[1].content

def test_upload_validation(tmp_path):
    assert validate_upload('../note.txt', b'hello', 'text/plain')[0] == 'note.txt'
    large = tmp_path / 'large.txt'
    large.write_bytes(b'x' * (1024 * 1024 + 1))
    assert validate_upload('large.txt', large, 'text/plain')[1] == 'txt'
    for name, data, status in [('bad.exe', b'x', 415), ('empty.txt', b'', 400), ('bad.pdf', b'bad', 422)]:
        with pytest.raises(HTTPException) as caught: validate_upload(name, data, None)
        assert caught.value.status_code == status


def test_storage_download_streams_to_temporary_file(monkeypatch, tmp_path):
    from config import settings
    from services.storage_io import download_to_file
    monkeypatch.setattr(settings, 'supabase_url', 'https://example.supabase.co')
    monkeypatch.setattr(settings, 'supabase_service_role_key', 'test-server-key')
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, content=b'first second')
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with patch('services.storage_io.httpx.Client', return_value=client):
        target = tmp_path / 'original'
        download_to_file('uuid/a b.txt', target)
    assert target.read_bytes() == b'first second'
    assert seen[0].url.path == '/storage/v1/object/authenticated/documents/uuid/a b.txt'
    assert seen[0].headers['authorization'] == 'Bearer test-server-key'


def test_long_single_block_is_chunked_without_exceeding_limit():
    parts = chunk(Extraction([Block('A' * 6000)]))
    assert len(parts) > 1
    assert all(part.token_count <= 800 for part in parts)
    unicode_parts = chunk(Extraction([Block('文' * 3000)]))
    assert len(unicode_parts) > 1
    assert all(part.token_count <= 800 for part in unicode_parts)

def test_embedding_validation_and_failure(monkeypatch):
    with pytest.raises(EmbeddingError): validate_vector([1.0], 768)
    from config import settings
    monkeypatch.setattr(settings, 'gemini_api_key', '')
    with pytest.raises(EmbeddingError, match='missing'): _embed(['text'], 'RETRIEVAL_DOCUMENT')

def test_job_retry_bound():
    assert retry_delay(1) == 2
    assert retry_delay(100) == 256
    assert 'scanned documents require OCR' in explain_failure('chunking', ValueError('No extractable text; scanned documents require OCR'))

def test_deleted_document_is_not_recreated():
    with patch('services.ingestion.admin') as provider:
        provider.return_value.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [{'status': 'deleting'}]
        assert process_job({'document_id': 'doc', 'id': 'job'}, 'worker') is False
        provider.return_value.rpc.assert_not_called()


def test_worker_embeds_and_saves_all_chunks_in_batches():
    blocks = [Block(f'Page {number} fact ' + 'x' * 100, page_number=number) for number in range(1, 71)]
    row = {'id': 'document', 'status': 'pending', 'storage_path': 'document/file.txt',
           'file_type': 'txt', 'original_filename': 'file.txt'}
    with (patch('services.ingestion.admin') as provider,
          patch('services.ingestion.download_to_file') as download,
          patch('services.ingestion.extract_for_processing', return_value=Extraction(blocks, 70)),
          patch('services.ingestion.embed_documents', side_effect=lambda texts: [[0.1] * 768 for _ in texts])):
        db = provider.return_value
        db.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [row]
        db.table.return_value.update.return_value.eq.return_value.neq.return_value.execute.return_value.data = [row]
        db.rpc.return_value.execute.return_value.data = True
        assert process_job({'document_id': 'document', 'id': 'job', 'attempt_count': 1}, 'worker') is True
        download.assert_called_once()
        calls = [call for call in db.rpc.call_args_list if call.args[0] == 'append_processing_chunks']
        assert len(calls) == 3
        assert sum(len(call.args[1]['p_chunks']) for call in calls) == 70
        assert [call.args[0] for call in db.rpc.call_args_list][0] == 'reset_processing_chunks'
        assert [call.args[0] for call in db.rpc.call_args_list][-1] == 'finish_processing_job'

def test_schema_dimension_matches_config():
    sql = (Path(__file__).parents[2] / 'supabase/migrations/001_initial_schema.sql').read_text()
    assert f'vector({Settings().embedding_dimensions})' in sql
    assert 'create policy documents_owner' in sql
    assert 'claim_processing_job' in sql

def test_embedding_response_mock(monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, 'gemini_api_key', 'test-key')
    response = MagicMock()
    response.embeddings = [MagicMock(values=[1.0] * 768)]
    with patch('services.embeddings.genai.Client') as client:
        client.return_value.models.embed_content.return_value = response
        vectors = _embed(['example'], 'RETRIEVAL_DOCUMENT')
    assert len(vectors[0]) == 768
    assert abs(sum(v * v for v in vectors[0]) - 1) < 0.00001

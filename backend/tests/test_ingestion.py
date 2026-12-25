from io import BytesIO
from unittest.mock import MagicMock, patch
import pytest
from fastapi import HTTPException
from docx import Document
from pptx import Presentation
from pypdf import PdfWriter
from services.extractor import Block, Extraction, extract, normalize
from services.chunker import chunk
from services.embeddings import EmbeddingError, validate_vector, _embed
from services.ingestion import retry_delay, process_job
from services.uploads import validate_upload
from config import Settings
from pathlib import Path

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

def test_chunk_metadata_and_overlap():
    source = Extraction([Block('First sentence. ' * 40, page_number=2, section_title='A'), Block('Second sentence. ' * 40, page_number=2, section_title='A')])
    parts = chunk(source, target=100, overlap=10, maximum=120)
    assert len(parts) >= 2
    assert all(p.token_count <= 120 and p.page_number == 2 and p.section_title == 'A' for p in parts)
    assert parts[0].content[-15:] in parts[1].content

def test_upload_validation(monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, 'max_upload_size_mb', 1)
    assert validate_upload('../note.txt', b'hello', 'text/plain')[0] == 'note.txt'
    for name, data, status in [('bad.exe', b'x', 415), ('empty.txt', b'', 400), ('big.txt', b'x' * (1024 * 1024 + 1), 413), ('bad.pdf', b'bad', 422)]:
        with pytest.raises(HTTPException) as caught: validate_upload(name, data, None)
        assert caught.value.status_code == status

def test_embedding_validation_and_failure(monkeypatch):
    with pytest.raises(EmbeddingError): validate_vector([1.0], 768)
    from config import settings
    monkeypatch.setattr(settings, 'gemini_api_key', '')
    with pytest.raises(EmbeddingError, match='missing'): _embed(['text'], 'RETRIEVAL_DOCUMENT')

def test_job_retry_bound():
    assert retry_delay(1) == 2
    assert retry_delay(100) == 256

def test_deleted_document_is_not_recreated():
    with patch('services.ingestion.admin') as provider:
        provider.return_value.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [{'status': 'deleting'}]
        assert process_job({'document_id': 'doc', 'id': 'job'}, 'worker') is False
        provider.return_value.rpc.assert_not_called()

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

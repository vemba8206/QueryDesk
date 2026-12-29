from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Iterable
import re
import unicodedata
from docx import Document
from pptx import Presentation
from pypdf import PdfReader

@dataclass
class Block:
    text: str
    page_number: int | None = None
    slide_number: int | None = None
    section_title: str | None = None
    metadata: dict = field(default_factory=dict)

@dataclass
class Extraction:
    blocks: list[Block]
    page_count: int | None = None

@dataclass
class ProcessingExtraction:
    blocks: Iterable[Block]
    page_count: int | None = None

def pdf_reader(data: bytes | Path) -> PdfReader:
    reader = PdfReader(BytesIO(data) if isinstance(data, bytes) else str(data))
    if reader.is_encrypted:
        try:
            opened = reader.decrypt('')
        except Exception as exc:
            raise ValueError('PDF requires a password or uses unsupported encryption') from exc
        if not opened:
            raise ValueError('PDF requires a password')
    return reader

def extract_for_processing(path: Path, extension: str) -> ProcessingExtraction | Extraction:
    if extension != 'pdf':
        return extract(path, extension)
    reader = pdf_reader(path)
    def blocks():
        found = False
        for number, page in enumerate(reader.pages, 1):
            text = normalize(page.extract_text() or '')
            if text:
                found = True
                yield Block(text, page_number=number)
        if not found:
            raise ValueError('No extractable text; scanned documents require OCR')
    return ProcessingExtraction(blocks(), len(reader.pages))

def normalize(text: str) -> str:
    text = unicodedata.normalize('NFKC', text).replace('\x00', '')
    text = re.sub(r'[ \t]+', ' ', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()

def extract(data: bytes | Path, extension: str) -> Extraction:
    blocks: list[Block] = []
    if extension == 'pdf':
        reader = pdf_reader(data)
        for number, page in enumerate(reader.pages, 1):
            text = normalize(page.extract_text() or '')
            if text:
                blocks.append(Block(text, page_number=number))
        page_count = len(reader.pages)
    elif extension == 'docx':
        document = Document(BytesIO(data) if isinstance(data, bytes) else str(data)); heading = None
        for element in document.element.body:
            if element.tag.endswith('}p'):
                from docx.text.paragraph import Paragraph
                p = Paragraph(element, document)
                text = normalize(p.text)
                if p.style.name.startswith('Heading'):
                    heading = text
                if text:
                    blocks.append(Block(text, section_title=heading))
            elif element.tag.endswith('}tbl'):
                from docx.table import Table
                table = Table(element, document)
                for row in table.rows:
                    text = normalize(' | '.join(cell.text for cell in row.cells))
                    if text: blocks.append(Block(text, section_title=heading))
        page_count = None
    elif extension == 'pptx':
        deck = Presentation(BytesIO(data) if isinstance(data, bytes) else str(data))
        for number, slide in enumerate(deck.slides, 1):
            title = normalize(slide.shapes.title.text) if slide.shapes.title else None
            for shape in slide.shapes:
                if shape.has_text_frame:
                    text = normalize(shape.text)
                    if text: blocks.append(Block(text, slide_number=number, section_title=title))
                if shape.has_table:
                    for row in shape.table.rows:
                        text = normalize(' | '.join(cell.text for cell in row.cells))
                        if text: blocks.append(Block(text, slide_number=number, section_title=title))
            if slide.has_notes_slide:
                text = normalize(slide.notes_slide.notes_text_frame.text)
                if text: blocks.append(Block(text, slide_number=number, section_title=title, metadata={'speaker_notes': True}))
        page_count = len(deck.slides)
    else:
        raw = data if isinstance(data, bytes) else data.read_bytes()
        try: text = raw.decode('utf-8-sig')
        except UnicodeDecodeError: text = raw.decode('cp1252')
        heading = None
        for paragraph in re.split(r'\n\s*\n', normalize(text)):
            if paragraph.startswith('#'): heading = paragraph.splitlines()[0].lstrip('# ').strip()
            if paragraph: blocks.append(Block(paragraph, section_title=heading))
        page_count = None
    if not blocks:
        raise ValueError('No extractable text; scanned documents require OCR')
    return Extraction(blocks, page_count)

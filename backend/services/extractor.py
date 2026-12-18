from io import BytesIO

from docx import Document
from pptx import Presentation
from pypdf import PdfReader


def extract(data: bytes, extension: str) -> str:
    stream = BytesIO(data)
    if extension == ".txt":
        text = data.decode("utf-8-sig")
    elif extension == ".pdf":
        text = "\n".join(page.extract_text() or "" for page in PdfReader(stream).pages)
    elif extension == ".docx":
        text = "\n".join(p.text for p in Document(stream).paragraphs)
    elif extension == ".pptx":
        text = "\n".join(shape.text for slide in Presentation(stream).slides for shape in slide.shapes if shape.has_text_frame)
    else:
        raise ValueError("Unsupported file type")
    if not text.strip():
        raise ValueError("The document contains no extractable text. Scanned PDFs need OCR, which is not supported yet.")
    return text

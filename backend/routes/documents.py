from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, UploadFile

from config import settings
from database import all_documents, save_documents, text_path, upload_path
from schemas import DocumentInfo, TextResponse
from services.extractor import extract
from services.summarizer import summarize

router = APIRouter(prefix="/documents", tags=["documents"])
EXTENSIONS = {".pdf", ".docx", ".pptx", ".txt"}


def get_document(document_id: str) -> dict:
    document = next((item for item in all_documents() if item["id"] == document_id), None)
    if document is None:
        raise HTTPException(404, "Document not found")
    return document


@router.post("/upload", response_model=DocumentInfo)
async def upload(file: UploadFile = File(...)):
    name = Path(file.filename or "").name
    extension = Path(name).suffix.lower()
    if extension not in EXTENSIONS or not name:
        raise HTTPException(415, "Supported file types: PDF, DOCX, PPTX, TXT")
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "File exceeds the 10 MB upload limit")
    if not data:
        raise HTTPException(400, "File is empty")
    try:
        text = extract(data, extension)
    except Exception as exc:
        raise HTTPException(422, f"Could not extract text: {exc}") from exc
    document_id = str(uuid4())
    item = {"id": document_id, "name": name, "file_type": extension[1:].upper(), "size": len(data), "created_at": datetime.now(timezone.utc).isoformat()}
    upload_path(document_id, extension).write_bytes(data)
    text_path(document_id).write_text(text, encoding="utf-8")
    save_documents([*all_documents(), item])
    return item


@router.get("", response_model=list[DocumentInfo])
def list_documents():
    return all_documents()


@router.get("/{document_id}", response_model=DocumentInfo)
def document_detail(document_id: str):
    return get_document(document_id)


@router.delete("/{document_id}")
def delete_document(document_id: str):
    item = get_document(document_id)
    save_documents([doc for doc in all_documents() if doc["id"] != document_id])
    upload_path(document_id, "." + item["file_type"].lower()).unlink(missing_ok=True)
    text_path(document_id).unlink(missing_ok=True)
    return {"deleted": True}


@router.post("/{document_id}/summarize", response_model=TextResponse)
def summarize_document(document_id: str):
    get_document(document_id)
    return {"text": summarize(text_path(document_id).read_text(encoding="utf-8"))}

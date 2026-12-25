"""Validate uploads before storing them in the private bucket."""
import hashlib
import re
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from fastapi import HTTPException
from config import settings

MIME = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "txt": "text/plain", "md": "text/markdown"}

def validate_upload(name: str, data: bytes, content_type: str | None) -> tuple[str, str, str]:
    filename = re.sub(r"[^\w. -]", "_", Path(name.replace('\\', '/')).name).strip(" .")[:160]
    extension = Path(filename).suffix.lower().lstrip(".")
    if extension not in MIME or not filename:
        raise HTTPException(415, "Supported files: PDF, DOCX, PPTX, TXT, Markdown")
    if not data:
        raise HTTPException(400, "File is empty")
    if len(data) > settings.max_upload_size_mb * 1024 * 1024:
        raise HTTPException(413, "File exceeds upload limit")
    accepted_types = {MIME[extension], 'application/octet-stream'}
    if extension == 'md': accepted_types.add('text/plain')
    if content_type and content_type not in accepted_types:
        raise HTTPException(415, "File MIME type does not match extension")
    if extension == 'pdf' and not data.startswith(b'%PDF-'):
        raise HTTPException(422, "Invalid PDF signature")
    if extension in ('docx', 'pptx'):
        try:
            with ZipFile(BytesIO(data)) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or sum(e.file_size for e in entries) > 100 * 1024 * 1024:
                    raise HTTPException(422, "Office archive is too large")
                required = 'word/document.xml' if extension == 'docx' else 'ppt/presentation.xml'
                if required not in archive.namelist() or archive.testzip() is not None:
                    raise HTTPException(422, "Invalid Office document")
        except BadZipFile as exc:
            raise HTTPException(422, "Invalid Office archive") from exc
    return filename, extension, hashlib.sha256(data).hexdigest()

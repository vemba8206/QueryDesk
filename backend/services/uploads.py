"""Inspect uploaded files and hash them without loading the entire upload into RAM."""
import hashlib
import re
import unicodedata
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from fastapi import HTTPException, UploadFile

MIME = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "txt": "text/plain", "md": "text/markdown"}


def original_name(name: str) -> str:
    return re.sub(r'[\x00-\x1f\x7f]', '_', Path(name.replace('\\', '/')).name).strip() or 'document'


def spool_upload(file: UploadFile, destination: Path) -> None:
    file.file.seek(0)
    with destination.open('wb') as output:
        while data := file.file.read(1024 * 1024):
            output.write(data)


def validate_upload(name: str, source: bytes | Path, content_type: str | None) -> tuple[str, str, str]:
    original = original_name(name)
    extension = Path(original).suffix.lower().lstrip('.')
    if extension not in MIME:
        raise HTTPException(415, 'Supported files: PDF, DOCX, PPTX, TXT, Markdown')
    stem = unicodedata.normalize('NFKD', Path(original).stem).encode('ascii', 'ignore').decode()
    stem = re.sub(r'[^A-Za-z0-9._ -]', '_', stem).strip(' .')[:140] or 'document'
    safe_name = f'{stem}.{extension}'
    media_type = (content_type or '').split(';', 1)[0].lower()
    accepted = {MIME[extension], 'application/octet-stream'}
    if extension in ('docx', 'pptx'): accepted.add('application/zip')
    if extension == 'md': accepted.update({'text/plain', 'text/x-markdown'})
    if media_type and media_type not in accepted:
        raise HTTPException(415, 'File MIME type does not match extension')

    if isinstance(source, bytes):
        from io import BytesIO
        stream = BytesIO(source)
        size = len(source)
        archive_source = BytesIO(source)
    else:
        stream = source.open('rb')
        size = source.stat().st_size
        archive_source = source
    if not size:
        stream.close()
        raise HTTPException(400, 'File is empty')
    digest = hashlib.sha256()
    with stream:
        header = stream.read(5)
        if extension == 'pdf' and header != b'%PDF-':
            raise HTTPException(422, 'Invalid PDF signature')
        digest.update(header)
        while data := stream.read(1024 * 1024):
            digest.update(data)

    if extension in ('docx', 'pptx'):
        try:
            with ZipFile(archive_source) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or any(
                    entry.file_size > max(entry.compress_size, 1) * 1000 for entry in entries
                ):
                    raise HTTPException(422, 'Office archive has unsafe expansion')
                required = 'word/document.xml' if extension == 'docx' else 'ppt/presentation.xml'
                if required not in archive.namelist() or archive.testzip() is not None:
                    raise HTTPException(422, 'Invalid Office document')
        except (BadZipFile, EOFError) as exc:
            raise HTTPException(422, 'Invalid Office archive') from exc
    return safe_name, extension, digest.hexdigest()

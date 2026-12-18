"""Small local JSON store for phase 1; replace with database access later."""

import json
from pathlib import Path
from threading import Lock

from config import settings

_lock = Lock()


def _paths() -> tuple[Path, Path]:
    root = settings.data_dir
    root.mkdir(parents=True, exist_ok=True)
    (root / "uploads").mkdir(exist_ok=True)
    (root / "texts").mkdir(exist_ok=True)
    return root, root / "documents.json"


def all_documents() -> list[dict]:
    _, path = _paths()
    with _lock:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def save_documents(documents: list[dict]) -> None:
    _, path = _paths()
    with _lock:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(documents, indent=2), encoding="utf-8")
        temporary.replace(path)


def text_path(document_id: str) -> Path:
    root, _ = _paths()
    return root / "texts" / f"{document_id}.txt"


def upload_path(document_id: str, extension: str) -> Path:
    root, _ = _paths()
    return root / "uploads" / f"{document_id}{extension}"

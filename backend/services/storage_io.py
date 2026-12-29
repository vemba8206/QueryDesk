"""Stream private Storage originals to temporary files for document processing."""
from pathlib import Path
from urllib.parse import quote
import httpx
from config import settings


def iter_download(object_path: str):
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise RuntimeError('Supabase Storage is not configured')
    bucket = quote(settings.supabase_storage_bucket, safe='')
    path = quote(object_path, safe='/')
    url = f"{settings.supabase_url.rstrip('/')}/storage/v1/object/authenticated/{bucket}/{path}"
    headers = {'apikey': settings.supabase_service_role_key,
               'Authorization': f'Bearer {settings.supabase_service_role_key}'}
    timeout = httpx.Timeout(connect=10, read=90, write=30, pool=10)
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        with client.stream('GET', url, headers=headers) as response:
            response.raise_for_status()
            yield from response.iter_bytes(1024 * 1024)


def download_to_file(object_path: str, destination: Path) -> None:
    with destination.open('wb') as output:
        for part in iter_download(object_path):
            output.write(part)

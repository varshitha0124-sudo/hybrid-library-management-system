"""Local filesystem storage with optional Supabase Storage backend."""
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
import json
import os

class StorageError(RuntimeError):
    pass

def configured():
    return all(os.getenv(name, "").strip() for name in (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_STORAGE_BUCKET",
    ))

def _headers(content_type=None):
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    headers = {"Authorization": f"Bearer {key}", "apikey": key}
    if content_type:
        headers["Content-Type"] = content_type
    return headers

def _object_url(path):
    bucket = quote(os.environ["SUPABASE_STORAGE_BUCKET"], safe="")
    return f"{os.environ['SUPABASE_URL'].rstrip('/')}/storage/v1/object/{bucket}/{quote(path, safe='/')}"

def upload_file(path: Path, object_name: str, content_type: str):
    if not configured():
        return
    try:
        request = Request(_object_url(object_name), data=path.read_bytes(), headers={**_headers(content_type), "x-upsert": "true"}, method="POST")
        with urlopen(request, timeout=30) as response:
            if response.status >= 300:
                raise StorageError(f"Storage upload returned HTTP {response.status}.")
    except StorageError:
        raise
    except Exception as error:
        raise StorageError("The external storage service could not be reached.") from error

def signed_url(object_name: str, expires_in=3600):
    bucket = quote(os.environ["SUPABASE_STORAGE_BUCKET"], safe="")
    base = os.environ["SUPABASE_URL"].rstrip("/")
    url = f"{base}/storage/v1/object/sign/{bucket}/{quote(object_name, safe='/')}"
    try:
        request = Request(url, data=json.dumps({"expiresIn": expires_in}).encode(), headers=_headers("application/json"), method="POST")
        with urlopen(request, timeout=15) as response:
            signed = json.loads(response.read().decode()).get("signedURL")
        if not signed:
            raise StorageError("Storage returned no signed URL.")
        return signed if signed.startswith("http") else f"{base}{signed}"
    except StorageError:
        raise
    except Exception as error:
        raise StorageError("The external storage service could not create a download URL.") from error

def download_bytes(object_name: str):
    try:
        with urlopen(Request(_object_url(object_name), headers=_headers()), timeout=30) as response:
            return response.read()
    except Exception as error:
        raise StorageError("The external storage file could not be read.") from error

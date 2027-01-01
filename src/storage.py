"""Local filesystem storage with optional Supabase Storage backend."""
from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
import json
import os

class StorageError(RuntimeError):
    pass


SUPABASE_CONFIG_KEYS = (
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "SUPABASE_STORAGE_BUCKET",
)


def _config_values():
    return {
        key: os.getenv(key, "").strip()
        for key in SUPABASE_CONFIG_KEYS
    }


def configuration_error():
    """Return a safe configuration error, or None when storage is usable."""
    config = _config_values()
    missing = [key for key, value in config.items() if not value]
    if missing:
        return "Missing required Supabase Storage variable(s): " + ", ".join(missing)

    parsed_url = urlparse(config["SUPABASE_URL"])
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        return "SUPABASE_URL must be an absolute HTTP(S) URL."
    if any(character.isspace() for character in config["SUPABASE_STORAGE_BUCKET"]):
        return "SUPABASE_STORAGE_BUCKET must not contain whitespace."
    if "/" in config["SUPABASE_STORAGE_BUCKET"] or "\\" in config["SUPABASE_STORAGE_BUCKET"]:
        return "SUPABASE_STORAGE_BUCKET must be a bucket name, not a path."
    return None


def configured():
    return configuration_error() is None

def _headers(content_type=None):
    key = _config_values()["SUPABASE_SERVICE_ROLE_KEY"]
    headers = {"Authorization": f"Bearer {key}", "apikey": key}
    if content_type:
        headers["Content-Type"] = content_type
    return headers

def _object_url(path):
    config = _config_values()
    bucket = quote(config["SUPABASE_STORAGE_BUCKET"], safe="")
    return f"{config['SUPABASE_URL'].rstrip('/')}/storage/v1/object/{bucket}/{quote(path, safe='/')}"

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
    config = _config_values()
    bucket = quote(config["SUPABASE_STORAGE_BUCKET"], safe="")
    base = config["SUPABASE_URL"].rstrip("/")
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

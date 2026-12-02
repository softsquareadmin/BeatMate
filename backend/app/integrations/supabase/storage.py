import base64
import time
from urllib.parse import quote, urljoin, urlparse

import httpx

from backend.app.core.errors import AppError
from backend.app.core.settings import get_settings

CHUNK = 6 * 1024 * 1024


class Storage:
    """Server-only Storage REST + TUS; service credentials never reach Streamlit."""

    def __init__(self, settings=None, client=None):
        self.settings = settings or get_settings()
        if not self.settings.supabase_url or not self.settings.supabase_service_role_key:
            raise AppError(
                "Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in the backend environment.",
                503,
                "storage_not_configured",
            )
        self.base = self.settings.supabase_url.rstrip("/") + "/storage/v1"
        self.client = client or httpx.Client(timeout=120)
        self.headers = {
            "Authorization": f"Bearer {self.settings.supabase_service_role_key}",
            "apikey": self.settings.supabase_service_role_key,
        }

    def close(self):
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def request(self, method, url, **kwargs):
        try:
            response = self.client.request(method, url, **kwargs)
        except httpx.HTTPError as error:
            raise AppError(
                "Supabase Storage is unreachable. Check backend connection settings.",
                503,
                "storage_unavailable",
            ) from error
        if response.is_error:
            raise AppError(
                f"Supabase Storage rejected the request (HTTP {response.status_code}). Check bucket limits and backend credentials.",
                503,
                "storage_error",
            )
        return response

    def effective_limit(self, bucket):
        data = self.request(
            "GET", f"{self.base}/bucket/{quote(bucket, safe='')}", headers=self.headers
        ).json()
        if data.get("public"):
            raise AppError("BeatMate requires a private storage bucket.", 503)
        project_limit = data.get("file_size_limit")
        app_limit = self.settings.max_upload_size_mb * 1024 * 1024
        return min(app_limit, int(project_limit)) if project_limit else app_limit

    def upload(self, bucket, path, stream, size, mime):
        if size > self.effective_limit(bucket):
            raise AppError("Recording exceeds the configured storage bucket limit")
        if size > CHUNK:
            self._resumable(bucket, path, stream, size, mime)
        else:
            stream.seek(0)
            self.request(
                "POST",
                f"{self.base}/object/{quote(bucket)}/{quote(path, safe='/')}",
                headers={**self.headers, "Content-Type": mime, "x-upsert": "false"},
                content=stream.read(),
            )

    def _resumable(self, bucket, path, stream, size, mime):
        metadata = {"bucketName": bucket, "objectName": path, "contentType": mime, "cacheControl": "3600"}
        encoded = ",".join(
            f"{key} {base64.b64encode(value.encode()).decode()}" for key, value in metadata.items()
        )
        tus_headers = {**self.headers, "Tus-Resumable": "1.0.0"}
        response = self.request(
            "POST",
            f"{self.base}/upload/resumable",
            headers={
                **tus_headers,
                "Upload-Length": str(size),
                "Upload-Metadata": encoded,
                "x-upsert": "false",
            },
        )
        location = urljoin(self.base + "/", response.headers["location"])
        # Never forward privileged headers to an untrusted Location response.
        allowed_host = urlparse(self.settings.supabase_url).hostname
        location_host = urlparse(location).hostname
        if location_host not in {
            allowed_host,
            (allowed_host or "").replace(".supabase.co", ".storage.supabase.co"),
        }:
            raise AppError("Storage returned an unexpected resumable upload host", 503)
        offset = 0
        failures = 0
        while offset < size:
            stream.seek(offset)
            chunk = stream.read(min(CHUNK, size - offset))
            try:
                result = self.client.patch(
                    location,
                    headers={
                        **tus_headers,
                        "Upload-Offset": str(offset),
                        "Content-Type": "application/offset+octet-stream",
                    },
                    content=chunk,
                )
                result.raise_for_status()
                next_offset = int(result.headers["upload-offset"])
                if next_offset <= offset or next_offset > size:
                    raise AppError("Storage returned an invalid upload offset", 503)
                offset = next_offset
                failures = 0
            except (httpx.HTTPError, KeyError, ValueError) as error:
                failures += 1
                if failures > 3:
                    raise AppError("Resumable storage upload failed after three retries", 503) from error
                time.sleep(min(failures, 3))
                result = self.request("HEAD", location, headers=tus_headers)
                offset = int(result.headers["upload-offset"])

    def download(self, bucket, path):
        return self.request(
            "GET", f"{self.base}/object/{quote(bucket)}/{quote(path, safe='/')}", headers=self.headers
        ).content

    def signed_url(self, bucket, path):
        result = self.request(
            "POST",
            f"{self.base}/object/sign/{quote(bucket)}/{quote(path, safe='/')}",
            headers=self.headers,
            json={"expiresIn": self.settings.signed_url_expiry_seconds},
        ).json()
        signed = result.get("signedURL") or result.get("signedUrl")
        if not signed:
            raise AppError("Storage did not return a signed playback URL", 503)
        return (
            self.base + signed
            if signed.startswith("/object/")
            else urljoin(self.settings.supabase_url, signed)
        )

    def delete(self, bucket, paths):
        if paths:
            self.request(
                "DELETE",
                f"{self.base}/object/{quote(bucket)}",
                headers=self.headers,
                json={"prefixes": paths},
            )

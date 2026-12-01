"""Storage abstraction for product images: local filesystem or S3-compatible (R2, Supabase, AWS)."""
import os
import secrets
from abc import ABC, abstractmethod
from pathlib import Path
from urllib.parse import urljoin

from flask import current_app


class StorageBackend(ABC):
    """Abstract base class for storage backends."""

    @abstractmethod
    def save(self, file_stream, filename: str, content_type: str) -> str:
        """Save file and return public URL."""
        pass

    @abstractmethod
    def delete(self, url: str) -> bool:
        """Delete file by URL. Return True if deleted."""
        pass

    @abstractmethod
    def exists(self, url: str) -> bool:
        """Check if file exists."""
        pass


class LocalStorage(StorageBackend):
    """Local filesystem storage (current behavior)."""

    def __init__(self, upload_dir: str, base_url: str = "/uploads"):
        self.upload_dir = Path(upload_dir)
        self.base_url = base_url
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def save(self, file_stream, filename: str, content_type: str) -> str:
        file_path = self.upload_dir / filename
        file_stream.seek(0)
        file_path.write_bytes(file_stream.read())
        return f"{self.base_url}/{filename}"

    def delete(self, url: str) -> bool:
        if not url.startswith(self.base_url):
            return False
        filename = url[len(self.base_url) + 1:]
        file_path = self.upload_dir / filename
        if file_path.exists():
            file_path.unlink()
            return True
        return False

    def exists(self, url: str) -> bool:
        if not url.startswith(self.base_url):
            return False
        filename = url[len(self.base_url) + 1:]
        return (self.upload_dir / filename).exists()


class S3Storage(StorageBackend):
    """S3-compatible storage (Cloudflare R2, Supabase Storage, AWS S3)."""

    def __init__(self, endpoint_url: str, access_key: str, secret_key: str, bucket: str,
                 region: str = "auto", public_base_url: str = None, acl: str = ""):
        self.endpoint_url = (endpoint_url or "").rstrip("/")
        self.bucket = bucket
        self.public_base_url = (public_base_url or f"{self.endpoint_url}/{bucket}").rstrip("/")
        self.acl = acl or ""
        self._client = None
        self._init_client(access_key, secret_key, region)

    def _init_client(self, access_key: str, secret_key: str, region: str):
        try:
            import boto3
            from botocore.config import Config
            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                region_name=region,
                config=Config(signature_version="s3v4"),
            )
        except ImportError:
            raise RuntimeError("boto3 is required for S3 storage. Install with: pip install boto3")

    def save(self, file_stream, filename: str, content_type: str) -> str:
        file_stream.seek(0)
        params = {
            "Bucket": self.bucket,
            "Key": filename,
            "Body": file_stream.read(),
            "ContentType": content_type,
        }
        if self.acl:
            params["ACL"] = self.acl
        self._client.put_object(**params)
        return f"{self.public_base_url}/{filename}"

    def _extract_key(self, url: str):
        prefix = self.public_base_url + "/"
        if url and url.startswith(prefix):
            return url[len(prefix):]
        return None

    def delete(self, url: str) -> bool:
        try:
            key = self._extract_key(url)
            if not key:
                return False
            self._client.delete_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def exists(self, url: str) -> bool:
        try:
            key = self._extract_key(url)
            if not key:
                return False
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False


def get_storage_backend() -> StorageBackend:
    """Get configured storage backend from app config."""
    storage_type = current_app.config.get("STORAGE_TYPE", "local").lower()

    if storage_type == "s3":
        return S3Storage(
            endpoint_url=current_app.config["S3_ENDPOINT_URL"],
            access_key=current_app.config["S3_ACCESS_KEY"],
            secret_key=current_app.config["S3_SECRET_KEY"],
            bucket=current_app.config["S3_BUCKET"],
            region=current_app.config.get("S3_REGION", "auto"),
            public_base_url=current_app.config.get("S3_PUBLIC_URL"),
            acl=current_app.config.get("S3_ACL", ""),
        )
    return LocalStorage(
        upload_dir=current_app.config["UPLOAD_DIR"],
        base_url="/uploads",
    )


def save_product_image(file) -> str:
    """Save product image using configured backend. Returns public URL."""
    if not file or not file.filename:
        return None
    
    # Validate file type by magic bytes
    head = file.stream.read(16)
    file.stream.seek(0)
    if head.startswith(b"\xff\xd8\xff"):
        ext = ".jpg"
        content_type = "image/jpeg"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = ".png"
        content_type = "image/png"
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        ext = ".webp"
        content_type = "image/webp"
    else:
        raise ValueError("Image must be a JPG, PNG or WEBP file.")
    
    # Check file size (6 MB limit)
    file.stream.seek(0, 2)  # Seek to end
    size = file.stream.tell()
    file.stream.seek(0)
    max_size = current_app.config.get("MAX_CONTENT_LENGTH", 6 * 1024 * 1024)
    if size > max_size:
        raise ValueError(f"File too large (max {max_size // (1024*1024)} MB).")
    
    filename = secrets.token_hex(10) + ext
    backend = get_storage_backend()
    return backend.save(file.stream, filename, content_type)


def remove_product_image(image_url: str, db) -> None:
    """Delete an uploaded image file when no product uses it anymore."""
    if not image_url or not image_url.startswith(("/uploads/", "http")):
        return
    
    # Check if any product still uses this image
    if db.execute("SELECT 1 FROM products WHERE image = ?", (image_url,)).fetchone():
        return
    
    backend = get_storage_backend()
    backend.delete(image_url)
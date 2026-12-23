from pathlib import Path
from typing import BinaryIO

from app.core.exceptions import NotFoundError, PayloadTooLargeError, ValidationAppError


class LocalDiskStorage:
    """Safe local filesystem storage with path-traversal protection."""

    name = "local"

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, key: str) -> Path:
        if not key or ".." in key or key.startswith(("/", "\\")):
            raise ValidationAppError("Invalid storage key.")
        candidate = (self.base_dir / key).resolve()
        try:
            candidate.relative_to(self.base_dir)
        except ValueError as exc:
            raise ValidationAppError("Invalid storage path.") from exc
        return candidate

    def save_bytes(self, key: str, data: bytes, content_type: str = "application/pdf") -> int:
        path = self._safe_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return len(data)

    def save_stream(
        self,
        key: str,
        stream: BinaryIO,
        max_bytes: int,
        content_type: str = "application/pdf",
    ) -> int:
        path = self._safe_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        try:
            with path.open("wb") as target:
                while chunk := stream.read(1024 * 1024):
                    total += len(chunk)
                    if total > max_bytes:
                        raise PayloadTooLargeError(
                            f"PDF exceeds {max_bytes // (1024 * 1024)} MB limit."
                        )
                    target.write(chunk)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return total

    def read_bytes(self, key: str) -> bytes:
        path = self._safe_path(key)
        if not path.exists():
            raise NotFoundError("Stored document file was not found.")
        return path.read_bytes()

    def resolve_path(self, key: str) -> str:
        path = self._safe_path(key)
        if not path.exists():
            raise NotFoundError("Stored document file was not found.")
        return str(path)

    def exists(self, key: str) -> bool:
        return self._safe_path(key).exists()

    def delete(self, key: str) -> None:
        self._safe_path(key).unlink(missing_ok=True)

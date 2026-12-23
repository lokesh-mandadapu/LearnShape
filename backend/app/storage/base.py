from typing import BinaryIO, Protocol


class StorageBackend(Protocol):
    """Abstract storage interface for uploaded learning documents."""

    name: str

    def save_bytes(self, key: str, data: bytes, content_type: str = "application/pdf") -> int:
        ...

    def save_stream(self, key: str, stream: BinaryIO, max_bytes: int, content_type: str = "application/pdf") -> int:
        ...

    def read_bytes(self, key: str) -> bytes:
        ...

    def resolve_path(self, key: str) -> str:
        ...

    def exists(self, key: str) -> bool:
        ...

    def delete(self, key: str) -> None:
        ...

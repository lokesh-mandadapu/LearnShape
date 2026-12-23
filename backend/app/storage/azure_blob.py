from typing import BinaryIO

from app.core.exceptions import AppError


class AzureBlobStorage:
    """Placeholder adapter for future Azure Blob Storage integration."""

    name = "azure"

    def __init__(self, connection_string: str, container: str) -> None:
        if not connection_string:
            raise ValueError("AZURE_STORAGE_CONNECTION_STRING is required when STORAGE_BACKEND=azure.")
        self.connection_string = connection_string
        self.container = container

    def _not_enabled(self) -> None:
        raise AppError(
            "Azure Blob Storage adapter is not installed/enabled in this deployment.",
            code="STORAGE_BACKEND_UNAVAILABLE",
            status_code=501,
        )

    def save_bytes(self, key: str, data: bytes, content_type: str = "application/pdf") -> int:
        self._not_enabled()
        return 0

    def save_stream(
        self,
        key: str,
        stream: BinaryIO,
        max_bytes: int,
        content_type: str = "application/pdf",
    ) -> int:
        self._not_enabled()
        return 0

    def read_bytes(self, key: str) -> bytes:
        self._not_enabled()
        return b""

    def resolve_path(self, key: str) -> str:
        self._not_enabled()
        return ""

    def exists(self, key: str) -> bool:
        self._not_enabled()
        return False

    def delete(self, key: str) -> None:
        self._not_enabled()

from functools import lru_cache

from app.core.config import Settings, get_settings
from app.storage.azure_blob import AzureBlobStorage
from app.storage.base import StorageBackend
from app.storage.local import LocalDiskStorage


def build_storage_backend(settings: Settings) -> StorageBackend:
    if settings.storage_backend == "azure":
        return AzureBlobStorage(
            connection_string=settings.azure_storage_connection_string,
            container=settings.azure_storage_container,
        )
    return LocalDiskStorage(base_dir=settings.resolved_storage_dir)


@lru_cache(maxsize=1)
def get_storage_backend() -> StorageBackend:
    return build_storage_backend(get_settings())

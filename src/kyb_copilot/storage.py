"""Document storage. Local disk for now; an S3 implementation can replace it later.

Files are content-addressed: stored under their SHA-256 hash, so an identical
document is only ever written once, and a stored file can be checked for corruption.
"""

import asyncio
from pathlib import Path
from typing import Protocol

EXTENSIONS = {"application/pdf": "pdf", "application/xhtml+xml": "xhtml"}


class DocumentStore(Protocol):
    async def save(self, company_number: str, sha256: str, content_type: str, data: bytes) -> str:
        """Store bytes; return the storage path to record in the database."""
        ...

    async def read(self, storage_path: str) -> bytes: ...


class LocalDocumentStore:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def _full_path(self, storage_path: str) -> Path:
        path = (self._root / storage_path).resolve()
        if not path.is_relative_to(self._root):  # e.g. "../../etc/passwd"
            raise ValueError(f"Path escapes the document store: {storage_path!r}")
        return path

    async def save(self, company_number: str, sha256: str, content_type: str, data: bytes) -> str:
        storage_path = f"{company_number}/{sha256}.{EXTENSIONS.get(content_type, 'bin')}"
        path = self._full_path(storage_path)

        def _write() -> None:
            if path.exists():
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".part")
            tmp.write_bytes(data)
            tmp.replace(path)  # atomic rename: readers never see a half-written file

        await asyncio.to_thread(_write)
        return storage_path

    async def read(self, storage_path: str) -> bytes:
        return await asyncio.to_thread(self._full_path(storage_path).read_bytes)

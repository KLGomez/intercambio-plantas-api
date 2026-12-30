"""Private storage for local development. Only the API can serve these files."""

from io import BytesIO
from pathlib import Path
from typing import Protocol
from uuid import UUID

from fastapi import HTTPException


class Photos(Protocol):
    def thumbnail(self, key: str) -> bytes: ...
    def save(self, key: str, data: bytes) -> None: ...
    def read(self, key: str) -> bytes: ...
    def remove(self, key: str) -> None: ...


class LocalPhotos:
    def __init__(self, folder: Path):
        self.folder = folder

    def path(self, key: str):
        return self.folder / (UUID(key).hex + ".webp")

    def save(self, key: str, data: bytes) -> None:
        try:
            from PIL import Image
        except ImportError as exc:
            raise HTTPException(
                503, "Falta instalar Pillow para procesar las fotos"
            ) from exc
        try:
            with Image.open(BytesIO(data), formats=["WEBP"]) as image:
                if max(image.size) > 4096 or image.is_animated:
                    raise ValueError
                image.thumbnail((1600, 1600))
                clean = image.convert("RGB")
                clean.info.clear()
                output = BytesIO()
                clean.save(output, "WEBP", quality=82)
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            raise HTTPException(422, "WebP inválido o demasiado grande") from exc
        self.folder.mkdir(exist_ok=True, parents=True)
        with self.path(key).open("xb") as file:
            file.write(output.getvalue())

    def read(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def thumbnail(self, key: str) -> bytes:
        from PIL import Image

        with Image.open(self.path(key), formats=["WEBP"]) as image:
            image.thumbnail((320, 320))
            output = BytesIO()
            image.save(output, "WEBP", quality=75)
            return output.getvalue()

    def remove(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)

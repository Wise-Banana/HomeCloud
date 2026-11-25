from pathlib import Path


def write_original(data: bytes, hash: str, ext: str, storage_path: Path) -> str:
    originals_dir = storage_path / "originals"
    originals_dir.mkdir(parents=True, exist_ok=True)
    dest = originals_dir / f"{hash}{ext}"
    dest.write_bytes(data)
    return f"originals/{hash}{ext}"


def write_thumbnail(img_bytes: bytes, hash: str, storage_path: Path) -> str:
    thumbnails_dir = storage_path / "thumbnails"
    thumbnails_dir.mkdir(parents=True, exist_ok=True)
    dest = thumbnails_dir / f"{hash}.jpg"
    dest.write_bytes(img_bytes)
    return f"thumbnails/{hash}.jpg"


def read_file(relative_path: str, storage_path: Path) -> Path:
    return storage_path / relative_path

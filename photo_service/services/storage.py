from pathlib import Path


def write_original(data: bytes, hash: str, ext: str, storage_path: Path) -> str:
    originals_dir = storage_path / "originals"
    originals_dir.mkdir(parents=True, exist_ok=True)
    dest = originals_dir / f"{hash}{ext}"
    dest.write_bytes(data)
    return f"originals/{hash}{ext}"


def read_file(relative_path: str, storage_path: Path) -> Path:
    return storage_path / relative_path

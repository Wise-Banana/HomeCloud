from pathlib import Path


def process_photo(hash: str, db_session, storage_path: Path) -> None:
    db_session.close()

from datetime import datetime, timezone
from pathlib import Path
from typing import List

from fastapi import APIRouter, BackgroundTasks, Depends, File, UploadFile
from sqlalchemy.orm import Session

from photo_service import config
from photo_service import database
from photo_service.database import get_db, photos
from photo_service.services.hasher import sha256_bytes
from photo_service.services.processor import process_photo
from photo_service.services.storage import write_original

router = APIRouter()


@router.post("/upload")
async def upload_photo(
    files: List[UploadFile] = File(...),
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db),
):
    results = []
    stored_count = 0
    error_count = 0

    for file in files:
        mime_type = file.content_type or ""

        # Validate MIME type — collect error and continue
        if not (mime_type.startswith("image/") or mime_type.startswith("video/")):
            results.append(
                {
                    "filename": file.filename,
                    "error": f"Unsupported file type: {mime_type}",
                }
            )
            error_count += 1
            continue

        # Read bytes and compute hash
        data = await file.read()
        hash_val = sha256_bytes(data)

        # Duplicate check by hash
        row = db.execute(photos.select().where(photos.c.hash == hash_val)).fetchone()
        if row is not None:
            results.append({"filename": file.filename, "hash": hash_val, "stored": False})
            continue

        # For videos: also deduplicate by filename (re-encoding produces different hashes)
        if mime_type.startswith("video/"):
            fname = file.filename or ""
            existing = db.execute(
                photos.select().where(photos.c.original_filename == fname)
            ).fetchone()
            if existing is not None:
                results.append({"filename": file.filename, "hash": hash_val, "stored": False})
                continue

        # Determine lowercased extension
        original_name = file.filename or ""
        name_lower = original_name.lower()
        dot_idx = name_lower.rfind(".")
        ext = name_lower[dot_idx:] if dot_idx != -1 else ""

        # Write to disk — collect error and continue on failure
        try:
            write_original(data, hash_val, ext, Path(config.STORAGE_PATH))
        except Exception as exc:
            results.append({"filename": file.filename, "error": str(exc)})
            error_count += 1
            continue

        # Insert DB row; taken_at is NULL — Story 3 fills it from EXIF
        db.execute(
            photos.insert().values(
                hash=hash_val,
                original_filename=original_name,
                mime_type=mime_type,
                file_size=len(data),
                uploaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
                taken_at=None,
                status="pending",
            )
        )
        db.commit()

        # Enqueue post-processing; fresh session — never the request session
        background_tasks.add_task(
            process_photo,
            hash_val,
            database.SessionLocal(),
            Path(config.STORAGE_PATH),
        )

        results.append({"filename": file.filename, "hash": hash_val, "stored": True})
        stored_count += 1

    return {
        "processed": len(results),
        "stored": stored_count,
        "errors": error_count,
        "results": results,
    }

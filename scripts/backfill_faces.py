"""
One-time script: scan existing photos for faces.

Skips photos that have already been scanned (idempotent).
Only processes images (not videos).

Usage:
    source .venv/bin/activate
    python scripts/backfill_faces.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

try:
    from photo_service.services.face_processor import scan_faces_for_photo, _HAS_FACE_RECOGNITION
except ImportError as e:
    print(f"ERROR: could not import face_processor: {e}")
    sys.exit(1)

if not _HAS_FACE_RECOGNITION:
    print("ERROR: face_recognition is not installed.")
    print("Run: sudo apt install cmake build-essential && pip install face-recognition==1.3.0")
    sys.exit(1)

import photo_service.config as config
from sqlalchemy import select
from photo_service.database import engine, photos, face_embeddings, create_tables, SessionLocal

create_tables()

session = SessionLocal()

already_scanned = {
    row.photo_hash
    for row in session.execute(select(face_embeddings.c.photo_hash).distinct()).fetchall()
}

candidates = session.execute(
    select(photos)
    .where(
        photos.c.status == "ready",
        photos.c.mime_type.like("image/%"),
    )
    .order_by(photos.c.uploaded_at)
).fetchall()

to_scan = [r for r in candidates if r.hash not in already_scanned]

if not to_scan:
    print("Nothing to scan — all images already processed.")
    session.close()
    sys.exit(0)

print(f"Scanning {len(to_scan)} image(s) for faces (skipping {len(already_scanned)} already scanned)…")
print("This may take 1–3 seconds per photo.\n")

for i, row in enumerate(to_scan, 1):
    name_lower = (row.original_filename or "").lower()
    dot = name_lower.rfind(".")
    ext = name_lower[dot:] if dot != -1 else ""
    original = Path(config.STORAGE_PATH) / "originals" / f"{row.hash}{ext}"

    if not original.exists():
        print(f"  [{i}/{len(to_scan)}] {row.hash[:12]}… SKIP (file not found: {original})")
        continue

    scan_faces_for_photo(row.hash, original, session)

    face_count = len(session.execute(
        select(face_embeddings).where(face_embeddings.c.photo_hash == row.hash)
    ).fetchall())
    label = f"{face_count} face(s)" if face_count else "no faces"
    print(f"  [{i}/{len(to_scan)}] {row.hash[:12]}… {label}")

session.close()
print("\nDone.")

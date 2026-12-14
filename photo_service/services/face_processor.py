"""Local facial recognition service (dlib HOG model — fully offline).

Requires the `face_recognition` package (pulls in dlib; cmake must be
installed: ``sudo apt install cmake``).  When the package is absent the
module degrades silently: all public functions return empty results /
None without raising.
"""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    import face_recognition
    import numpy as np
    _HAS_FACE_RECOGNITION = True
except (ImportError, SystemExit):
    face_recognition = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]
    _HAS_FACE_RECOGNITION = False
    logger.warning(
        "face_recognition not installed; facial recognition will be skipped. "
        "Install it with: pip install face-recognition==1.3.0"
    )


# ---------------------------------------------------------------------------
# Detection helpers
# ---------------------------------------------------------------------------

def detect_faces(image_path: Path) -> list:
    """Return [{embedding: list[float], bbox: dict}, ...] for every face found.

    Returns an empty list when face_recognition is unavailable, the image
    cannot be opened, or no faces are detected.
    """
    if not _HAS_FACE_RECOGNITION:
        return []
    try:
        image = face_recognition.load_image_file(str(image_path))
        locations = face_recognition.face_locations(image, model="hog")
        encodings = face_recognition.face_encodings(image, locations)
        return [
            {
                "embedding": enc.tolist(),
                "bbox": {"top": t, "right": r, "bottom": b, "left": l},
            }
            for enc, (t, r, b, l) in zip(encodings, locations)
        ]
    except Exception:
        logger.debug("detect_faces failed for %s", image_path, exc_info=True)
        return []


def find_matching_person(embedding: list, persons_data: list, tolerance: float = 0.55):
    """Return the person_id of the closest match, or None if no match is below tolerance.

    ``persons_data`` is a list of dicts with keys ``id`` (int) and
    ``embedding`` (JSON string of 128 floats).  Tolerance 0.55 is slightly
    stricter than face_recognition's default 0.6 to reduce false positives in
    a personal library.
    """
    if not _HAS_FACE_RECOGNITION or not persons_data:
        return None
    known = np.array([json.loads(p["embedding"]) for p in persons_data])
    distances = face_recognition.face_distance(known, np.array(embedding))
    best = int(np.argmin(distances))
    return persons_data[best]["id"] if distances[best] <= tolerance else None


# ---------------------------------------------------------------------------
# Tag helper (internal — avoids HTTP round-trip)
# ---------------------------------------------------------------------------

def _apply_person_tag(photo_hash: str, tag_name: str, db_session) -> None:
    """Create the tag if it does not exist and attach it to the photo."""
    from photo_service.database import tags, photo_tags  # local import avoids circular

    tag_row = db_session.execute(tags.select().where(tags.c.name == tag_name)).fetchone()
    if tag_row is None:
        result = db_session.execute(tags.insert().values(name=tag_name))
        tag_id = result.inserted_primary_key[0]
    else:
        tag_id = tag_row.id

    existing = db_session.execute(
        photo_tags.select().where(
            photo_tags.c.photo_hash == photo_hash,
            photo_tags.c.tag_id == tag_id,
        )
    ).fetchone()
    if existing is None:
        db_session.execute(
            photo_tags.insert().values(photo_hash=photo_hash, tag_id=tag_id)
        )


# ---------------------------------------------------------------------------
# Full scan flow
# ---------------------------------------------------------------------------

def scan_faces_for_photo(photo_hash: str, original_path: Path, db_session) -> None:
    """Detect faces in *original_path*, cluster them into persons, store results.

    - Skips silently when face_recognition is not installed.
    - Skips if this photo has already been scanned (idempotent).
    - Never raises — all failures are logged and swallowed.
    - Commits its own data; does not affect the caller's pending transaction.
    """
    if not _HAS_FACE_RECOGNITION:
        return

    from photo_service.database import face_embeddings, persons  # local import
    from sqlalchemy import select

    try:
        # Idempotency guard: skip if already scanned
        existing = db_session.execute(
            face_embeddings.select().where(face_embeddings.c.photo_hash == photo_hash)
        ).fetchall()
        if existing:
            return

        detected = detect_faces(original_path)
        if not detected:
            return

        # Build matching data: one representative embedding per existing person
        all_person_rows = db_session.execute(select(persons)).fetchall()
        persons_data = []
        for p_row in all_person_rows:
            emb_row = db_session.execute(
                face_embeddings.select()
                .where(face_embeddings.c.person_id == p_row.id)
                .limit(1)
            ).fetchone()
            if emb_row:
                persons_data.append(
                    {"id": p_row.id, "name": p_row.name, "embedding": emb_row.embedding}
                )

        for face in detected:
            embedding_list = face["embedding"]
            bbox = face["bbox"]

            matched_person_id = find_matching_person(embedding_list, persons_data)
            matched_person_name = None

            if matched_person_id is None:
                # No close match — create a new unnamed person
                result = db_session.execute(
                    persons.insert().values(name=None, created_at=datetime.now(timezone.utc))
                )
                matched_person_id = result.inserted_primary_key[0]
                # Register for subsequent faces in this same photo
                persons_data.append(
                    {
                        "id": matched_person_id,
                        "name": None,
                        "embedding": json.dumps(embedding_list),
                    }
                )
            else:
                for pd in persons_data:
                    if pd["id"] == matched_person_id:
                        matched_person_name = pd.get("name")
                        break

            db_session.execute(
                face_embeddings.insert().values(
                    photo_hash=photo_hash,
                    embedding=json.dumps(embedding_list),
                    bbox_top=bbox["top"],
                    bbox_right=bbox["right"],
                    bbox_bottom=bbox["bottom"],
                    bbox_left=bbox["left"],
                    person_id=matched_person_id,
                )
            )

            # Auto-tag if the matched person already has a name
            if matched_person_name:
                _apply_person_tag(photo_hash, matched_person_name, db_session)

        db_session.commit()

    except Exception:
        logger.exception("scan_faces_for_photo failed for hash %s", photo_hash)
        try:
            db_session.rollback()
        except Exception:
            pass

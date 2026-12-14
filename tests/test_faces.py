"""
Tests for Story 9 — Local Facial Recognition.

face_recognition / dlib are NOT installed in the test environment.
Tests verify:
  - Database tables (persons, face_embeddings) are created
  - All HTTP endpoints respond correctly with pre-seeded data
  - Person naming creates + applies a tag
  - Person deletion removes the tag from photos
  - Merge moves embeddings and applies the target's tag
  - Face reassign updates the person assignment and tag
  - /faces page renders
  - /photos/{hash}/faces returns correct data
  - scan_faces_for_photo is a no-op when face_recognition is absent
"""
import datetime
import json

import pytest
from sqlalchemy import insert, select

from photo_service.database import face_embeddings, persons, photo_tags, photos, tags


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _insert_photo(db, hash_val, status="ready"):
    db.execute(
        insert(photos).values(
            hash=hash_val,
            original_filename=f"{hash_val}.jpg",
            mime_type="image/jpeg",
            file_size=100,
            uploaded_at=datetime.datetime(2026, 1, 1),
            status=status,
        )
    )
    db.commit()


def _insert_person(db, name=None):
    result = db.execute(
        insert(persons).values(name=name, created_at=datetime.datetime(2026, 1, 1))
    )
    db.commit()
    return result.inserted_primary_key[0]


def _insert_face(db, photo_hash, person_id, embedding=None):
    if embedding is None:
        embedding = json.dumps([0.0] * 128)
    result = db.execute(
        insert(face_embeddings).values(
            photo_hash=photo_hash,
            embedding=embedding,
            bbox_top=10,
            bbox_right=90,
            bbox_bottom=90,
            bbox_left=10,
            person_id=person_id,
        )
    )
    db.commit()
    return result.inserted_primary_key[0]


# ---------------------------------------------------------------------------
# DB schema
# ---------------------------------------------------------------------------

def test_persons_table_exists(db_session):
    rows = db_session.execute(select(persons)).fetchall()
    assert isinstance(rows, list)


def test_face_embeddings_table_exists(db_session):
    rows = db_session.execute(select(face_embeddings)).fetchall()
    assert isinstance(rows, list)


# ---------------------------------------------------------------------------
# GET /faces page
# ---------------------------------------------------------------------------

def test_faces_page_empty(client):
    resp = client.get("/faces")
    assert resp.status_code == 200
    assert "No persons found yet" in resp.text


def test_faces_page_shows_persons(client, db_session):
    _insert_photo(db_session, "ph1")
    pid = _insert_person(db_session, name="Alice")
    _insert_face(db_session, "ph1", pid)
    resp = client.get("/faces")
    assert resp.status_code == 200
    assert "Alice" in resp.text


# ---------------------------------------------------------------------------
# POST /persons/{id}/name
# ---------------------------------------------------------------------------

def test_name_person_creates_tag_and_applies(client, db_session):
    _insert_photo(db_session, "p1")
    pid = _insert_person(db_session)
    _insert_face(db_session, "p1", pid)

    resp = client.post(f"/persons/{pid}/name", json={"name": "Bob"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "Bob"

    # Tag should exist and be applied to p1
    tag_resp = client.get("/photos/p1/tags")
    assert "Bob" in tag_resp.json()["tags"]


def test_name_person_idempotent(client, db_session):
    _insert_photo(db_session, "p2")
    pid = _insert_person(db_session)
    _insert_face(db_session, "p2", pid)

    client.post(f"/persons/{pid}/name", json={"name": "Carol"})
    client.post(f"/persons/{pid}/name", json={"name": "Carol"})

    tags_resp = client.get("/photos/p2/tags")
    assert tags_resp.json()["tags"].count("Carol") == 1


def test_name_person_empty_returns_400(client, db_session):
    pid = _insert_person(db_session)
    resp = client.post(f"/persons/{pid}/name", json={"name": "  "})
    assert resp.status_code == 400


def test_name_nonexistent_person_returns_404(client):
    resp = client.post("/persons/9999/name", json={"name": "Ghost"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /persons/{id}
# ---------------------------------------------------------------------------

def test_delete_person_removes_tag(client, db_session):
    _insert_photo(db_session, "p3")
    pid = _insert_person(db_session, name="Dave")
    _insert_face(db_session, "p3", pid)
    # Manually attach the tag
    client.post(f"/persons/{pid}/name", json={"name": "Dave"})

    resp = client.delete(f"/persons/{pid}")
    assert resp.status_code == 200
    assert resp.json()["deleted"] is True

    # Tag should be gone from photo
    tags_resp = client.get("/photos/p3/tags")
    assert "Dave" not in tags_resp.json()["tags"]


def test_delete_nonexistent_person_returns_404(client):
    resp = client.delete("/persons/9999")
    assert resp.status_code == 404


def test_delete_removes_face_embeddings(client, db_session):
    _insert_photo(db_session, "p4")
    pid = _insert_person(db_session)
    _insert_face(db_session, "p4", pid)

    client.delete(f"/persons/{pid}")

    rows = db_session.execute(
        select(face_embeddings).where(face_embeddings.c.person_id == pid)
    ).fetchall()
    assert rows == []


# ---------------------------------------------------------------------------
# POST /persons/{id}/merge/{target_id}
# ---------------------------------------------------------------------------

def test_merge_persons_moves_embeddings(client, db_session):
    _insert_photo(db_session, "pm1")
    _insert_photo(db_session, "pm2")
    src = _insert_person(db_session)
    tgt = _insert_person(db_session, name="Eve")
    _insert_face(db_session, "pm1", src)
    _insert_face(db_session, "pm2", tgt)

    resp = client.post(f"/persons/{src}/merge/{tgt}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["merged"] is True

    # Source person should be gone
    source_rows = db_session.execute(
        select(persons).where(persons.c.id == src)
    ).fetchall()
    assert source_rows == []

    # pm1's face should now belong to tgt
    pm1_faces = db_session.execute(
        select(face_embeddings).where(face_embeddings.c.photo_hash == "pm1")
    ).fetchall()
    assert all(f.person_id == tgt for f in pm1_faces)


def test_merge_self_returns_400(client, db_session):
    pid = _insert_person(db_session)
    resp = client.post(f"/persons/{pid}/merge/{pid}")
    assert resp.status_code == 400


def test_merge_applies_target_tag_to_all_photos(client, db_session):
    _insert_photo(db_session, "mpa")
    _insert_photo(db_session, "mpb")
    src = _insert_person(db_session)
    tgt = _insert_person(db_session, name="Frank")
    # Give tgt its tag
    client.post(f"/persons/{tgt}/name", json={"name": "Frank"})
    _insert_face(db_session, "mpa", src)

    client.post(f"/persons/{src}/merge/{tgt}")

    tags_resp = client.get("/photos/mpa/tags")
    assert "Frank" in tags_resp.json()["tags"]


# ---------------------------------------------------------------------------
# POST /face_embeddings/{face_id}/assign/{person_id}
# ---------------------------------------------------------------------------

def test_assign_face_updates_person(client, db_session):
    _insert_photo(db_session, "pa1")
    old_p = _insert_person(db_session, name="OldName")
    new_p = _insert_person(db_session, name="NewName")
    fid = _insert_face(db_session, "pa1", old_p)

    # Apply old person's tag first
    client.post(f"/persons/{old_p}/name", json={"name": "OldName"})
    # Apply new person's tag so the name exists
    client.post(f"/persons/{new_p}/name", json={"name": "NewName"})

    resp = client.post(f"/face_embeddings/{fid}/assign/{new_p}")
    assert resp.status_code == 200
    assert resp.json()["person_id"] == new_p

    # face embedding should be updated
    face = db_session.execute(
        select(face_embeddings).where(face_embeddings.c.id == fid)
    ).fetchone()
    assert face.person_id == new_p

    # OldName tag should be removed; NewName tag should be present
    tags_resp = client.get("/photos/pa1/tags")
    photo_tags_list = tags_resp.json()["tags"]
    assert "OldName" not in photo_tags_list
    assert "NewName" in photo_tags_list


def test_assign_nonexistent_face_returns_404(client, db_session):
    real_pid = _insert_person(db_session)
    resp = client.post(f"/face_embeddings/9999/assign/{real_pid}")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /photos/{hash}/faces
# ---------------------------------------------------------------------------

def test_get_photo_faces_empty(client, db_session):
    _insert_photo(db_session, "pf0")
    resp = client.get("/photos/pf0/faces")
    assert resp.status_code == 200
    data = resp.json()
    assert data["faces"] == []


def test_get_photo_faces_returns_data(client, db_session):
    _insert_photo(db_session, "pf1")
    pid = _insert_person(db_session, name="Helen")
    fid = _insert_face(db_session, "pf1", pid)

    resp = client.get("/photos/pf1/faces")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["faces"]) == 1
    assert data["faces"][0]["id"] == fid
    assert data["faces"][0]["person_name"] == "Helen"
    # all_persons includes every person
    all_ids = [p["id"] for p in data["all_persons"]]
    assert pid in all_ids


# ---------------------------------------------------------------------------
# GET /faces/crops/{photo_hash}/{face_id}
# ---------------------------------------------------------------------------

def test_face_crop_returns_jpeg(client, db_session, tmp_storage):
    """Crop endpoint returns a 200 JPEG for a valid face with a real image on disk."""
    import io
    from PIL import Image

    # Write a minimal JPEG to storage so the endpoint can open it
    originals = tmp_storage / "originals"
    originals.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (200, 200), color=(100, 150, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    image_bytes = buf.getvalue()
    (originals / "croph.jpg").write_bytes(image_bytes)

    # Monkeypatch STORAGE_PATH so the router resolves the right directory
    import photo_service.config as cfg
    original_storage = cfg.STORAGE_PATH
    cfg.STORAGE_PATH = str(tmp_storage)
    try:
        db_session.execute(
            insert(photos).values(
                hash="croph",
                original_filename="croph.jpg",
                mime_type="image/jpeg",
                file_size=len(image_bytes),
                uploaded_at=datetime.datetime(2026, 1, 1),
                status="ready",
            )
        )
        pid = _insert_person(db_session)
        fid = _insert_face(db_session, "croph", pid)

        resp = client.get(f"/faces/crops/croph/{fid}")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/jpeg"

        # Non-existent face_id returns 404
        resp404 = client.get("/faces/crops/croph/9999")
        assert resp404.status_code == 404
    finally:
        cfg.STORAGE_PATH = original_storage


# ---------------------------------------------------------------------------
# Person rename removes old tag and applies new one
# ---------------------------------------------------------------------------

def test_rename_person_swaps_tags(client, db_session):
    """Renaming a person removes the old tag and applies the new one to their photos."""
    _insert_photo(db_session, "pr1")
    pid = _insert_person(db_session)
    _insert_face(db_session, "pr1", pid)

    # First name: Alice
    client.post(f"/persons/{pid}/name", json={"name": "Alice"})
    tags_before = client.get("/photos/pr1/tags").json()["tags"]
    assert "Alice" in tags_before

    # Rename to Bob
    client.post(f"/persons/{pid}/name", json={"name": "Bob"})
    tags_after = client.get("/photos/pr1/tags").json()["tags"]
    assert "Alice" not in tags_after
    assert "Bob" in tags_after


# ---------------------------------------------------------------------------
# POST /face_embeddings/{face_id}/rematch — 503 without library
# ---------------------------------------------------------------------------

def test_rematch_face_returns_503_without_library(client, db_session):
    """rematch returns 503 when face_recognition is not installed."""
    _insert_photo(db_session, "rm1")
    pid = _insert_person(db_session)
    fid = _insert_face(db_session, "rm1", pid)

    resp = client.post(f"/face_embeddings/{fid}/rematch")
    assert resp.status_code == 503
    assert "error" in resp.json()


# ---------------------------------------------------------------------------
# scan_faces_for_photo — no-op when face_recognition absent
# ---------------------------------------------------------------------------

def test_scan_no_op_without_face_recognition(db_session, tmp_storage):
    """When face_recognition is not installed, scan_faces_for_photo does nothing."""
    from photo_service.services.face_processor import scan_faces_for_photo, _HAS_FACE_RECOGNITION

    assert not _HAS_FACE_RECOGNITION, (
        "face_recognition should NOT be installed in the test environment"
    )

    # Create a fake image file so the function has something to point at
    originals = tmp_storage / "originals"
    originals.mkdir(parents=True, exist_ok=True)
    (originals / "fakehash.jpg").write_bytes(b"fake")

    db_session.execute(
        insert(photos).values(
            hash="fakehash",
            original_filename="fakehash.jpg",
            mime_type="image/jpeg",
            file_size=4,
            uploaded_at=datetime.datetime(2026, 1, 1),
            status="pending",
        )
    )
    db_session.commit()

    # Must not raise
    scan_faces_for_photo("fakehash", originals / "fakehash.jpg", db_session)

    rows = db_session.execute(select(face_embeddings)).fetchall()
    assert rows == []

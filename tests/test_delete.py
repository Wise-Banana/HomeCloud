"""
Tests for POST /photos/delete.
Uses the client, db_session, tmp_storage, and monkeypatch fixtures from conftest.py.
"""
import hashlib
import io
from datetime import datetime, timezone

import pytest

from photo_service.database import photos, photo_tags

IMAGE_DATA = b"\xff\xd8\xff\xe0" + b"deletable jpeg content"


def _post_files(client, files_tuples):
    return client.post(
        "/upload",
        files=[("files", tup) for tup in files_tuples],
    )


# ---------------------------------------------------------------------------
# Delete removes file and DB row
# ---------------------------------------------------------------------------


def test_delete_removes_file_and_db_row(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    upload_resp = _post_files(client, [("photo.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg")])
    hash_val = upload_resp.json()["results"][0]["hash"]

    orig = tmp_storage / "originals" / f"{hash_val}.jpg"
    assert orig.exists()

    resp = client.post("/photos/delete", json={"hashes": [hash_val]})
    assert resp.status_code == 200

    body = resp.json()
    assert hash_val in body["deleted"]
    assert body["errors"] == []

    assert not orig.exists()

    media_resp = client.get(f"/media/{hash_val}")
    assert media_resp.status_code == 404


# ---------------------------------------------------------------------------
# Delete unknown hash returns error entry, not 500
# ---------------------------------------------------------------------------


def test_delete_unknown_hash_returns_error(client):
    unknown = "ab" * 32  # 64-char hex string never uploaded
    resp = client.post("/photos/delete", json={"hashes": [unknown]})
    assert resp.status_code == 200

    body = resp.json()
    assert body["deleted"] == []
    assert len(body["errors"]) == 1
    assert body["errors"][0]["hash"] == unknown
    assert "error" in body["errors"][0]


# ---------------------------------------------------------------------------
# Delete video with thumbnail removes both files
# ---------------------------------------------------------------------------


def test_delete_video_with_thumbnail_removes_both(client, db_session, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    hash_val = "c" * 64

    orig = tmp_storage / "originals" / f"{hash_val}.mp4"
    orig.parent.mkdir(parents=True, exist_ok=True)
    orig.write_bytes(b"fake video content")

    thumb = tmp_storage / "thumbnails" / f"{hash_val}.jpg"
    thumb.parent.mkdir(parents=True, exist_ok=True)
    thumb.write_bytes(b"fake thumbnail")

    db_session.execute(
        photos.insert().values(
            hash=hash_val,
            original_filename="clip.mp4",
            mime_type="video/mp4",
            file_size=18,
            uploaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
            taken_at=None,
            status="ready",
            thumbnail_path=f"thumbnails/{hash_val}.jpg",
        )
    )
    db_session.commit()

    resp = client.post("/photos/delete", json={"hashes": [hash_val]})
    assert resp.status_code == 200

    body = resp.json()
    assert hash_val in body["deleted"]
    assert not orig.exists()
    assert not thumb.exists()


# ---------------------------------------------------------------------------
# Deleting a photo removes its photo_tags rows (cascade)
# ---------------------------------------------------------------------------


def test_delete_photo_cleans_up_photo_tags(client, db_session, tmp_storage, monkeypatch):
    from sqlalchemy import select
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    upload_resp = _post_files(client, [("img.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg")])
    hash_val = upload_resp.json()["results"][0]["hash"]

    client.post(f"/photos/{hash_val}/tags", json={"tag": "test-cascade"})
    rows_before = db_session.execute(
        select(photo_tags).where(photo_tags.c.photo_hash == hash_val)
    ).fetchall()
    assert len(rows_before) == 1

    client.post("/photos/delete", json={"hashes": [hash_val]})

    rows_after = db_session.execute(
        select(photo_tags).where(photo_tags.c.photo_hash == hash_val)
    ).fetchall()
    assert rows_after == []

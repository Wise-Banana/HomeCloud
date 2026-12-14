"""
Tests for gallery and media endpoints:
  GET /           → 200 HomeCloud home page with links to /gallery and /music
  GET /gallery    → HTMLResponse with photo grid + upload form
  GET /gallery/status → JSON list of all hashes with status and thumbnail_path
  GET /thumbnails/{hash} → FileResponse or 404
  GET /media/{hash}      → FileResponse or 404
"""
import datetime

import pytest
from sqlalchemy import insert

from photo_service.database import photos


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _insert_photo(
    db,
    hash,
    status="ready",
    thumbnail_path=None,
    original_filename="photo.jpg",
    mime_type="image/jpeg",
):
    db.execute(
        insert(photos).values(
            hash=hash,
            original_filename=original_filename,
            mime_type=mime_type,
            file_size=100,
            uploaded_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
            taken_at=None,
            latitude=None,
            longitude=None,
            thumbnail_path=thumbnail_path,
            status=status,
        )
    )
    db.commit()


# ---------------------------------------------------------------------------
# GET /gallery — HTML response
# ---------------------------------------------------------------------------


def test_gallery_ready_photo_shows_img(client, db_session):
    # Images have no thumbnail — gallery serves the original via /media/
    _insert_photo(db_session, "abc123", status="ready", thumbnail_path=None)
    resp = client.get("/gallery")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert '<img src="/media/abc123"' in resp.text


def test_gallery_pending_photo_shows_placeholder(client, db_session):
    _insert_photo(db_session, "def456", status="pending", thumbnail_path=None)
    resp = client.get("/gallery")
    assert resp.status_code == 200
    # Placeholder div must carry data-hash
    assert 'data-hash="def456"' in resp.text
    # No thumbnail img for a pending photo
    assert '<img src="/thumbnails/def456"' not in resp.text


def test_gallery_empty_shows_no_photos_message(client):
    resp = client.get("/gallery")
    assert resp.status_code == 200
    assert "No photos yet" in resp.text


def test_gallery_has_upload_form(client):
    resp = client.get("/gallery")
    assert resp.status_code == 200
    assert "<form" in resp.text
    assert 'type="file"' in resp.text


# ---------------------------------------------------------------------------
# GET /gallery/status — JSON
# ---------------------------------------------------------------------------


def test_gallery_status_returns_correct_json(client, db_session):
    _insert_photo(db_session, "aaa111", status="ready", thumbnail_path="thumbnails/aaa111.jpg")
    _insert_photo(db_session, "bbb222", status="pending", thumbnail_path=None)
    resp = client.get("/gallery/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    hashes = {item["hash"] for item in data["items"]}
    assert "aaa111" in hashes
    assert "bbb222" in hashes
    for item in data["items"]:
        assert "hash" in item
        assert "status" in item
        assert "thumbnail_path" in item


def test_gallery_status_empty_db(client):
    resp = client.get("/gallery/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data == {"items": []}


# ---------------------------------------------------------------------------
# GET /thumbnails/{hash}
# ---------------------------------------------------------------------------


def test_get_thumbnail_returns_200_for_ready_photo(client, db_session, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    thumbnails_dir = tmp_storage / "thumbnails"
    thumbnails_dir.mkdir(parents=True, exist_ok=True)
    (thumbnails_dir / "ccc333.jpg").write_bytes(b"\xff\xd8\xff\xe0fake")

    _insert_photo(db_session, "ccc333", status="ready", thumbnail_path="thumbnails/ccc333.jpg")

    resp = client.get("/thumbnails/ccc333")
    assert resp.status_code == 200
    assert "image/jpeg" in resp.headers["content-type"]


def test_get_thumbnail_returns_404_for_unknown_hash(client):
    resp = client.get("/thumbnails/no_such_hash")
    assert resp.status_code == 404


def test_get_thumbnail_returns_404_for_pending_photo(client, db_session):
    _insert_photo(db_session, "ddd444", status="pending", thumbnail_path=None)
    resp = client.get("/thumbnails/ddd444")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /media/{hash}
# ---------------------------------------------------------------------------


def test_get_media_returns_200_for_known_file(client, db_session, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    originals_dir = tmp_storage / "originals"
    originals_dir.mkdir(parents=True, exist_ok=True)
    (originals_dir / "eee555.jpg").write_bytes(b"\xff\xd8\xff\xe0fake original")

    _insert_photo(
        db_session,
        "eee555",
        status="ready",
        thumbnail_path="thumbnails/eee555.jpg",
        original_filename="photo.jpg",
        mime_type="image/jpeg",
    )

    resp = client.get("/media/eee555")
    assert resp.status_code == 200
    assert "image/jpeg" in resp.headers["content-type"]


def test_get_media_returns_404_for_unknown_hash(client):
    resp = client.get("/media/no_such_hash")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET / home page
# ---------------------------------------------------------------------------


def test_root_returns_home_page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "HomeCloud" in resp.text
    assert "/gallery" in resp.text
    assert "/music" in resp.text

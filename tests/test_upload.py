"""
HTTP-layer tests for POST /upload — happy path, deduplication, mixed batches.
Uses the `client` and `tmp_storage` fixtures from conftest.py.
"""
import hashlib
import io

import pytest

# A minimal fake JPEG payload (not a valid JPEG, but sufficient for testing)
IMAGE_DATA = b"\xff\xd8\xff\xe0" + b"fake jpeg content"
IMAGE_DATA_2 = b"\xff\xd8\xff\xe0" + b"second fake jpeg"
VIDEO_DATA_1 = b"\x00\x00\x00\x1cftyp" + b"original video content"
VIDEO_DATA_2 = b"\x00\x00\x00\x1cftyp" + b"reencoded video content"


def _post_files(client, files_tuples):
    """Send a multipart upload request."""
    return client.post(
        "/upload",
        files=[("files", tup) for tup in files_tuples],
    )


# ---------------------------------------------------------------------------
# Single new photo
# ---------------------------------------------------------------------------


def test_upload_new_photo_stored_true(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    resp = _post_files(client, [("photo.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg")])
    assert resp.status_code == 200

    body = resp.json()
    assert body["stored"] == 1
    assert body["errors"] == 0
    assert len(body["results"]) == 1

    result = body["results"][0]
    assert result["stored"] is True
    assert result["filename"] == "photo.jpg"

    expected_hash = hashlib.sha256(IMAGE_DATA).hexdigest()
    assert result["hash"] == expected_hash
    assert (tmp_storage / "originals" / f"{expected_hash}.jpg").exists()


# ---------------------------------------------------------------------------
# Duplicate upload
# ---------------------------------------------------------------------------


def test_upload_duplicate_stored_false(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    # First upload — should store
    resp1 = _post_files(client, [("photo.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg")])
    assert resp1.json()["stored"] == 1

    originals_before = list((tmp_storage / "originals").iterdir())

    # Second upload — same bytes, should be a duplicate
    resp2 = _post_files(client, [("photo.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg")])
    assert resp2.status_code == 200

    body2 = resp2.json()
    assert body2["stored"] == 0
    assert body2["errors"] == 0
    assert len(body2["results"]) == 1

    result = body2["results"][0]
    assert result["stored"] is False
    assert "hash" in result

    # No additional file written
    originals_after = list((tmp_storage / "originals").iterdir())
    assert len(originals_after) == len(originals_before)


# ---------------------------------------------------------------------------
# Mixed batch: 1 valid image + 1 PDF
# ---------------------------------------------------------------------------


def test_upload_mixed_batch(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    resp = _post_files(
        client,
        [
            ("photo.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg"),
            ("doc.pdf", io.BytesIO(b"PDF content"), "application/pdf"),
        ],
    )
    assert resp.status_code == 200

    body = resp.json()
    assert body["stored"] == 1
    assert body["errors"] == 1
    assert body["processed"] == 2
    assert len(body["results"]) == 2

    jpeg_result = next(r for r in body["results"] if r.get("filename") == "photo.jpg")
    pdf_result = next(r for r in body["results"] if r.get("filename") == "doc.pdf")

    assert jpeg_result["stored"] is True
    assert "error" in pdf_result


# ---------------------------------------------------------------------------
# All files fail type validation
# ---------------------------------------------------------------------------


def test_upload_wrong_type_only(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    resp = _post_files(client, [("note.txt", io.BytesIO(b"plain text"), "text/plain")])
    assert resp.status_code == 200

    body = resp.json()
    assert body["stored"] == 0
    assert body["errors"] == 1
    assert body["processed"] == 1
    assert "error" in body["results"][0]


# ---------------------------------------------------------------------------
# All duplicates batch
# ---------------------------------------------------------------------------


def test_upload_all_duplicates(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    # Seed both files
    _post_files(
        client,
        [
            ("photo1.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg"),
            ("photo2.jpg", io.BytesIO(IMAGE_DATA_2), "image/jpeg"),
        ],
    )

    # Upload same files again
    resp = _post_files(
        client,
        [
            ("photo1.jpg", io.BytesIO(IMAGE_DATA), "image/jpeg"),
            ("photo2.jpg", io.BytesIO(IMAGE_DATA_2), "image/jpeg"),
        ],
    )
    assert resp.status_code == 200

    body = resp.json()
    assert body["stored"] == 0
    assert all(r.get("stored") is False for r in body["results"])


# ---------------------------------------------------------------------------
# No files field → 422
# ---------------------------------------------------------------------------


def test_upload_no_files_returns_422(client):
    resp = client.post("/upload")
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Video filename deduplication (re-encoded bytes, same filename)
# ---------------------------------------------------------------------------


def test_upload_video_filename_dedup(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    # First upload — new filename, should store
    resp1 = _post_files(client, [("clip.mp4", io.BytesIO(VIDEO_DATA_1), "video/mp4")])
    assert resp1.json()["stored"] == 1

    originals_before = list((tmp_storage / "originals").iterdir())

    # Second upload — different bytes (simulates re-encode), same filename → duplicate
    resp2 = _post_files(client, [("clip.mp4", io.BytesIO(VIDEO_DATA_2), "video/mp4")])
    assert resp2.status_code == 200

    body2 = resp2.json()
    assert body2["stored"] == 0
    assert body2["results"][0]["stored"] is False

    # No additional file written
    originals_after = list((tmp_storage / "originals").iterdir())
    assert len(originals_after) == len(originals_before)

"""
Tests for photo_service.services.processor.process_photo.
Calls process_photo directly — no HTTP layer.
Uses db_session and tmp_storage fixtures from conftest.py.
"""
import hashlib
import io
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image

from photo_service.database import photos
from photo_service.services.processor import process_photo


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_simple_jpeg() -> bytes:
    """Minimal valid JPEG with no EXIF metadata."""
    img = Image.new("RGB", (100, 100), color=(128, 128, 128))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _make_jpeg_with_exif(
    date_str: str = "2023:06:15 14:30:00", with_gps: bool = True
) -> bytes:
    """JPEG with DateTimeOriginal and optional GPS EXIF tags."""
    img = Image.new("RGB", (100, 100), color=(200, 100, 50))
    exif = img.getexif()
    exif[36867] = date_str  # DateTimeOriginal
    if with_gps:
        gps_ifd = exif.get_ifd(34853)  # GPSInfo IFD
        gps_ifd[1] = "N"  # GPSLatitudeRef
        gps_ifd[2] = (Fraction(37), Fraction(46), Fraction(0))  # GPSLatitude: 37°46'0" N
        gps_ifd[3] = "W"  # GPSLongitudeRef
        gps_ifd[4] = (Fraction(122), Fraction(25), Fraction(0))  # GPSLongitude: 122°25'0" W
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _write_original(data: bytes, hash_val: str, ext: str, storage_path: Path) -> Path:
    """Write bytes to storage_path/originals/{hash_val}{ext}."""
    originals_dir = storage_path / "originals"
    originals_dir.mkdir(parents=True, exist_ok=True)
    path = originals_dir / f"{hash_val}{ext}"
    path.write_bytes(data)
    return path


def _insert_pending(
    db_session, hash_val: str, filename: str, mime_type: str
) -> None:
    """Insert a status='pending' row into photos."""
    db_session.execute(
        photos.insert().values(
            hash=hash_val,
            original_filename=filename,
            mime_type=mime_type,
            file_size=0,
            uploaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
            taken_at=None,
            status="pending",
        )
    )
    db_session.commit()


def _fetch_row(hash_val: str):
    """Read the photos row via a fresh session (db_session was closed by process_photo)."""
    from photo_service import database

    s = database.SessionLocal()
    try:
        return s.execute(
            photos.select().where(photos.c.hash == hash_val)
        ).fetchone()
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_image_with_exif_date_and_gps(db_session, tmp_storage):
    """JPEG with DateTimeOriginal + GPS: metadata extracted, no thumbnail generated."""
    data = _make_jpeg_with_exif(with_gps=True)
    hash_val = hashlib.sha256(data).hexdigest()
    _write_original(data, hash_val, ".jpg", tmp_storage)
    _insert_pending(db_session, hash_val, "photo.jpg", "image/jpeg")

    process_photo(hash_val, db_session, tmp_storage)

    row = _fetch_row(hash_val)
    assert row.status == "ready"
    assert row.thumbnail_path is None  # images use original directly
    assert row.taken_at is not None
    assert row.latitude is not None
    assert row.longitude is not None


def test_image_without_exif(db_session, tmp_storage):
    """JPEG with no metadata: taken_at and GPS are NULL, no thumbnail generated."""
    data = _make_simple_jpeg()
    hash_val = hashlib.sha256(data).hexdigest()
    _write_original(data, hash_val, ".jpg", tmp_storage)
    _insert_pending(db_session, hash_val, "photo.jpg", "image/jpeg")

    process_photo(hash_val, db_session, tmp_storage)

    row = _fetch_row(hash_val)
    assert row.status == "ready"
    assert row.taken_at is None
    assert row.latitude is None
    assert row.longitude is None
    assert row.thumbnail_path is None  # images use original directly


def test_image_with_date_no_gps(db_session, tmp_storage):
    """JPEG with DateTimeOriginal but no GPS: taken_at set, lat/lon NULL, no thumbnail."""
    data = _make_jpeg_with_exif(with_gps=False)
    hash_val = hashlib.sha256(data).hexdigest()
    _write_original(data, hash_val, ".jpg", tmp_storage)
    _insert_pending(db_session, hash_val, "photo.jpg", "image/jpeg")

    process_photo(hash_val, db_session, tmp_storage)

    row = _fetch_row(hash_val)
    assert row.status == "ready"
    assert row.taken_at is not None
    assert row.latitude is None
    assert row.longitude is None
    assert row.thumbnail_path is None  # images use original directly


def test_video_file(db_session, tmp_storage):
    """Video mime type: taken_at from file mtime, thumbnail_path is NULL."""
    data = b"fake mp4 content bytes"
    hash_val = hashlib.sha256(data).hexdigest()
    _write_original(data, hash_val, ".mp4", tmp_storage)
    _insert_pending(db_session, hash_val, "clip.mp4", "video/mp4")

    process_photo(hash_val, db_session, tmp_storage)

    row = _fetch_row(hash_val)
    assert row.status == "ready"
    assert row.taken_at is not None
    assert row.thumbnail_path is None


def test_corrupt_image_no_exception(db_session, tmp_storage):
    """Corrupt bytes stored as image/jpeg: no exception raised, status='ready'."""
    data = b"these are not valid image bytes at all"
    hash_val = hashlib.sha256(data).hexdigest()
    _write_original(data, hash_val, ".jpg", tmp_storage)
    _insert_pending(db_session, hash_val, "corrupt.jpg", "image/jpeg")

    # Must not raise
    process_photo(hash_val, db_session, tmp_storage)

    row = _fetch_row(hash_val)
    assert row.status == "ready"


def test_geocoding_resolves_city_state(db_session, tmp_storage, monkeypatch):
    """With GPS coords and a working geocoder, city/state are written to DB."""
    import photo_service.services.processor as proc

    class _FakeRG:
        @staticmethod
        def search(coords, verbose=False):
            return [{"name": "San Francisco", "admin1": "California", "cc": "US"}]

    monkeypatch.setattr(proc, "_rg", _FakeRG())
    monkeypatch.setattr(proc, "_HAS_REVERSE_GEOCODER", True)

    data = _make_jpeg_with_exif(with_gps=True)
    hash_val = hashlib.sha256(data).hexdigest()
    _write_original(data, hash_val, ".jpg", tmp_storage)
    _insert_pending(db_session, hash_val, "photo.jpg", "image/jpeg")

    process_photo(hash_val, db_session, tmp_storage)

    row = _fetch_row(hash_val)
    assert row.status == "ready"
    assert row.city == "San Francisco"
    assert row.state == "California"


def test_geocoding_failure_still_marks_ready(db_session, tmp_storage, monkeypatch):
    """When reverse geocoder raises, photo is still marked ready with NULL city/state."""
    import photo_service.services.processor as proc

    class _BrokenRG:
        @staticmethod
        def search(coords, verbose=False):
            raise RuntimeError("geocoder unavailable")

    monkeypatch.setattr(proc, "_rg", _BrokenRG())
    monkeypatch.setattr(proc, "_HAS_REVERSE_GEOCODER", True)

    data = _make_jpeg_with_exif(with_gps=True)
    hash_val = hashlib.sha256(data).hexdigest()
    _write_original(data, hash_val, ".jpg", tmp_storage)
    _insert_pending(db_session, hash_val, "photo.jpg", "image/jpeg")

    process_photo(hash_val, db_session, tmp_storage)

    row = _fetch_row(hash_val)
    assert row.status == "ready"
    assert row.city is None
    assert row.state is None

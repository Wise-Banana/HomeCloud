"""
Tests for the Audio Library feature.

Covers: upload (valid MP3), dedup, 2 GB rejection, missing-tags fallback,
metadata edit, delete, download headers, chapter extraction, cover art serving.

Audio processor functions are monkeypatched so no real audio files are needed.
"""
import hashlib
import io
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Minimal fake payloads — not valid audio, sufficient for routing/DB tests
# ---------------------------------------------------------------------------

MP3_DATA = b"\xff\xfb\x90\x00" + b"fake mp3 audio content"
M4B_DATA = b"\x00\x00\x00\x1cftyp" + b"fake m4b audiobook content"
MP4_DATA = b"\x00\x00\x00\x1cftyp" + b"fake mp4 audio content"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# Shared no-op audio processor stubs
# ---------------------------------------------------------------------------

def _stub_metadata_no_tags(path, filename):
    """Simulate a file with no embedded tags — title falls back to stem."""
    stem = Path(filename).stem
    return {
        "title": stem,
        "artist": None,
        "album": None,
        "year": None,
        "track_number": None,
        "has_cover": False,
        "has_chapters": False,
    }


def _stub_metadata_with_tags(path, filename):
    return {
        "title": "Test Track",
        "artist": "Test Artist",
        "album": "Test Album",
        "year": 2024,
        "track_number": 1,
        "has_cover": False,
        "has_chapters": False,
    }


def _stub_metadata_with_cover(path, filename):
    return {
        "title": "Cover Song",
        "artist": "Cover Artist",
        "album": "Cover Album",
        "year": 2024,
        "track_number": 1,
        "has_cover": True,
        "has_chapters": False,
    }


def _stub_metadata_with_chapters(path, filename):
    return {
        "title": "My Audiobook",
        "artist": "Some Author",
        "album": "Great Book",
        "year": 2023,
        "track_number": None,
        "has_cover": False,
        "has_chapters": True,
    }


def _stub_cover_art_ok(path, dest_path):
    """Simulate successful cover art extraction — write a small JPEG stub."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(b"\xff\xd8\xff\xe0fake jpeg")
    return True


def _stub_cover_art_fail(path, dest_path):
    return False


def _stub_chapters(path):
    return [
        {"number": 0, "title": "Chapter One", "start_ms": 0},
        {"number": 1, "title": "Chapter Two", "start_ms": 60000},
    ]


def _stub_no_chapters(path):
    return []


# ---------------------------------------------------------------------------
# Helper: post to /audio/upload
# ---------------------------------------------------------------------------

def _upload(client, files_tuples, category="music"):
    """Send a multipart upload request to /audio/upload."""
    multipart = [("files", tup) for tup in files_tuples]
    return client.post("/audio/upload", files=multipart, data={"category": category})


# ---------------------------------------------------------------------------
# Upload — valid MP3 with tags
# ---------------------------------------------------------------------------

def test_upload_valid_mp3_stored(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_with_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    resp = _upload(client, [("song.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    assert resp.status_code == 200

    body = resp.json()
    assert body["stored"] == 1
    assert body["errors"] == 0

    result = body["results"][0]
    assert result["stored"] is True
    assert result["filename"] == "song.mp3"
    assert result["title"] == "Test Track"
    assert result["artist"] == "Test Artist"
    assert result["album"] == "Test Album"

    expected_hash = _sha(MP3_DATA)
    assert result["hash"] == expected_hash

    orig_file = tmp_storage / "audio" / "originals" / f"{expected_hash}.mp3"
    assert orig_file.exists()


# ---------------------------------------------------------------------------
# Upload — deduplication (same content, different filename)
# ---------------------------------------------------------------------------

def test_upload_dedup_same_content(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    # First upload
    resp1 = _upload(client, [("track.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    assert resp1.json()["stored"] == 1

    # Second upload — same bytes, different filename
    resp2 = _upload(client, [("copy.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    assert resp2.status_code == 200

    body2 = resp2.json()
    assert body2["stored"] == 0
    assert body2["errors"] == 0
    result = body2["results"][0]
    assert result["stored"] is False
    assert result["hash"] == _sha(MP3_DATA)

    # Only one file on disk
    originals = list((tmp_storage / "audio" / "originals").iterdir())
    assert len(originals) == 1


# ---------------------------------------------------------------------------
# Upload — 2 GB size rejection
# ---------------------------------------------------------------------------

def test_upload_over_size_limit_rejected(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    # Lower the limit to 100 bytes for the test
    monkeypatch.setattr(music_mod, "_MAX_BYTES", 100)

    big_data = b"x" * 101  # just over the patched limit
    resp = _upload(client, [("big.mp3", io.BytesIO(big_data), "audio/mpeg")])
    assert resp.status_code == 200  # outer envelope is 200 (batch result)

    body = resp.json()
    assert body["errors"] == 1
    assert body["stored"] == 0
    assert "2 GB" in body["results"][0]["error"] or "size limit" in body["results"][0]["error"]


# ---------------------------------------------------------------------------
# Upload — unsupported file type
# ---------------------------------------------------------------------------

def test_upload_unsupported_type_rejected(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    resp = _upload(client, [("audio.flac", io.BytesIO(b"flac data"), "audio/flac")])
    assert resp.status_code == 200

    body = resp.json()
    assert body["errors"] == 1
    assert body["stored"] == 0
    assert "error" in body["results"][0]


# ---------------------------------------------------------------------------
# Upload — missing tags fallback to filename stem
# ---------------------------------------------------------------------------

def test_upload_missing_tags_uses_filename_stem(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    resp = _upload(client, [("my_song.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    assert resp.status_code == 200

    result = resp.json()["results"][0]
    assert result["stored"] is True
    assert result["title"] == "my_song"  # filename stem
    assert result["artist"] is None
    assert result["album"] is None


# ---------------------------------------------------------------------------
# Metadata edit
# ---------------------------------------------------------------------------

def test_edit_metadata(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    up = _upload(client, [("tune.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    h = up.json()["results"][0]["hash"]

    resp = client.post(
        f"/audio/{h}/metadata",
        json={"title": "New Title", "artist": "New Artist", "album": "New Album"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "New Title"
    assert body["artist"] == "New Artist"
    assert body["album"] == "New Album"


def test_edit_metadata_not_found(client):
    resp = client.post("/audio/nonexistenthash/metadata", json={"title": "X"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------

def test_delete_audio(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    up = _upload(client, [("del.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    h = up.json()["results"][0]["hash"]

    orig_file = tmp_storage / "audio" / "originals" / f"{h}.mp3"
    assert orig_file.exists()

    resp = client.delete(f"/audio/{h}")
    assert resp.status_code == 200
    assert resp.json()["deleted"] == h

    # File removed from disk
    assert not orig_file.exists()

    # DB record gone — download should 404
    dl = client.get(f"/audio/{h}/download")
    assert dl.status_code == 404


def test_delete_not_found(client):
    resp = client.delete("/audio/nonexistenthash")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Download headers
# ---------------------------------------------------------------------------

def test_download_sets_attachment_header(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    up = _upload(client, [("download_me.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    h = up.json()["results"][0]["hash"]

    resp = client.get(f"/audio/{h}/download")
    assert resp.status_code == 200

    cd = resp.headers.get("content-disposition", "")
    assert "attachment" in cd
    assert "download_me.mp3" in cd


def test_download_not_found(client):
    resp = client.get("/audio/doesnotexist/download")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Chapter extraction stored in DB
# ---------------------------------------------------------------------------

def test_chapter_extraction_stored(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod
    from photo_service.database import audio_chapters, get_db

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_with_chapters)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_chapters)

    resp = _upload(
        client,
        [("book.m4b", io.BytesIO(M4B_DATA), "audio/mp4")],
        category="audiobook",
    )
    assert resp.status_code == 200
    result = resp.json()["results"][0]
    assert result["stored"] is True
    assert result["has_chapters"] is True

    # Verify chapters in DB via music page (HTML includes chapter count)
    page = client.get("/music")
    assert page.status_code == 200
    assert "Chapter One" in page.text
    assert "Chapter Two" in page.text


def test_no_chapter_fabrication_when_absent(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    resp = _upload(
        client,
        [("noschap.m4b", io.BytesIO(M4B_DATA), "audio/mp4")],
        category="audiobook",
    )
    assert resp.status_code == 200
    result = resp.json()["results"][0]
    assert result["has_chapters"] is False


# ---------------------------------------------------------------------------
# Cover art serving
# ---------------------------------------------------------------------------

def test_cover_art_served(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_with_cover)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_ok)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    resp = _upload(client, [("withcover.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    assert resp.status_code == 200
    result = resp.json()["results"][0]
    assert result["has_cover"] is True
    h = result["hash"]

    cover_resp = client.get(f"/audio/{h}/cover")
    assert cover_resp.status_code == 200
    assert cover_resp.headers["content-type"].startswith("image/")


def test_cover_art_404_when_absent(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    resp = _upload(client, [("nocover.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    h = resp.json()["results"][0]["hash"]

    cover_resp = client.get(f"/audio/{h}/cover")
    assert cover_resp.status_code == 404


# ---------------------------------------------------------------------------
# Music page renders correctly
# ---------------------------------------------------------------------------

def test_music_page_renders(client, tmp_storage, monkeypatch):
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_with_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    _upload(client, [("artist.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])

    page = client.get("/music")
    assert page.status_code == 200
    assert "HomeCloud Music" in page.text
    assert "Test Artist" in page.text
    assert "Test Album" in page.text
    assert "Test Track" in page.text


def test_gallery_has_music_nav_button(client):
    resp = client.get("/gallery")
    assert resp.status_code == 200
    assert "window.location='/music'" in resp.text


# ---------------------------------------------------------------------------
# New tests added per review
# ---------------------------------------------------------------------------


def test_music_page_empty_library(client):
    """GET /music with no uploads returns 200 and shows both tab names."""
    resp = client.get("/music")
    assert resp.status_code == 200
    assert "Music" in resp.text
    assert "Audiobooks" in resp.text
    # Empty-state messages present
    assert "No music yet" in resp.text
    assert "No audiobooks yet" in resp.text


def test_upload_invalid_category_rejected(client, tmp_storage, monkeypatch):
    """Uploading with an invalid category produces a per-file batch error."""
    import photo_service.config as cfg

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))

    resp = _upload(client, [("song.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")], category="podcast")
    assert resp.status_code == 200

    body = resp.json()
    assert body["errors"] == 1
    assert body["stored"] == 0
    assert "category" in body["results"][0]["error"].lower()


def test_edit_metadata_invalid_category_rejected(client, tmp_storage, monkeypatch):
    """POST /audio/{hash}/metadata with an invalid category returns 400."""
    import photo_service.config as cfg
    import photo_service.routers.music as music_mod

    monkeypatch.setattr(cfg, "STORAGE_PATH", str(tmp_storage))
    monkeypatch.setattr(music_mod, "extract_audio_metadata", _stub_metadata_no_tags)
    monkeypatch.setattr(music_mod, "extract_cover_art", _stub_cover_art_fail)
    monkeypatch.setattr(music_mod, "extract_chapters", _stub_no_chapters)

    up = _upload(client, [("tune.mp3", io.BytesIO(MP3_DATA), "audio/mpeg")])
    h = up.json()["results"][0]["hash"]

    resp = client.post(f"/audio/{h}/metadata", json={"category": "podcast"})
    assert resp.status_code == 400

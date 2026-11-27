"""
Tests for custom tag endpoints (Story 8):
  GET  /tags
  POST /photos/{hash}/tags
  GET  /photos/{hash}/tags
  DELETE /photos/{hash}/tags/{tag_name}
  DELETE /tags/{tag_name}
  GET  /gallery?tag=...
"""
import datetime

import pytest
from sqlalchemy import insert

from photo_service.database import photos


def _insert_photo(db, hash, status="ready"):
    db.execute(
        insert(photos).values(
            hash=hash,
            original_filename=f"{hash}.jpg",
            mime_type="image/jpeg",
            file_size=100,
            uploaded_at=datetime.datetime(2026, 1, 1),
            taken_at=None,
            latitude=None,
            longitude=None,
            thumbnail_path=None,
            status=status,
        )
    )
    db.commit()


# ---------------------------------------------------------------------------
# GET /tags
# ---------------------------------------------------------------------------

def test_list_tags_empty(client):
    resp = client.get("/tags")
    assert resp.status_code == 200
    assert resp.json() == {"tags": []}


def test_list_tags_returns_all(client, db_session):
    _insert_photo(db_session, "p1")
    client.post("/photos/p1/tags", json={"tag": "holiday"})
    client.post("/photos/p1/tags", json={"tag": "family"})
    resp = client.get("/tags")
    assert resp.status_code == 200
    assert set(resp.json()["tags"]) == {"holiday", "family"}


# ---------------------------------------------------------------------------
# POST /photos/{hash}/tags
# ---------------------------------------------------------------------------

def test_add_tag_creates_and_attaches(client, db_session):
    _insert_photo(db_session, "ph1")
    resp = client.post("/photos/ph1/tags", json={"tag": "trip"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["tag"] == "trip"
    assert data["added"] is True


def test_add_tag_idempotent(client, db_session):
    _insert_photo(db_session, "ph2")
    client.post("/photos/ph2/tags", json={"tag": "work"})
    resp = client.post("/photos/ph2/tags", json={"tag": "work"})
    assert resp.status_code == 200
    assert resp.json()["added"] is False


def test_add_tag_reuses_existing_tag_across_photos(client, db_session):
    _insert_photo(db_session, "pa")
    _insert_photo(db_session, "pb")
    client.post("/photos/pa/tags", json={"tag": "shared"})
    client.post("/photos/pb/tags", json={"tag": "shared"})
    # Both photos should have the tag; tag list has only one entry
    tags = client.get("/tags").json()["tags"]
    assert tags.count("shared") == 1


def test_add_tag_empty_name_returns_400(client, db_session):
    _insert_photo(db_session, "pe")
    resp = client.post("/photos/pe/tags", json={"tag": "  "})
    assert resp.status_code == 400


def test_add_tag_slash_in_name_returns_400(client, db_session):
    _insert_photo(db_session, "pslash")
    resp = client.post("/photos/pslash/tags", json={"tag": "a/b"})
    assert resp.status_code == 400


def test_add_tag_nonexistent_photo_returns_404(client):
    resp = client.post("/photos/no_such_hash/tags", json={"tag": "ghost"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /photos/{hash}/tags
# ---------------------------------------------------------------------------

def test_get_photo_tags(client, db_session):
    _insert_photo(db_session, "pc")
    client.post("/photos/pc/tags", json={"tag": "alpha"})
    client.post("/photos/pc/tags", json={"tag": "beta"})
    resp = client.get("/photos/pc/tags")
    assert resp.status_code == 200
    assert set(resp.json()["tags"]) == {"alpha", "beta"}


def test_get_photo_tags_empty(client, db_session):
    _insert_photo(db_session, "pd")
    resp = client.get("/photos/pd/tags")
    assert resp.status_code == 200
    assert resp.json() == {"tags": []}


# ---------------------------------------------------------------------------
# DELETE /photos/{hash}/tags/{tag_name}
# ---------------------------------------------------------------------------

def test_remove_tag_from_photo(client, db_session):
    _insert_photo(db_session, "pf")
    client.post("/photos/pf/tags", json={"tag": "removeme"})
    resp = client.delete("/photos/pf/tags/removeme")
    assert resp.status_code == 200
    assert resp.json()["removed"] is True
    assert client.get("/photos/pf/tags").json()["tags"] == []


def test_remove_tag_leaves_tag_in_registry(client, db_session):
    _insert_photo(db_session, "pg")
    _insert_photo(db_session, "ph")
    client.post("/photos/pg/tags", json={"tag": "keep"})
    client.post("/photos/ph/tags", json={"tag": "keep"})
    client.delete("/photos/pg/tags/keep")
    # tag still in registry (attached to ph)
    assert "keep" in client.get("/tags").json()["tags"]
    # but gone from pg
    assert "keep" not in client.get("/photos/pg/tags").json()["tags"]


def test_remove_nonexistent_tag_is_harmless(client, db_session):
    _insert_photo(db_session, "pi")
    resp = client.delete("/photos/pi/tags/nosuchTag")
    assert resp.status_code == 200
    assert resp.json()["removed"] is True


# ---------------------------------------------------------------------------
# DELETE /tags/{tag_name}
# ---------------------------------------------------------------------------

def test_delete_tag_entirely(client, db_session):
    _insert_photo(db_session, "pj")
    _insert_photo(db_session, "pk")
    client.post("/photos/pj/tags", json={"tag": "nuke"})
    client.post("/photos/pk/tags", json={"tag": "nuke"})
    resp = client.delete("/tags/nuke")
    assert resp.status_code == 200
    data = resp.json()
    assert data["deleted"] is True
    assert data["detached_from"] == 2
    assert "nuke" not in client.get("/tags").json()["tags"]
    assert client.get("/photos/pj/tags").json()["tags"] == []
    assert client.get("/photos/pk/tags").json()["tags"] == []


def test_delete_nonexistent_tag(client):
    resp = client.delete("/tags/ghost")
    assert resp.status_code == 200
    assert resp.json()["deleted"] is False
    assert resp.json()["detached_from"] == 0


# ---------------------------------------------------------------------------
# GET /gallery?tag=
# ---------------------------------------------------------------------------

def test_gallery_tag_filter_shows_only_tagged(client, db_session):
    _insert_photo(db_session, "tagged_photo")
    _insert_photo(db_session, "untagged_photo")
    client.post("/photos/tagged_photo/tags", json={"tag": "vacation"})
    resp = client.get("/gallery?tag=vacation")
    assert resp.status_code == 200
    assert 'data-hash="tagged_photo"' in resp.text
    assert 'data-hash="untagged_photo"' not in resp.text


def test_gallery_no_tag_filter_shows_all(client, db_session):
    _insert_photo(db_session, "q1")
    _insert_photo(db_session, "q2")
    client.post("/photos/q1/tags", json={"tag": "sport"})
    resp = client.get("/gallery")
    assert resp.status_code == 200
    assert 'data-hash="q1"' in resp.text
    assert 'data-hash="q2"' in resp.text


def test_gallery_unknown_tag_shows_empty(client, db_session):
    _insert_photo(db_session, "r1")
    resp = client.get("/gallery?tag=notAtag")
    assert resp.status_code == 200
    assert 'data-hash="r1"' not in resp.text

"""
Scaffold acceptance tests — verify all stub endpoints return HTTP 501
and that the photos table is created with all 10 required columns.
"""
import pytest
from sqlalchemy import inspect


def test_upload_returns_501(client):
    response = client.post("/upload")
    assert response.status_code == 501


def test_gallery_returns_501(client):
    response = client.get("/gallery")
    assert response.status_code == 501


def test_media_returns_501(client):
    response = client.get("/media/abc123")
    assert response.status_code == 501


def test_thumbnails_returns_501(client):
    response = client.get("/thumbnails/abc123")
    assert response.status_code == 501


def test_photos_table_has_all_columns(db_session):
    from photo_service import database

    inspector = inspect(database.engine)
    columns = {col["name"] for col in inspector.get_columns("photos")}
    expected = {
        "hash",
        "original_filename",
        "mime_type",
        "file_size",
        "uploaded_at",
        "taken_at",
        "latitude",
        "longitude",
        "thumbnail_path",
        "status",
    }
    assert expected == columns

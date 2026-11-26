"""
Scaffold acceptance tests — verify that the photos table is created with all 10
required columns.
(Upload 501 test removed in Story 2; gallery/media/thumbnails 501 tests removed
in Story 4 — all three endpoints are now implemented.)
"""
import pytest
from sqlalchemy import inspect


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
        "city",
        "state",
    }
    assert expected == columns

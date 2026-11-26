"""
Tests for gallery sort parameter (Story 7).
Verifies date_desc, date_asc, location_asc, location_desc orderings,
NULL-last behaviour, selected option in dropdown, and unknown-value fallback.
"""
import datetime

import pytest
from sqlalchemy import insert

from photo_service.database import photos


def _insert(db, hash, taken_at=None, city=None, state=None):
    db.execute(
        insert(photos).values(
            hash=hash,
            original_filename=f"{hash}.jpg",
            mime_type="image/jpeg",
            file_size=100,
            uploaded_at=datetime.datetime(2026, 1, 1),
            taken_at=taken_at,
            latitude=None,
            longitude=None,
            thumbnail_path=None,
            status="ready",
            city=city,
            state=state,
        )
    )
    db.commit()


def test_sort_date_desc_newest_first(client, db_session):
    _insert(db_session, "old", taken_at=datetime.datetime(2020, 1, 1))
    _insert(db_session, "new", taken_at=datetime.datetime(2024, 6, 1))
    resp = client.get("/gallery?sort=date_desc")
    assert resp.status_code == 200
    assert resp.text.index('data-hash="new"') < resp.text.index('data-hash="old"')


def test_sort_date_asc_oldest_first(client, db_session):
    _insert(db_session, "old", taken_at=datetime.datetime(2020, 1, 1))
    _insert(db_session, "new", taken_at=datetime.datetime(2024, 6, 1))
    resp = client.get("/gallery?sort=date_asc")
    assert resp.status_code == 200
    assert resp.text.index('data-hash="old"') < resp.text.index('data-hash="new"')


def test_sort_location_asc_alphabetical_nulls_last(client, db_session):
    _insert(db_session, "ca", state="California", city="San Francisco")
    _insert(db_session, "tx", state="Texas", city="Austin")
    _insert(db_session, "null", state=None, city=None)
    resp = client.get("/gallery?sort=location_asc")
    assert resp.status_code == 200
    t = resp.text
    assert t.index('data-hash="ca"') < t.index('data-hash="tx"')
    assert t.index('data-hash="tx"') < t.index('data-hash="null"')


def test_sort_location_desc_reverse_alphabetical_nulls_last(client, db_session):
    _insert(db_session, "ca", state="California", city="San Francisco")
    _insert(db_session, "tx", state="Texas", city="Austin")
    _insert(db_session, "null", state=None, city=None)
    resp = client.get("/gallery?sort=location_desc")
    assert resp.status_code == 200
    t = resp.text
    assert t.index('data-hash="tx"') < t.index('data-hash="ca"')
    assert t.index('data-hash="ca"') < t.index('data-hash="null"')


def test_sort_unknown_value_does_not_crash(client, db_session):
    _insert(db_session, "photo1")
    resp = client.get("/gallery?sort=nonsense")
    assert resp.status_code == 200


def test_sort_dropdown_selected_attribute(client, db_session):
    resp = client.get("/gallery?sort=date_asc")
    assert resp.status_code == 200
    assert 'value="date_asc" selected' in resp.text

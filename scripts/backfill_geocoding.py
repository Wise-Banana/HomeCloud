"""
One-time script: populate city/state for photos that have GPS coordinates
but were processed before Story 7 added reverse geocoding.

Usage:
    source .venv/bin/activate
    python scripts/backfill_geocoding.py
"""
import sys
from pathlib import Path

# Allow running from project root
sys.path.insert(0, str(Path(__file__).parent.parent))

try:
    import reverse_geocoder as _rg
except ImportError:
    print("ERROR: reverse_geocoder is not installed. Run: pip install reverse_geocoder==1.5.1")
    sys.exit(1)

from sqlalchemy import select, update, text
from photo_service.database import engine, photos, create_tables

create_tables()

with engine.begin() as conn:
    rows = conn.execute(
        select(photos.c.hash, photos.c.latitude, photos.c.longitude)
        .where(
            photos.c.latitude.isnot(None),
            photos.c.longitude.isnot(None),
            photos.c.city.is_(None),
        )
    ).fetchall()

    if not rows:
        print("Nothing to backfill — all photos with GPS already have city/state.")
        sys.exit(0)

    print(f"Backfilling {len(rows)} photo(s)…")
    updated = 0

    for row in rows:
        try:
            hits = _rg.search((row.latitude, row.longitude), verbose=False)
            if hits:
                city = hits[0].get("name")
                state = hits[0].get("admin1")
                conn.execute(
                    update(photos)
                    .where(photos.c.hash == row.hash)
                    .values(city=city, state=state)
                )
                print(f"  {row.hash[:12]}… → {city}, {state}")
                updated += 1
        except Exception as e:
            print(f"  {row.hash[:12]}… ERROR: {e}")

    print(f"\nDone. Updated {updated}/{len(rows)} photos.")

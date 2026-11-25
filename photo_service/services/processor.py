import io
import logging
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from photo_service.database import photos
from photo_service.services.storage import write_thumbnail

logger = logging.getLogger(__name__)


def _dms_to_decimal(dms_tuple, ref: str) -> float:
    """Convert a GPS degrees/minutes/seconds tuple to decimal degrees.

    Each element of dms_tuple may be an IFDRational or a (numerator, denominator)
    2-tuple; both are handled.
    """

    def _to_float(val):
        if isinstance(val, (tuple, list)):
            return val[0] / val[1]
        return float(val)

    d = _to_float(dms_tuple[0])
    m = _to_float(dms_tuple[1])
    s = _to_float(dms_tuple[2])
    value = d + m / 60.0 + s / 3600.0
    if ref in ("S", "W"):
        value = -value
    return value


def process_photo(hash: str, db_session, storage_path: Path) -> None:
    """Extract EXIF, generate thumbnail, and mark a photo row as 'ready'.

    Runs in FastAPI BackgroundTasks; never raises — partial failures fall back
    to NULL fields but always set status='ready'.
    """
    taken_at = None
    latitude = None
    longitude = None
    thumbnail_path = None

    try:
        # 1. Query DB for the row
        row = db_session.execute(
            photos.select().where(photos.c.hash == hash)
        ).fetchone()

        if row is None:
            return

        original_filename = row.original_filename or ""
        mime_type = row.mime_type or ""

        # 2. Build path to the original file
        name_lower = original_filename.lower()
        dot_idx = name_lower.rfind(".")
        ext = name_lower[dot_idx:] if dot_idx != -1 else ""
        original_path = storage_path / "originals" / f"{hash}{ext}"

        # 3. Branch on mime type
        if mime_type.startswith("image/"):
            img = None
            try:
                img = Image.open(original_path)
            except Exception:
                logger.exception("Cannot open image for hash %s", hash)

            if img is not None:
                # EXIF extraction — any failure leaves fields as NULL
                try:
                    exif = img._getexif()
                    if exif:
                        # DateTimeOriginal (tag 36867)
                        raw_date = exif.get(36867)
                        if raw_date:
                            try:
                                taken_at = datetime.strptime(
                                    raw_date, "%Y:%m:%d %H:%M:%S"
                                )
                            except (ValueError, TypeError):
                                pass

                        # GPS info (tag 34853)
                        gps_info = exif.get(34853)
                        if gps_info:
                            try:
                                lat_ref = gps_info.get(1)
                                lat_dms = gps_info.get(2)
                                lon_ref = gps_info.get(3)
                                lon_dms = gps_info.get(4)
                                if lat_ref and lat_dms and lon_ref and lon_dms:
                                    latitude = _dms_to_decimal(lat_dms, lat_ref)
                                    longitude = _dms_to_decimal(lon_dms, lon_ref)
                            except Exception:
                                latitude = None
                                longitude = None
                except Exception:
                    pass  # No EXIF or unreadable tags — stay NULL

                # Thumbnail generation — failure leaves thumbnail_path NULL
                try:
                    img.thumbnail((800, 800))
                    img_rgb = img.convert("RGB")
                    buf = io.BytesIO()
                    img_rgb.save(buf, format="JPEG", quality=85)
                    thumbnail_path = write_thumbnail(buf.getvalue(), hash, storage_path)
                except Exception:
                    logger.exception("Thumbnail generation failed for hash %s", hash)
                    thumbnail_path = None

        elif mime_type.startswith("video/"):
            # taken_at from file mtime; no thumbnail for video
            try:
                mtime = original_path.stat().st_mtime
                taken_at = datetime.fromtimestamp(mtime, tz=timezone.utc)
            except Exception:
                pass

        # 4. UPDATE DB row — always reached unless DB query above failed
        db_session.execute(
            photos.update().where(photos.c.hash == hash).values(
                taken_at=taken_at,
                latitude=latitude,
                longitude=longitude,
                thumbnail_path=thumbnail_path,
                status="ready",
            )
        )
        db_session.commit()

    except Exception:
        logger.exception("process_photo failed for hash %s", hash)
        # Best-effort: mark ready even after unexpected failure
        try:
            db_session.execute(
                photos.update().where(photos.c.hash == hash).values(status="ready")
            )
            db_session.commit()
        except Exception:
            pass
    finally:
        db_session.close()

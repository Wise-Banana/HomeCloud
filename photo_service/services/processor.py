import io
import logging
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from photo_service.database import photos
from photo_service.services.storage import write_thumbnail
from photo_service.services.face_processor import scan_faces_for_photo

logger = logging.getLogger(__name__)

try:
    import reverse_geocoder as _rg
    _HAS_REVERSE_GEOCODER = True
except ImportError:
    _rg = None
    _HAS_REVERSE_GEOCODER = False
    logger.warning("reverse_geocoder not installed; GPS coordinates will not be resolved to city/state")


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
    city = None
    state = None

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

                # Face detection — runs locally, never raises
                scan_faces_for_photo(hash, original_path, db_session)

                # No thumbnail for images — gallery serves the original directly

        elif mime_type.startswith("video/"):
            # Try MP4 creation_time metadata first, fall back to mtime
            try:
                probe = subprocess.run(
                    [
                        "ffprobe", "-v", "quiet",
                        "-print_format", "json",
                        "-show_format",
                        str(original_path),
                    ],
                    capture_output=True,
                    timeout=15,
                )
                if probe.returncode == 0:
                    import json as _json
                    fmt = _json.loads(probe.stdout).get("format", {})
                    tags = fmt.get("tags", {})

                    creation_time = tags.get("creation_time")
                    if creation_time:
                        taken_at = datetime.fromisoformat(
                            creation_time.replace("Z", "+00:00")
                        ).replace(tzinfo=None)

                    # ISO 6709 location string e.g. "+37.3861-122.0839+025.000/"
                    loc = tags.get("location") or tags.get("com.apple.quicktime.location.ISO6709")
                    if loc:
                        m = re.match(r"([+-]\d+\.?\d*)([+-]\d+\.?\d*)", loc)
                        if m:
                            latitude = float(m.group(1))
                            longitude = float(m.group(2))
            except Exception:
                logger.exception("ffprobe metadata failed for hash %s", hash)

            if taken_at is None:
                try:
                    mtime = original_path.stat().st_mtime
                    taken_at = datetime.fromtimestamp(mtime, tz=timezone.utc).replace(tzinfo=None)
                except Exception:
                    pass

            # Extract first frame with ffmpeg and overlay a play icon
            try:
                tmp_fd, tmp_path = tempfile.mkstemp(suffix=".jpg")
                os.close(tmp_fd)
                result = subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", str(original_path),
                        "-vframes", "1", "-vf",
                        "scale=800:800:force_original_aspect_ratio=decrease",
                        tmp_path,
                    ],
                    capture_output=True,
                    timeout=30,
                )
                if result.returncode == 0:
                    frame = Image.open(tmp_path).convert("RGBA")
                    w, h = frame.size
                    cx, cy = w // 2, h // 2
                    r = min(w, h) // 5
                    overlay = Image.new("RGBA", frame.size, (0, 0, 0, 0))
                    draw = ImageDraw.Draw(overlay)
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(0, 0, 0, 140))
                    half = int(r * 0.45)
                    draw.polygon(
                        [(cx - half, cy - half), (cx - half, cy + half), (cx + half + half // 2, cy)],
                        fill=(255, 255, 255, 230),
                    )
                    composited = Image.alpha_composite(frame, overlay).convert("RGB")
                    buf = io.BytesIO()
                    composited.save(buf, format="JPEG", quality=85)
                    thumbnail_path = write_thumbnail(buf.getvalue(), hash, storage_path)
            except Exception:
                logger.exception("Video thumbnail failed for hash %s", hash)
                thumbnail_path = None
            finally:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

        # 4. Reverse geocode lat/lon → city, state (fully offline)
        if latitude is not None and longitude is not None and _HAS_REVERSE_GEOCODER:
            try:
                hits = _rg.search((latitude, longitude), verbose=False)
                if hits:
                    city = hits[0].get("name")
                    state = hits[0].get("admin1")
            except Exception:
                pass

        # 5. UPDATE DB row — always reached unless DB query above failed
        db_session.execute(
            photos.update().where(photos.c.hash == hash).values(
                taken_at=taken_at,
                latitude=latitude,
                longitude=longitude,
                thumbnail_path=thumbnail_path,
                city=city,
                state=state,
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

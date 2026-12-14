"""Audio metadata extraction using mutagen.

All public functions catch all exceptions and degrade gracefully —
they never raise. Title falls back to filename stem when tags are absent.
"""
import io
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS: frozenset = frozenset({".mp3", ".m4a", ".m4b", ".mp4"})

_MIME_BY_EXT: Dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".mp4": "audio/mp4",
}


def mime_for_filename(filename: str) -> Optional[str]:
    """Return the MIME type for the given filename based on its extension."""
    ext = Path(filename).suffix.lower()
    return _MIME_BY_EXT.get(ext)


def is_supported_audio(filename: str) -> bool:
    """Return True if the filename has a supported audio extension."""
    ext = Path(filename).suffix.lower()
    return ext in SUPPORTED_EXTENSIONS


def extract_audio_metadata(path: Path, filename: str) -> Dict[str, Any]:
    """Extract metadata from an audio file. Never raises.

    Returns a dict with keys:
        title (str), artist (str|None), album (str|None), year (int|None),
        track_number (int|None), has_cover (bool), has_chapters (bool).

    Title falls back to filename stem when absent in tags.
    All other fields are None when absent.
    """
    stem = Path(filename).stem
    ext = Path(filename).suffix.lower()

    result: Dict[str, Any] = {
        "title": None,
        "artist": None,
        "album": None,
        "year": None,
        "track_number": None,
        "has_cover": False,
        "has_chapters": False,
    }

    try:
        if ext == ".mp3":
            _extract_mp3_metadata(path, result)
        elif ext in {".m4a", ".m4b", ".mp4"}:
            _extract_mp4_metadata(path, result)
    except Exception:
        logger.warning("mutagen parse failure for %s", filename, exc_info=True)

    # Title fallback
    if not result["title"]:
        result["title"] = stem

    return result


def _extract_mp3_metadata(path: Path, result: dict) -> None:
    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        tags = ID3(str(path))
    except ID3NoHeaderError:
        return

    tit2 = tags.get("TIT2")
    tpe1 = tags.get("TPE1")
    talb = tags.get("TALB")
    tdrc = tags.get("TDRC")
    trck = tags.get("TRCK")

    if tit2:
        result["title"] = str(tit2) or None
    if tpe1:
        result["artist"] = str(tpe1) or None
    if talb:
        result["album"] = str(talb) or None
    if tdrc:
        try:
            result["year"] = int(str(tdrc)[:4])
        except (ValueError, TypeError):
            pass
    if trck:
        try:
            result["track_number"] = int(str(trck).split("/")[0])
        except (ValueError, TypeError):
            pass

    # Cover art — any APIC frame
    for key in list(tags.keys()):
        if key.startswith("APIC"):
            result["has_cover"] = True
            break


def _extract_mp4_metadata(path: Path, result: dict) -> None:
    from mutagen.mp4 import MP4

    mp4 = MP4(str(path))
    tags = mp4.tags

    if tags:
        nam = tags.get("\xa9nam")
        art = tags.get("\xa9ART")
        alb = tags.get("\xa9alb")
        day = tags.get("\xa9day")
        trkn = tags.get("trkn")
        covr = tags.get("covr")

        if nam:
            result["title"] = str(nam[0]) or None
        if art:
            result["artist"] = str(art[0]) or None
        if alb:
            result["album"] = str(alb[0]) or None
        if day:
            try:
                result["year"] = int(str(day[0])[:4])
            except (ValueError, TypeError):
                pass
        if trkn:
            try:
                result["track_number"] = int(trkn[0][0])
            except (ValueError, TypeError, IndexError):
                pass
        if covr:
            result["has_cover"] = True

    # Chapters
    try:
        chaps = mp4.chapters
        if chaps:
            result["has_chapters"] = True
    except AttributeError:
        pass


def extract_cover_art(path: Path, dest_path: Path) -> bool:
    """Extract embedded cover art and save as JPEG to dest_path.

    Returns True if cover art was found and saved, False otherwise.
    Never raises.
    """
    ext = path.suffix.lower()
    try:
        if ext == ".mp3":
            return _extract_mp3_cover(path, dest_path)
        elif ext in {".m4a", ".m4b", ".mp4"}:
            return _extract_mp4_cover(path, dest_path)
    except Exception:
        logger.warning("Cover art extraction failed for %s", path, exc_info=True)
    return False


def _extract_mp3_cover(path: Path, dest_path: Path) -> bool:
    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        tags = ID3(str(path))
    except ID3NoHeaderError:
        return False

    for key in list(tags.keys()):
        if key.startswith("APIC"):
            img_data = tags[key].data
            _save_as_jpeg(img_data, dest_path)
            return True
    return False


def _extract_mp4_cover(path: Path, dest_path: Path) -> bool:
    from mutagen.mp4 import MP4

    mp4 = MP4(str(path))
    tags = mp4.tags
    if not tags:
        return False

    covr = tags.get("covr")
    if not covr:
        return False

    img_data = bytes(covr[0])
    _save_as_jpeg(img_data, dest_path)
    return True


def _save_as_jpeg(img_data: bytes, dest_path: Path) -> None:
    from PIL import Image

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.open(io.BytesIO(img_data)).convert("RGB")
    img.save(str(dest_path), format="JPEG", quality=85)


def extract_chapters(path: Path) -> List[Dict[str, Any]]:
    """Extract chapter markers from an M4B/MP4 file.

    Returns a list of dicts with keys: number (int), title (str), start_ms (int).
    Returns an empty list if no chapters are found or on any error.
    Never raises, never fabricates data.
    """
    ext = path.suffix.lower()
    if ext not in {".m4a", ".m4b", ".mp4"}:
        return []

    try:
        from mutagen.mp4 import MP4

        mp4 = MP4(str(path))
        chaps = mp4.chapters
        if not chaps:
            return []

        result = []
        for i, ch in enumerate(chaps):
            result.append({
                "number": i,
                "title": str(ch.title) if ch.title else f"Chapter {i + 1}",
                "start_ms": int(ch.start * 1000),
            })
        return result

    except (AttributeError, Exception):
        logger.warning("Chapter extraction failed for %s", path, exc_info=True)
        return []

"""Music / audiobook library router.

Routes:
  GET  /music                     — browse page (two tabs: Music, Audiobooks)
  POST /audio/upload              — multi-file upload with category
  GET  /audio/{hash}/download     — download original file
  GET  /audio/{hash}/cover        — serve JPEG cover art
  POST /audio/{hash}/metadata     — edit title/artist/album/category
  DELETE /audio/{hash}            — delete file and DB record
"""
import io
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from photo_service import config
from photo_service.database import audio_chapters, audio_files, get_db
from photo_service.services.audio_processor import (
    extract_audio_metadata,
    extract_chapters,
    extract_cover_art,
    is_supported_audio,
    mime_for_filename,
)
from photo_service.services.hasher import sha256_bytes

router = APIRouter()
logger = logging.getLogger(__name__)

# 2 GB hard limit — monkeypatch in tests to exercise rejection with small files
_MAX_BYTES: int = 2_147_483_648
_CHUNK: int = 1_048_576  # 1 MB read chunks


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _storage() -> Path:
    return Path(config.STORAGE_PATH)


def _audio_original_path(hash_val: str, ext: str) -> Path:
    return _storage() / "audio" / "originals" / f"{hash_val}{ext}"


def _audio_cover_path(hash_val: str) -> Path:
    return _storage() / "audio" / "covers" / f"{hash_val}.jpg"


def _ms_to_timestamp(ms: int) -> str:
    """Format milliseconds as HH:MM:SS or MM:SS."""
    total_seconds = ms // 1000
    h = total_seconds // 3600
    m = (total_seconds % 3600) // 60
    s = total_seconds % 60
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _esc(text: str) -> str:
    """HTML-escape a string."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ---------------------------------------------------------------------------
# HTML builders
# ---------------------------------------------------------------------------


def _cover_img_html(hash_val: str, has_cover: int, size: int = 60) -> str:
    if has_cover:
        return (
            f'<img src="/audio/{hash_val}/cover" alt="cover" '
            f'style="width:{size}px;height:{size}px;object-fit:cover;border-radius:3px;'
            f'flex-shrink:0;background:#333">'
        )
    return (
        f'<div style="width:{size}px;height:{size}px;border-radius:3px;background:#2a2a2a;'
        f'display:flex;align-items:center;justify-content:center;flex-shrink:0;font-size:1.4rem">'
        f"&#9835;</div>"
    )


def _build_music_tab(rows) -> str:
    if not rows:
        return '<p style="color:#888;padding:1rem 0">No music yet. Upload some files above.</p>'

    # Group: artist -> album -> [rows]
    groups: dict = defaultdict(lambda: defaultdict(list))
    for row in rows:
        artist = row.artist or "(Unknown Artist)"
        album = row.album or "(Unknown Album)"
        groups[artist][album].append(row)

    html = []
    for artist in sorted(groups):
        html.append(f'<div class="artist-group">')
        html.append(f'<h2 class="group-heading">{_esc(artist)}</h2>')
        for album in sorted(groups[artist]):
            album_rows = sorted(
                groups[artist][album],
                key=lambda r: (r.track_number or 9999, r.title or ""),
            )
            # Pick cover from first track that has one
            cover_hash = next(
                (r.hash for r in album_rows if r.has_cover_art), None
            )
            first = album_rows[0]
            html.append('<div class="album-block">')
            html.append('<div class="album-header">')
            if cover_hash:
                html.append(_cover_img_html(cover_hash, 1, 56))
            else:
                html.append(_cover_img_html(first.hash, 0, 56))
            html.append(f'<div><strong>{_esc(album)}</strong>')
            if first.year:
                html.append(f' <span style="color:#888;font-size:.85rem">({first.year})</span>')
            html.append("</div></div>")  # album-header

            html.append('<ol class="track-list">')
            for row in album_rows:
                track_num = f"{row.track_number}. " if row.track_number else ""
                title = _esc(row.title or row.original_filename)
                dl_url = f"/audio/{row.hash}/download"
                del_js = f"deleteAudio('{row.hash}', this)"
                h = row.hash
                t_val = _esc(row.title or "")
                ar_val = _esc(row.artist or "")
                al_val = _esc(row.album or "")
                html.append(
                    f'<li class="track-item" style="flex-wrap:wrap">'
                    f'<span class="track-name">{track_num}{title}</span>'
                    f'<div class="track-actions">'
                    f'<a href="{dl_url}" class="btn-dl">&#8681; Download</a>'
                    f'<button class="btn-sm" onclick="toggleEditForm(\'{h}\')">Edit</button>'
                    f'<button class="btn-sm btn-del" onclick="{del_js}">Delete</button>'
                    f"</div>"
                    f'<div id="edit-{h}" style="display:none;width:100%;margin-top:.4rem;display:none">'
                    f'<input id="et-{h}" value="{t_val}" placeholder="Title" class="edit-inp">'
                    f'<input id="ear-{h}" value="{ar_val}" placeholder="Artist" class="edit-inp">'
                    f'<input id="eal-{h}" value="{al_val}" placeholder="Album" class="edit-inp">'
                    f'<button class="btn-sm" onclick="submitEdit(\'{h}\')">Save</button>'
                    f'<button class="btn-sm" onclick="toggleEditForm(\'{h}\')">Cancel</button>'
                    f"</div></li>"
                )
            html.append("</ol>")
            html.append("</div>")  # album-block
        html.append("</div>")  # artist-group

    return "\n".join(html)


def _build_audiobooks_tab(rows, chapters_map: dict) -> str:
    if not rows:
        return '<p style="color:#888;padding:1rem 0">No audiobooks yet. Upload some files above.</p>'

    # Group: author (artist) -> book (album) -> [rows]
    groups: dict = defaultdict(lambda: defaultdict(list))
    for row in rows:
        author = row.artist or "(Unknown Author)"
        book = row.album or row.title or "(Unknown Book)"
        groups[author][book].append(row)

    html = []
    for author in sorted(groups):
        html.append('<div class="artist-group">')
        html.append(f'<h2 class="group-heading">{_esc(author)}</h2>')
        for book in sorted(groups[author]):
            book_rows = groups[author][book]
            row = book_rows[0]  # typically one file per book
            chaps = chapters_map.get(row.hash, [])
            dl_url = f"/audio/{row.hash}/download"
            del_js = f"deleteAudio('{row.hash}', this)"

            html.append('<div class="album-block">')
            html.append('<div class="album-header">')
            html.append(_cover_img_html(row.hash, row.has_cover_art, 72))
            html.append(
                f'<div style="flex:1;min-width:0">'
                f'<strong style="font-size:1rem">{_esc(book)}</strong><br>'
                f'<span style="color:#aaa;font-size:.85rem">{_esc(author)}</span>'
            )
            if row.year:
                html.append(
                    f'<span style="color:#888;font-size:.85rem"> · {row.year}</span>'
                )
            t_val = _esc(row.title or "")
            ar_val = _esc(row.artist or "")
            al_val = _esc(row.album or "")
            html.append(
                f'<div style="margin-top:.5rem;display:flex;gap:.5rem;flex-wrap:wrap">'
                f'<a href="{dl_url}" class="btn-dl">&#8681; Download</a>'
                f'<button class="btn-sm" onclick="toggleEditForm(\'{row.hash}\')">Edit</button>'
                f'<button class="btn-sm btn-del" onclick="{del_js}">Delete</button>'
                f"</div>"
                f'<div id="edit-{row.hash}" style="display:none;margin-top:.4rem">'
                f'<input id="et-{row.hash}" value="{t_val}" placeholder="Title" class="edit-inp">'
                f'<input id="ear-{row.hash}" value="{ar_val}" placeholder="Author" class="edit-inp">'
                f'<input id="eal-{row.hash}" value="{al_val}" placeholder="Book title" class="edit-inp">'
                f'<button class="btn-sm" onclick="submitEdit(\'{row.hash}\')">Save</button>'
                f'<button class="btn-sm" onclick="toggleEditForm(\'{row.hash}\')">Cancel</button>'
                f"</div></div>"
            )
            html.append("</div>")  # album-header

            if chaps:
                uid = row.hash[:8]
                html.append(
                    f'<details class="chap-details"><summary>Chapters ({len(chaps)})</summary>'
                    f'<ol class="chap-list">'
                )
                for ch in chaps:
                    ts = _ms_to_timestamp(ch.start_ms)
                    html.append(
                        f'<li><span class="chap-ts">{ts}</span> {_esc(ch.title or "")}</li>'
                    )
                html.append("</ol></details>")
            elif row.has_chapters:
                html.append(
                    '<p style="color:#888;font-size:.85rem;margin:.4rem 0">Chapter data unavailable.</p>'
                )

            html.append("</div>")  # album-block
        html.append("</div>")  # artist-group

    return "\n".join(html)


def _build_music_page(music_rows, audiobook_rows, chapters_map: dict) -> str:
    music_tab_content = _build_music_tab(music_rows)
    audiobooks_tab_content = _build_audiobooks_tab(audiobook_rows, chapters_map)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>HomeCloud Music</title>
<style>
*{{box-sizing:border-box}}
body{{font-family:sans-serif;margin:0;padding:1rem;background:#111;color:#eee}}
h1{{margin-top:0}}
a{{color:#4a9fd4;text-decoration:none}}
a:hover{{text-decoration:underline}}
button{{padding:.4rem .8rem;cursor:pointer;border:none;border-radius:4px;background:#333;color:#eee}}
button:hover{{background:#444}}
.btn-sm{{padding:.25rem .55rem;font-size:.8rem}}
.btn-del{{background:#5a2020}}
.btn-del:hover{{background:#7a2a2a}}
.btn-dl{{display:inline-block;padding:.25rem .6rem;background:#1a3a5a;border-radius:4px;font-size:.85rem;color:#7ac;text-decoration:none;border:1px solid #2a4a6a}}
.btn-dl:hover{{background:#2a4a7a;text-decoration:none}}
/* Upload */
#upload-form{{margin-bottom:.75rem;display:flex;gap:.5rem;align-items:center;flex-wrap:wrap}}
#upload-results{{margin-bottom:.75rem;font-size:.9rem}}
.ur-ok{{color:#8f8}}.ur-dup{{color:#fa0}}.ur-err{{color:#f88}}
/* Tabs */
.tab-bar{{display:flex;gap:.5rem;margin-bottom:1rem;border-bottom:1px solid #333;padding-bottom:.5rem}}
.tab-btn{{background:none;border:none;color:#aaa;font-size:1rem;padding:.4rem .8rem;cursor:pointer;border-radius:4px 4px 0 0}}
.tab-btn.active{{background:#222;color:#eee;border-bottom:2px solid #4a9fd4}}
.tab-btn:hover:not(.active){{background:#1a1a1a;color:#ccc}}
.tab-pane{{display:none}}
.tab-pane.active{{display:block}}
/* Groups */
.artist-group{{margin-bottom:1.5rem}}
.group-heading{{font-size:1rem;color:#aaa;margin:0 0 .5rem 0;text-transform:uppercase;letter-spacing:.05em}}
.album-block{{background:#1a1a1a;border-radius:6px;padding:.75rem;margin-bottom:.75rem;border:1px solid #2a2a2a}}
.album-header{{display:flex;align-items:flex-start;gap:.75rem;margin-bottom:.5rem}}
/* Tracks */
.track-list{{margin:0;padding:0 0 0 1rem;list-style:none}}
.track-item{{display:flex;align-items:center;justify-content:space-between;padding:.3rem 0;border-bottom:1px solid #252525;gap:.5rem}}
.track-item:last-child{{border-bottom:none}}
.track-name{{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.9rem}}
.track-actions{{display:flex;gap:.4rem;flex-shrink:0}}
/* Chapters */
.chap-details{{margin-top:.5rem}}
.chap-details summary{{cursor:pointer;color:#aaa;font-size:.85rem;padding:.2rem 0;user-select:none}}
.chap-list{{margin:.4rem 0 0 0;padding:0 0 0 1rem;list-style:none}}
.chap-list li{{font-size:.8rem;padding:.2rem 0;color:#ccc;display:flex;gap:.5rem}}
.chap-ts{{color:#888;min-width:3.5rem;font-variant-numeric:tabular-nums}}
/* Nav */
.nav-row{{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:.5rem;margin-bottom:.75rem}}
select{{background:#333;color:#eee;border:1px solid #555;border-radius:4px;padding:.35rem .6rem}}
/* Inline edit */
.edit-inp{{background:#1e1e1e;color:#eee;border:1px solid #444;border-radius:3px;padding:.25rem .4rem;font-size:.8rem;margin-right:.3rem;width:9rem}}
</style>
</head>
<body>
<div class="nav-row">
  <h1 style="margin:0">HomeCloud Music</h1>
  <div style="display:flex;gap:.5rem">
    <button onclick="window.location='/gallery'">Photos</button>
  </div>
</div>

<form id="upload-form">
  <input id="file-input" type="file" multiple accept=".mp3,.m4a,.m4b,.mp4">
  <select id="category-select">
    <option value="music">Music</option>
    <option value="audiobook">Audiobook</option>
  </select>
  <button type="submit">Upload</button>
</form>
<div id="upload-results"></div>

<div class="tab-bar">
  <button class="tab-btn active" onclick="showTab('music', this)">Music</button>
  <button class="tab-btn" onclick="showTab('audiobooks', this)">Audiobooks</button>
</div>

<div id="tab-music" class="tab-pane active">
{music_tab_content}
</div>
<div id="tab-audiobooks" class="tab-pane">
{audiobooks_tab_content}
</div>

<script>
function showTab(name, btn) {{
  document.querySelectorAll('.tab-pane').forEach(function(p) {{ p.classList.remove('active'); }});
  document.querySelectorAll('.tab-btn').forEach(function(b) {{ b.classList.remove('active'); }});
  document.getElementById('tab-' + name).classList.add('active');
  btn.classList.add('active');
}}

document.getElementById('upload-form').addEventListener('submit', function(e) {{
  e.preventDefault();
  var files = document.getElementById('file-input').files;
  if (!files.length) return;
  var category = document.getElementById('category-select').value;
  var fd = new FormData();
  for (var i = 0; i < files.length; i++) {{ fd.append('files', files[i]); }}
  fd.append('category', category);
  var out = document.getElementById('upload-results');
  out.innerHTML = 'Uploading…';
  fetch('/audio/upload', {{ method: 'POST', body: fd }})
    .then(function(r) {{ return r.json(); }})
    .then(function(data) {{
      var html = '';
      (data.results || []).forEach(function(r) {{
        if (r.error) {{
          html += '<div class="ur-err">' + (r.filename || 'file') + ': ' + r.error + '</div>';
        }} else if (r.stored === false) {{
          html += '<div class="ur-dup">' + r.filename + ': duplicate</div>';
        }} else {{
          html += '<div class="ur-ok">' + r.filename + ': stored</div>';
        }}
      }});
      out.innerHTML = html || 'Done.';
      window.location.reload();
    }})
    .catch(function(err) {{ out.innerHTML = 'Upload failed: ' + err; }});
}});

function deleteAudio(hash, btn) {{
  if (!confirm('Delete this file? This cannot be undone.')) return;
  fetch('/audio/' + hash, {{ method: 'DELETE' }})
    .then(function(r) {{
      if (r.ok) {{
        var block = btn.closest('.track-item') || btn.closest('.album-block');
        if (block) block.remove();
      }} else {{
        r.json().then(function(d) {{ alert(d.error || 'Delete failed'); }});
      }}
    }})
    .catch(function(err) {{ alert('Delete failed: ' + err); }});
}}

function toggleEditForm(hash) {{
  var el = document.getElementById('edit-' + hash);
  if (!el) return;
  el.style.display = el.style.display === 'none' ? 'flex' : 'none';
}}

function submitEdit(hash) {{
  var title = (document.getElementById('et-' + hash) || {{}}).value || '';
  var artist = (document.getElementById('ear-' + hash) || {{}}).value || '';
  var album = (document.getElementById('eal-' + hash) || {{}}).value || '';
  fetch('/audio/' + hash + '/metadata', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{title: title, artist: artist, album: album}})
  }}).then(function(r) {{
    if (r.ok) {{ window.location.reload(); }}
    else {{ r.json().then(function(d) {{ alert(d.error || 'Edit failed'); }}); }}
  }}).catch(function(err) {{ alert('Edit failed: ' + err); }});
}}
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("/music", response_class=HTMLResponse)
async def music_page(db: Session = Depends(get_db)):
    music_rows = db.execute(
        select(audio_files)
        .where(audio_files.c.category == "music")
        .order_by(audio_files.c.artist, audio_files.c.album, audio_files.c.track_number, audio_files.c.title)
    ).fetchall()

    audiobook_rows = db.execute(
        select(audio_files)
        .where(audio_files.c.category == "audiobook")
        .order_by(audio_files.c.artist, audio_files.c.album, audio_files.c.title)
    ).fetchall()

    # Fetch chapters for all audiobooks
    chapters_map: dict = {}
    for row in audiobook_rows:
        if row.has_chapters:
            chaps = db.execute(
                select(audio_chapters)
                .where(audio_chapters.c.file_hash == row.hash)
                .order_by(audio_chapters.c.chapter_number)
            ).fetchall()
            chapters_map[row.hash] = chaps

    html = _build_music_page(music_rows, audiobook_rows, chapters_map)
    return HTMLResponse(content=html, status_code=200)


@router.post("/audio/upload")
async def upload_audio(
    files: List[UploadFile] = File(...),
    category: str = Form(default="music"),
    db: Session = Depends(get_db),
):
    results = []
    stored_count = 0
    error_count = 0

    for file in files:
        filename = file.filename or "unknown"

        # Validate category per file so the error appears in the batch result
        if category not in ("music", "audiobook"):
            results.append(
                {"filename": filename, "error": f"Invalid category '{category}': must be 'music' or 'audiobook'"}
            )
            error_count += 1
            continue

        # Validate by extension (not browser Content-Type)
        if not is_supported_audio(filename):
            ext = Path(filename).suffix.lower() or "(no extension)"
            results.append(
                {"filename": filename, "error": f"Unsupported file type: {ext}"}
            )
            error_count += 1
            continue

        # Read in chunks, enforcing 2 GB limit
        buf = io.BytesIO()
        total_bytes = 0
        exceeded = False
        while True:
            chunk = await file.read(_CHUNK)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > _MAX_BYTES:
                exceeded = True
                break
            buf.write(chunk)

        if exceeded:
            results.append(
                {"filename": filename, "error": "File exceeds the 2 GB size limit"}
            )
            error_count += 1
            continue

        if total_bytes == 0:
            results.append({"filename": filename, "error": "Empty file"})
            error_count += 1
            continue

        data = buf.getvalue()
        hash_val = sha256_bytes(data)

        # Duplicate check
        existing = db.execute(
            audio_files.select().where(audio_files.c.hash == hash_val)
        ).fetchone()
        if existing is not None:
            results.append({"filename": filename, "hash": hash_val, "stored": False})
            continue

        # Determine extension and MIME type from filename
        ext = Path(filename).suffix.lower()
        mime_type = mime_for_filename(filename) or "audio/mpeg"

        # Write original to disk
        orig_dir = _storage() / "audio" / "originals"
        try:
            orig_dir.mkdir(parents=True, exist_ok=True)
            orig_path = orig_dir / f"{hash_val}{ext}"
            orig_path.write_bytes(data)
        except Exception as exc:
            results.append({"filename": filename, "error": str(exc)})
            error_count += 1
            continue

        # Extract metadata (graceful — never raises)
        meta = extract_audio_metadata(orig_path, filename)

        # Extract cover art
        has_cover = False
        if meta["has_cover"]:
            cover_path = _audio_cover_path(hash_val)
            has_cover = extract_cover_art(orig_path, cover_path)

        # Insert DB record
        db.execute(
            audio_files.insert().values(
                hash=hash_val,
                original_filename=filename,
                mime_type=mime_type,
                size_bytes=total_bytes,
                category=category,
                title=meta["title"],
                artist=meta["artist"],
                album=meta["album"],
                year=meta["year"],
                track_number=meta["track_number"],
                has_cover_art=1 if has_cover else 0,
                has_chapters=0,  # updated below if chapters found
                uploaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
                status="ready",
            )
        )
        db.commit()

        # Extract and store chapters
        has_chapters = False
        if meta["has_chapters"]:
            chaps = extract_chapters(orig_path)
            if chaps:
                has_chapters = True
                for ch in chaps:
                    db.execute(
                        audio_chapters.insert().values(
                            file_hash=hash_val,
                            chapter_number=ch["number"],
                            title=ch["title"],
                            start_ms=ch["start_ms"],
                        )
                    )
                db.execute(
                    audio_files.update()
                    .where(audio_files.c.hash == hash_val)
                    .values(has_chapters=1)
                )
                db.commit()

        results.append(
            {
                "filename": filename,
                "hash": hash_val,
                "stored": True,
                "category": category,
                "title": meta["title"],
                "artist": meta["artist"],
                "album": meta["album"],
                "has_cover": has_cover,
                "has_chapters": has_chapters,
            }
        )
        stored_count += 1

    return JSONResponse(
        {
            "processed": len(results),
            "stored": stored_count,
            "errors": error_count,
            "results": results,
        }
    )


@router.get("/audio/{hash}/download")
async def download_audio(hash: str, db: Session = Depends(get_db)):
    row = db.execute(
        audio_files.select().where(audio_files.c.hash == hash)
    ).fetchone()
    if row is None:
        return JSONResponse({"error": "Not found"}, status_code=404)

    ext = Path(row.original_filename).suffix.lower()
    file_path = _audio_original_path(hash, ext)
    if not file_path.exists():
        return JSONResponse({"error": "File not found on disk"}, status_code=404)

    return FileResponse(
        path=str(file_path),
        media_type=row.mime_type or "application/octet-stream",
        filename=row.original_filename,
    )


@router.get("/audio/{hash}/cover")
async def serve_cover(hash: str, db: Session = Depends(get_db)):
    row = db.execute(
        audio_files.select().where(audio_files.c.hash == hash)
    ).fetchone()
    if row is None or not row.has_cover_art:
        return Response(status_code=404)

    cover_path = _audio_cover_path(hash)
    if not cover_path.exists():
        return Response(status_code=404)

    return FileResponse(path=str(cover_path), media_type="image/jpeg")


@router.post("/audio/{hash}/metadata")
async def edit_metadata(hash: str, request: Request, db: Session = Depends(get_db)):
    try:
        request_body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON in request body"}, status_code=400)
    row = db.execute(
        audio_files.select().where(audio_files.c.hash == hash)
    ).fetchone()
    if row is None:
        return JSONResponse({"error": "Not found"}, status_code=404)

    allowed = {"title", "artist", "album", "year", "track_number", "category"}
    updates = {k: v for k, v in request_body.items() if k in allowed}

    if "category" in updates and updates["category"] not in ("music", "audiobook"):
        return JSONResponse(
            {"error": "category must be 'music' or 'audiobook'"}, status_code=400
        )

    if updates:
        db.execute(
            audio_files.update().where(audio_files.c.hash == hash).values(**updates)
        )
        db.commit()

    updated = db.execute(
        audio_files.select().where(audio_files.c.hash == hash)
    ).fetchone()
    return JSONResponse({"hash": hash, "title": updated.title, "artist": updated.artist,
                         "album": updated.album, "category": updated.category})


@router.delete("/audio/{hash}")
async def delete_audio(hash: str, db: Session = Depends(get_db)):
    row = db.execute(
        audio_files.select().where(audio_files.c.hash == hash)
    ).fetchone()
    if row is None:
        return JSONResponse({"error": "Not found"}, status_code=404)

    # Delete original file
    ext = Path(row.original_filename).suffix.lower()
    orig_path = _audio_original_path(hash, ext)
    try:
        if orig_path.exists():
            orig_path.unlink()
    except Exception:
        logger.warning("Could not delete original file for hash %s", hash, exc_info=True)

    # Delete cover art
    cover_path = _audio_cover_path(hash)
    try:
        if cover_path.exists():
            cover_path.unlink()
    except Exception:
        logger.warning("Could not delete cover art for hash %s", hash, exc_info=True)

    # Delete chapters
    db.execute(audio_chapters.delete().where(audio_chapters.c.file_hash == hash))

    # Delete main record
    db.execute(audio_files.delete().where(audio_files.c.hash == hash))
    db.commit()

    return JSONResponse({"deleted": hash})

"""Faces router — person management, face crops, and per-photo face corrections."""
import io
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

import photo_service.config as config
from photo_service.database import (
    face_embeddings,
    get_db,
    persons,
    photo_tags,
    photos,
    tags,
)
from PIL import Image

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class NameBody(BaseModel):
    name: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _original_path(photo_row) -> Path:
    name_lower = (photo_row.original_filename or "").lower()
    dot_idx = name_lower.rfind(".")
    ext = name_lower[dot_idx:] if dot_idx != -1 else ""
    return Path(config.STORAGE_PATH) / "originals" / f"{photo_row.hash}{ext}"


def _get_or_create_tag(tag_name: str, db: Session) -> int:
    tag_row = db.execute(tags.select().where(tags.c.name == tag_name)).fetchone()
    if tag_row is None:
        result = db.execute(tags.insert().values(name=tag_name))
        return result.inserted_primary_key[0]
    return tag_row.id


def _attach_tag(photo_hash: str, tag_id: int, db: Session) -> None:
    existing = db.execute(
        photo_tags.select().where(
            photo_tags.c.photo_hash == photo_hash,
            photo_tags.c.tag_id == tag_id,
        )
    ).fetchone()
    if existing is None:
        db.execute(photo_tags.insert().values(photo_hash=photo_hash, tag_id=tag_id))


def _detach_tag_from_photo(photo_hash: str, tag_id: int, db: Session) -> None:
    db.execute(
        photo_tags.delete().where(
            photo_tags.c.photo_hash == photo_hash,
            photo_tags.c.tag_id == tag_id,
        )
    )


def _person_hashes(person_id: int, db: Session) -> list:
    rows = db.execute(
        select(face_embeddings.c.photo_hash)
        .where(face_embeddings.c.person_id == person_id)
        .distinct()
    ).fetchall()
    return [r.photo_hash for r in rows]


def _apply_name_tag_to_all(person_id: int, tag_name: str, db: Session) -> None:
    """Create/reuse ``tag_name`` and attach it to every photo of ``person_id``."""
    tag_id = _get_or_create_tag(tag_name, db)
    for ph in _person_hashes(person_id, db):
        _attach_tag(ph, tag_id, db)


def _remove_name_tag_from_all(person_id: int, tag_name: str, db: Session) -> None:
    """Remove ``tag_name`` from every photo of ``person_id``."""
    tag_row = db.execute(tags.select().where(tags.c.name == tag_name)).fetchone()
    if tag_row is None:
        return
    for ph in _person_hashes(person_id, db):
        _detach_tag_from_photo(ph, tag_row.id, db)


# ---------------------------------------------------------------------------
# GET /faces — faces management page
# ---------------------------------------------------------------------------

@router.get("/faces", response_class=HTMLResponse)
async def faces_page(db: Session = Depends(get_db)):
    all_persons = db.execute(select(persons).order_by(persons.c.id)).fetchall()

    persons_html = ""
    for person in all_persons:
        face_rows = db.execute(
            select(face_embeddings)
            .where(face_embeddings.c.person_id == person.id)
            .limit(6)
        ).fetchall()

        crops_html = "".join(
            f'<img src="/faces/crops/{f.photo_hash}/{f.id}" alt="face" '
            f'style="width:80px;height:80px;object-fit:cover;border-radius:4px;margin:.2rem">'
            for f in face_rows
        )
        if not crops_html:
            crops_html = '<span style="color:#666;font-size:.85rem">No face crops yet</span>'

        person_name_val = (person.name or "").replace('"', "&quot;")

        merge_options = '<option value="">— pick person —</option>'
        for other in all_persons:
            if other.id == person.id:
                continue
            other_label = (other.name or f"Unnamed #{other.id}").replace("<", "&lt;").replace('"', "&quot;")
            merge_options += f'<option value="{other.id}">{other_label}</option>'

        see_all = ""
        if person.name:
            encoded = quote(person.name, safe="")
            see_all = (
                f'<a href="/gallery?tag={encoded}" '
                f'style="font-size:.8rem;color:#8af;white-space:nowrap">See all photos →</a>'
            )

        persons_html += f"""
<div class="person-card" id="person-{person.id}">
  <div style="display:flex;flex-wrap:wrap;gap:.2rem;min-height:88px;align-items:center">
    {crops_html}
  </div>
  <div style="margin-top:.5rem;display:flex;gap:.4rem;align-items:center;flex-wrap:wrap">
    <input type="text" class="name-input" value="{person_name_val}"
      placeholder="Name this person…"
      style="background:#222;color:#eee;border:1px solid #555;border-radius:4px;
             padding:.3rem .5rem;font-size:.85rem;flex:1;min-width:120px">
    <button onclick="saveName({person.id}, this)">Save</button>
    {see_all}
  </div>
  <div style="margin-top:.4rem;display:flex;gap:.4rem;align-items:center;flex-wrap:wrap">
    <select id="merge-sel-{person.id}"
      style="background:#222;color:#eee;border:1px solid #555;border-radius:4px;
             padding:.3rem .5rem;font-size:.85rem">
      {merge_options}
    </select>
    <button onclick="mergePerson({person.id})">Merge into…</button>
    <button class="btn-danger" onclick="deletePerson({person.id})">Delete</button>
  </div>
</div>"""

    if not all_persons:
        persons_html = (
            '<p style="color:#888">No persons found yet. '
            "Upload photos with faces to get started.</p>"
        )

    return HTMLResponse(
        content=f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>HomeCloud Faces</title>
<style>
*{{box-sizing:border-box}}
body{{font-family:sans-serif;margin:0;padding:1rem;background:#111;color:#eee}}
h1{{margin-top:0}}
a{{color:#8af;text-decoration:none}}
.person-card{{background:#1a1a1a;border:1px solid #333;border-radius:6px;
              padding:.75rem;margin-bottom:.75rem}}
button{{padding:.35rem .7rem;cursor:pointer;border:none;border-radius:4px;
        background:#333;color:#eee;font-size:.85rem}}
button:hover{{background:#444}}
.btn-danger{{background:#7a2020}}
.btn-danger:hover{{background:#c0392b}}
</style>
</head>
<body>
<div style="display:flex;align-items:center;gap:1rem;margin-bottom:1rem">
  <h1 style="margin:0">Faces</h1>
  <a href="/gallery">← Gallery</a>
</div>
<div id="persons-container">
{persons_html}
</div>

<script>
function saveName(personId, btn) {{
  var card = document.getElementById('person-' + personId);
  var input = card.querySelector('.name-input');
  var name = input.value.trim();
  fetch('/persons/' + personId + '/name', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{name: name}})
  }}).then(function(r) {{ return r.json(); }}).then(function(data) {{
    if (data.error) {{ alert(data.error); return; }}
    window.location.reload();
  }});
}}
function mergePerson(sourceId) {{
  var sel = document.getElementById('merge-sel-' + sourceId);
  var targetId = sel.value;
  if (!targetId) {{ alert('Pick a person to merge into first.'); return; }}
  if (!confirm('Merge this person into the selected one? This cannot be undone.')) return;
  fetch('/persons/' + sourceId + '/merge/' + targetId, {{method: 'POST'}})
    .then(function(r) {{ return r.json(); }}).then(function(data) {{
      if (data.error) {{ alert(data.error); return; }}
      window.location.reload();
    }}).catch(function(err) {{ alert('Merge failed: ' + err); }});
}}
function deletePerson(personId) {{
  if (!confirm('Delete this person and remove their tag from all photos?')) return;
  fetch('/persons/' + personId, {{method: 'DELETE'}})
    .then(function(r) {{ return r.json(); }}).then(function() {{
      window.location.reload();
    }}).catch(function(err) {{ alert('Delete failed: ' + err); }});
}}
</script>
</body>
</html>""",
        status_code=200,
    )


# ---------------------------------------------------------------------------
# POST /persons/{id}/name — set a name + create/apply tag to all photos
# ---------------------------------------------------------------------------

@router.post("/persons/{person_id}/name")
async def name_person(person_id: int, body: NameBody, db: Session = Depends(get_db)):
    person_row = db.execute(persons.select().where(persons.c.id == person_id)).fetchone()
    if person_row is None:
        return JSONResponse(status_code=404, content={"error": "person not found"})

    name = body.name.strip()
    if not name:
        return JSONResponse(status_code=400, content={"error": "name required"})

    # Remove old tag association when renaming
    if person_row.name and person_row.name != name:
        _remove_name_tag_from_all(person_id, person_row.name, db)

    db.execute(persons.update().where(persons.c.id == person_id).values(name=name))
    _apply_name_tag_to_all(person_id, name, db)
    db.commit()
    return JSONResponse(content={"person_id": person_id, "name": name})


# ---------------------------------------------------------------------------
# DELETE /persons/{id} — delete person + remove their tag from photos
# ---------------------------------------------------------------------------

@router.delete("/persons/{person_id}")
async def delete_person(person_id: int, db: Session = Depends(get_db)):
    person_row = db.execute(persons.select().where(persons.c.id == person_id)).fetchone()
    if person_row is None:
        return JSONResponse(status_code=404, content={"error": "person not found"})

    if person_row.name:
        _remove_name_tag_from_all(person_id, person_row.name, db)

    db.execute(face_embeddings.delete().where(face_embeddings.c.person_id == person_id))
    db.execute(persons.delete().where(persons.c.id == person_id))
    db.commit()
    return JSONResponse(content={"deleted": True, "person_id": person_id})


# ---------------------------------------------------------------------------
# POST /persons/{id}/merge/{target_id} — merge source into target
# ---------------------------------------------------------------------------

@router.post("/persons/{person_id}/merge/{target_id}")
async def merge_persons(person_id: int, target_id: int, db: Session = Depends(get_db)):
    if person_id == target_id:
        return JSONResponse(status_code=400, content={"error": "cannot merge person with itself"})

    source_row = db.execute(persons.select().where(persons.c.id == person_id)).fetchone()
    target_row = db.execute(persons.select().where(persons.c.id == target_id)).fetchone()

    if source_row is None:
        return JSONResponse(status_code=404, content={"error": "source person not found"})
    if target_row is None:
        return JSONResponse(status_code=404, content={"error": "target person not found"})

    # Remove source's tag from their photos (before moving embeddings)
    if source_row.name:
        _remove_name_tag_from_all(person_id, source_row.name, db)

    # Move all embeddings to target
    db.execute(
        face_embeddings.update()
        .where(face_embeddings.c.person_id == person_id)
        .values(person_id=target_id)
    )

    # Delete source person
    db.execute(persons.delete().where(persons.c.id == person_id))

    # Re-apply target's tag to all photos (now includes moved embeddings)
    if target_row.name:
        _apply_name_tag_to_all(target_id, target_row.name, db)

    db.commit()
    return JSONResponse(content={"merged": True, "source_id": person_id, "target_id": target_id})


# ---------------------------------------------------------------------------
# GET /faces/crops/{photo_hash}/{face_id} — 150×150 JPEG crop on-the-fly
# ---------------------------------------------------------------------------

@router.get("/faces/crops/{photo_hash}/{face_id}")
async def face_crop(photo_hash: str, face_id: int, db: Session = Depends(get_db)):
    face_row = db.execute(
        face_embeddings.select().where(face_embeddings.c.id == face_id)
    ).fetchone()
    if face_row is None or face_row.photo_hash != photo_hash:
        raise HTTPException(status_code=404, detail="Face not found")

    photo_row = db.execute(photos.select().where(photos.c.hash == photo_hash)).fetchone()
    if photo_row is None:
        raise HTTPException(status_code=404, detail="Photo not found")

    original = _original_path(photo_row)
    try:
        img = Image.open(original).convert("RGB")
        top = max(0, face_row.bbox_top or 0)
        right = min(img.width, face_row.bbox_right or img.width)
        bottom = min(img.height, face_row.bbox_bottom or img.height)
        left = max(0, face_row.bbox_left or 0)
        crop = img.crop((left, top, right, bottom))
        crop = crop.resize((150, 150), Image.LANCZOS)
        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=85)
        buf.seek(0)
        return Response(content=buf.read(), media_type="image/jpeg")
    except Exception:
        raise HTTPException(status_code=404, detail="Could not generate face crop")


# ---------------------------------------------------------------------------
# GET /photos/{hash}/faces — faces + all persons (used by lightbox)
# ---------------------------------------------------------------------------

@router.get("/photos/{photo_hash}/faces")
async def get_photo_faces(photo_hash: str, db: Session = Depends(get_db)):
    face_rows = db.execute(
        face_embeddings.select().where(face_embeddings.c.photo_hash == photo_hash)
    ).fetchall()

    all_persons_rows = db.execute(select(persons).order_by(persons.c.id)).fetchall()
    all_persons = [{"id": p.id, "name": p.name} for p in all_persons_rows]
    person_name_by_id = {p.id: p.name for p in all_persons_rows}

    faces = []
    for face in face_rows:
        person_name = None
        if face.person_id is not None:
            person_name = person_name_by_id.get(face.person_id)
        faces.append(
            {
                "id": face.id,
                "photo_hash": face.photo_hash,
                "person_id": face.person_id,
                "person_name": person_name,
            }
        )

    return JSONResponse(content={"faces": faces, "all_persons": all_persons})


# ---------------------------------------------------------------------------
# POST /face_embeddings/{face_id}/assign/{person_id} — manual reassign
# ---------------------------------------------------------------------------

@router.post("/face_embeddings/{face_id}/assign/{new_person_id}")
async def assign_face(face_id: int, new_person_id: int, db: Session = Depends(get_db)):
    face_row = db.execute(
        face_embeddings.select().where(face_embeddings.c.id == face_id)
    ).fetchone()
    if face_row is None:
        return JSONResponse(status_code=404, content={"error": "face not found"})

    new_person_row = db.execute(
        persons.select().where(persons.c.id == new_person_id)
    ).fetchone()
    if new_person_row is None:
        return JSONResponse(status_code=404, content={"error": "person not found"})

    old_person_id = face_row.person_id
    photo_hash = face_row.photo_hash

    # Remove old person's tag from this photo if no other face of theirs remains
    if old_person_id is not None and old_person_id != new_person_id:
        old_person = db.execute(
            persons.select().where(persons.c.id == old_person_id)
        ).fetchone()
        if old_person and old_person.name:
            other = db.execute(
                face_embeddings.select().where(
                    face_embeddings.c.photo_hash == photo_hash,
                    face_embeddings.c.person_id == old_person_id,
                    face_embeddings.c.id != face_id,
                )
            ).fetchone()
            if other is None:
                old_tag = db.execute(
                    tags.select().where(tags.c.name == old_person.name)
                ).fetchone()
                if old_tag:
                    _detach_tag_from_photo(photo_hash, old_tag.id, db)

    # Reassign
    db.execute(
        face_embeddings.update()
        .where(face_embeddings.c.id == face_id)
        .values(person_id=new_person_id)
    )

    # Apply new person's tag if named
    if new_person_row.name:
        tag_id = _get_or_create_tag(new_person_row.name, db)
        _attach_tag(photo_hash, tag_id, db)

    db.commit()
    return JSONResponse(
        content={
            "face_id": face_id,
            "person_id": new_person_id,
            "person_name": new_person_row.name,
        }
    )


# ---------------------------------------------------------------------------
# POST /face_embeddings/{face_id}/rematch — re-run matching, excluding current
# ---------------------------------------------------------------------------

@router.post("/face_embeddings/{face_id}/rematch")
async def rematch_face(face_id: int, db: Session = Depends(get_db)):
    face_row = db.execute(
        face_embeddings.select().where(face_embeddings.c.id == face_id)
    ).fetchone()
    if face_row is None:
        return JSONResponse(status_code=404, content={"error": "face not found"})

    try:
        from photo_service.services.face_processor import find_matching_person, _HAS_FACE_RECOGNITION
    except ImportError:
        return JSONResponse(status_code=503, content={"error": "face_recognition not available"})

    if not _HAS_FACE_RECOGNITION:
        return JSONResponse(status_code=503, content={"error": "face_recognition not installed"})

    old_person_id = face_row.person_id
    photo_hash = face_row.photo_hash
    try:
        embedding = json.loads(face_row.embedding)
    except (json.JSONDecodeError, ValueError):
        return JSONResponse(status_code=422, content={"error": "malformed embedding"})

    # Candidates: all persons except the current assignment
    candidate_rows = db.execute(
        select(persons).where(persons.c.id != old_person_id)
        if old_person_id is not None
        else select(persons)
    ).fetchall()

    persons_data = []
    for p_row in candidate_rows:
        emb_row = db.execute(
            face_embeddings.select()
            .where(face_embeddings.c.person_id == p_row.id)
            .limit(1)
        ).fetchone()
        if emb_row:
            persons_data.append(
                {"id": p_row.id, "name": p_row.name, "embedding": emb_row.embedding}
            )

    new_person_id = find_matching_person(embedding, persons_data)

    # Remove old person's tag from this photo if no other face of theirs remains
    if old_person_id is not None:
        old_person = db.execute(
            persons.select().where(persons.c.id == old_person_id)
        ).fetchone()
        if old_person and old_person.name:
            other = db.execute(
                face_embeddings.select().where(
                    face_embeddings.c.photo_hash == photo_hash,
                    face_embeddings.c.person_id == old_person_id,
                    face_embeddings.c.id != face_id,
                )
            ).fetchone()
            if other is None:
                old_tag = db.execute(
                    tags.select().where(tags.c.name == old_person.name)
                ).fetchone()
                if old_tag:
                    _detach_tag_from_photo(photo_hash, old_tag.id, db)

    if new_person_id is None:
        result = db.execute(
            persons.insert().values(name=None, created_at=datetime.now(timezone.utc))
        )
        new_person_id = result.inserted_primary_key[0]

    db.execute(
        face_embeddings.update()
        .where(face_embeddings.c.id == face_id)
        .values(person_id=new_person_id)
    )

    new_person = db.execute(persons.select().where(persons.c.id == new_person_id)).fetchone()
    if new_person and new_person.name:
        tag_id = _get_or_create_tag(new_person.name, db)
        _attach_tag(photo_hash, tag_id, db)

    db.commit()
    return JSONResponse(
        content={
            "face_id": face_id,
            "new_person_id": new_person_id,
            "person_name": new_person.name if new_person else None,
        }
    )

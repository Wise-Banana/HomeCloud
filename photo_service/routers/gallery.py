from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy import select, text

from photo_service.database import get_db, photos, tags, photo_tags

router = APIRouter()


def _item_html(h: str, mime: str, has_thumb: bool) -> str:
    """Render one ready grid item."""
    check = '<span class="check">&#10003;</span>'
    if mime.startswith("image/"):
        # Serve original directly — no separate thumbnail generated for images
        return (
            f'\n  <div class="photo-item" data-hash="{h}" data-mime="{mime}" onclick="itemClick(this)">'
            f"{check}"
            f'<img src="/media/{h}" alt="{h}" loading="lazy">'
            f"</div>"
        )
    if has_thumb:
        # Video with frame thumbnail (play icon baked in by processor)
        return (
            f'\n  <div class="photo-item" data-hash="{h}" data-mime="{mime}" onclick="itemClick(this)">'
            f"{check}"
            f'<img src="/thumbnails/{h}" alt="{h}" loading="lazy">'
            f"</div>"
        )
    # Video with no thumbnail yet
    return (
        f'\n  <div class="photo-item photo-no-thumb" data-hash="{h}" data-mime="{mime}" onclick="itemClick(this)">'
        f"{check}"
        f'<span class="media-icon">&#9654;</span>'
        f"</div>"
    )


_SORT_OPTIONS = {
    "date_desc": "Newest first",
    "date_asc": "Oldest first",
    "location_asc": "Location A → Z",
    "location_desc": "Location Z → A",
}

_SORT_ORDER = {
    "date_desc": "COALESCE(taken_at, uploaded_at) DESC",
    "date_asc": "COALESCE(taken_at, uploaded_at) ASC",
    "location_asc": "CASE WHEN state IS NULL THEN 1 ELSE 0 END, state ASC, CASE WHEN city IS NULL THEN 1 ELSE 0 END, city ASC",
    "location_desc": "CASE WHEN state IS NULL THEN 1 ELSE 0 END, state DESC, CASE WHEN city IS NULL THEN 1 ELSE 0 END, city DESC",
}


def _build_gallery_html(rows, sort: str = "date_desc", tag: str = "") -> str:
    sort_options_html = "".join(
        f'<option value="{k}"{" selected" if k == sort else ""}>{v}</option>'
        for k, v in _SORT_OPTIONS.items()
    )
    tag_filter_current = tag
    items_html = ""
    has_pending = False

    if not rows:
        items_html = '<p class="empty-msg">No photos yet</p>'
    else:
        for row in rows:
            h = row.hash
            mime = row.mime_type or ""
            if row.status == "ready":
                items_html += _item_html(h, mime, bool(row.thumbnail_path))
            else:
                has_pending = True
                items_html += (
                    f'\n  <div class="photo-item photo-pending" data-hash="{h}" data-mime="{mime}">'
                    f'<div class="spinner"></div></div>'
                )

    poll_js = ""
    if has_pending:
        poll_js = """
<script>
(function () {
  var iv = setInterval(function () {
    var pending = document.querySelectorAll('.photo-pending');
    if (!pending.length) { clearInterval(iv); return; }
    fetch('/gallery/status')
      .then(function (r) { return r.json(); })
      .then(function (data) {
        data.items.forEach(function (item) {
          if (item.status === 'ready') {
            var el = document.querySelector('[data-hash="' + item.hash + '"]');
            if (el && el.classList.contains('photo-pending')) {
              el.classList.remove('photo-pending');
              el.setAttribute('onclick', 'itemClick(this)');
              var mime = el.getAttribute('data-mime') || '';
              var check = '<span class="check">&#10003;</span>';
              if (mime.startsWith('image/')) {
                el.innerHTML = check + '<img src="/media/' + item.hash + '" loading="lazy">';
              } else if (item.thumbnail_path) {
                el.innerHTML = check + '<img src="/thumbnails/' + item.hash + '" loading="lazy">';
              } else {
                el.innerHTML = check + '<span class="media-icon">&#9654;</span>';
                el.classList.add('photo-no-thumb');
              }
            }
          }
        });
        if (!document.querySelectorAll('.photo-pending').length) { clearInterval(iv); }
      });
  }, 4000);
}());
</script>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>HomeCloud Photos</title>
<style>
*{{box-sizing:border-box}}
body{{font-family:sans-serif;margin:0;padding:1rem;background:#111;color:#eee}}
h1{{margin-top:0}}
#upload-form{{margin-bottom:.75rem;display:flex;gap:.5rem;align-items:center;flex-wrap:wrap}}
#upload-results{{margin-bottom:.75rem;font-size:.9rem}}
.ur.ok{{color:#8f8}}.ur.dup{{color:#fa0}}.ur.err{{color:#f88}}
.photo-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:.5rem}}
.photo-item{{background:#222;border-radius:4px;overflow:hidden;aspect-ratio:1;display:flex;align-items:center;justify-content:center;cursor:pointer;position:relative}}
.photo-item img{{width:100%;height:100%;object-fit:cover;display:block}}
.photo-pending{{cursor:default}}
.photo-no-thumb{{background:#1e1e2e}}
.media-icon{{font-size:2.5rem}}
.spinner{{width:2rem;height:2rem;border:3px solid #444;border-top-color:#aaa;border-radius:50%;animation:spin 1s linear infinite}}
@keyframes spin{{to{{transform:rotate(360deg)}}}}
.empty-msg{{color:#888}}
button{{padding:.4rem .8rem;cursor:pointer;border:none;border-radius:4px;background:#333;color:#eee}}
button:hover{{background:#444}}
/* Selection */
.select-mode .photo-item:not(.photo-pending){{cursor:pointer}}
.photo-item .check{{display:none;position:absolute;top:.35rem;left:.35rem;width:1.4rem;height:1.4rem;border-radius:50%;border:2px solid #fff;background:rgba(0,0,0,.4);align-items:center;justify-content:center;font-size:.85rem;z-index:2}}
.select-mode .photo-item:not(.photo-pending) .check{{display:flex}}
.photo-item.selected .check{{background:#4a90d9;border-color:#4a90d9}}
.photo-item.selected::after{{content:'';position:absolute;inset:0;background:rgba(74,144,217,.25);pointer-events:none}}
#delete-bar{{display:none;gap:.5rem;align-items:center;margin-bottom:.75rem}}
#delete-bar.visible{{display:flex}}
#btn-delete{{background:#c0392b}}
#btn-delete:hover{{background:#e74c3c}}
/* Modal */
#modal{{display:none;position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:100;flex-direction:column;align-items:center;justify-content:center;padding:1rem}}
#modal.open{{display:flex}}
#modal-content{{max-width:min(90vw,900px);max-height:80vh;display:flex;align-items:center;justify-content:center}}
#modal-content img{{max-width:100%;max-height:80vh;border-radius:4px;object-fit:contain}}
#modal-content video{{max-width:100%;max-height:80vh;border-radius:4px}}
#modal-actions{{margin-top:.75rem;display:flex;gap:.75rem}}
#modal-close{{position:fixed;top:1rem;right:1rem;font-size:1.5rem;background:none;border:none;color:#eee;cursor:pointer;padding:.25rem .5rem}}
#modal-tip{{font-size:.8rem;color:#aaa}}
/* Tags */
#manage-tags-panel{{margin-bottom:.75rem;padding:.75rem;background:#1a1a1a;border-radius:4px;border:1px solid #333}}
#manage-tags-list{{display:flex;flex-wrap:wrap;gap:.4rem}}
.tag-manage-item{{display:flex;align-items:center;gap:.25rem;background:#2a2a2a;border-radius:3px;padding:.2rem .5rem;font-size:.85rem}}
.tag-manage-delete{{background:none;border:none;color:#f88;cursor:pointer;padding:0 .2rem;font-size:.9rem}}
.tag-manage-delete:hover{{color:#e74c3c}}
#modal-tags-section{{margin-top:.75rem;width:100%;max-width:min(90vw,900px)}}
#modal-tags{{display:flex;flex-wrap:wrap;gap:.35rem;margin-bottom:.5rem;min-height:1.5rem}}
.tag-chip{{display:inline-flex;align-items:center;gap:.25rem;background:#2a4a7a;border-radius:3px;padding:.2rem .5rem;font-size:.8rem}}
.chip-remove{{background:none;border:none;color:#aad;cursor:pointer;padding:0;font-size:.85rem;line-height:1}}
.chip-remove:hover{{color:#fff}}
#modal-tag-input{{background:#222;color:#eee;border:1px solid #555;border-radius:4px;padding:.35rem .6rem;font-size:.85rem}}
</style>
</head>
<body>
<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:.5rem;margin-bottom:.5rem">
  <h1 style="margin:0">HomeCloud Photos</h1>
  <div style="display:flex;gap:.5rem;align-items:center;flex-wrap:wrap">
    <select id="tag-filter" data-current="{tag_filter_current}" onchange="applyTagFilter(this.value)" style="padding:.35rem .6rem;background:#333;color:#eee;border:1px solid #555;border-radius:4px;cursor:pointer">
      <option value="">All photos</option>
    </select>
    <select onchange="applySortFilter(this.value)" style="padding:.35rem .6rem;background:#333;color:#eee;border:1px solid #555;border-radius:4px;cursor:pointer">
      {sort_options_html}
    </select>
    <button onclick="toggleManageTags()">Tags</button>
    <button onclick="window.location='/faces'">Faces</button>
    <button onclick="window.location='/music'">Music</button>
    <button id="btn-select" onclick="toggleSelectMode()">Select</button>
  </div>
</div>
<div id="manage-tags-panel" style="display:none">
  <div id="manage-tags-list"><em style="color:#888;font-size:.85rem">Loading…</em></div>
</div>
<form id="upload-form">
  <input id="file-input" type="file" multiple accept="image/*,video/*">
  <button type="submit">Upload</button>
</form>
<div id="upload-results"></div>
<div id="delete-bar">
  <span id="select-count">0 selected</span>
  <button id="btn-delete" onclick="deleteSelected()">Delete selected</button>
  <button onclick="clearSelection()">Cancel</button>
</div>
<div class="photo-grid" id="photo-grid">{items_html}
</div>

<!-- Lightbox modal -->
<div id="modal">
  <button id="modal-close" onclick="closeModal()">&#10005;</button>
  <div id="modal-content"></div>
  <div id="modal-actions">
    <a id="modal-download" href="#" target="_blank"><button>Open in browser</button></a>
    <span id="modal-tip"></span>
  </div>
  <div id="modal-tags-section">
    <div id="modal-tags"></div>
    <div style="display:flex;gap:.4rem;align-items:center">
      <input id="modal-tag-input" type="text" placeholder="Add tag…" onkeydown="if(event.key==='Enter')addModalTag()">
      <button onclick="addModalTag()">Add</button>
    </div>
  </div>
  <div id="modal-faces-section" style="margin-top:.75rem;width:100%;max-width:min(90vw,900px)">
    <div id="modal-faces" style="display:flex;flex-wrap:wrap;gap:.5rem"></div>
  </div>
</div>

<script>
var _modalHash = '';
var _modalMime = '';
function openModal(el) {{
  _modalHash = el.getAttribute('data-hash');
  _modalMime = el.getAttribute('data-mime') || '';
  var mediaUrl = '/media/' + _modalHash;
  var content = document.getElementById('modal-content');
  if (_modalMime.startsWith('video/')) {{
    content.innerHTML = '<video controls autoplay src="' + mediaUrl + '"></video>';
  }} else {{
    content.innerHTML = '<img src="' + mediaUrl + '" alt="">';
  }}
  document.getElementById('modal-download').href = mediaUrl;
  var tip = _modalMime.startsWith('video/')
    ? 'Tap ↑ in the player to save to Camera Roll'
    : 'Long press the image to save to Photos';
  document.getElementById('modal-tip').textContent = /iPhone|iPad|iPod|Android/i.test(navigator.userAgent) ? tip : '';
  document.getElementById('modal').classList.add('open');
  loadModalTags();
  loadModalFaces();
}}
function closeModal() {{
  var v = document.querySelector('#modal-content video');
  if (v) {{ v.pause(); v.src = ''; }}
  document.getElementById('modal').classList.remove('open');
  document.getElementById('modal-content').innerHTML = '';
  document.getElementById('modal-tags').innerHTML = '';
  document.getElementById('modal-tag-input').value = '';
  document.getElementById('modal-faces').innerHTML = '';
}}
document.getElementById('modal').addEventListener('click', function(e) {{
  if (e.target === this) closeModal();
}});
document.addEventListener('keydown', function(e) {{
  if (e.key === 'Escape') closeModal();
}});
function loadModalTags() {{
  fetch('/photos/' + _modalHash + '/tags')
    .then(function(r) {{ return r.json(); }})
    .then(function(data) {{
      var c = document.getElementById('modal-tags');
      c.innerHTML = data.tags.map(function(t) {{
        var safe = t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/'/g,"\\'");
        return '<span class="tag-chip">' + t.replace(/&/g,'&amp;').replace(/</g,'&lt;') +
          '<button class="chip-remove" onclick="removeModalTag(\\'' + safe + '\\')">&#10005;</button></span>';
      }}).join('');
    }});
}}
function addModalTag() {{
  var input = document.getElementById('modal-tag-input');
  var tag = input.value.trim();
  if (!tag) return;
  fetch('/photos/' + _modalHash + '/tags', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{tag: tag}})
  }}).then(function(r) {{
    return r.json().then(function(data) {{ return {{ok: r.ok, data: data}}; }});
  }}).then(function(res) {{
    if (!res.ok) {{
      var orig = input.placeholder;
      input.placeholder = res.data.error || 'Error';
      input.style.borderColor = '#f88';
      setTimeout(function() {{ input.placeholder = orig; input.style.borderColor = ''; }}, 2000);
      return;
    }}
    input.value = '';
    loadModalTags();
    refreshTagDropdown();
  }});
}}
function removeModalTag(tag) {{
  fetch('/photos/' + _modalHash + '/tags/' + encodeURIComponent(tag), {{method: 'DELETE'}})
    .then(function() {{ loadModalTags(); }});
}}
</script>

<script>
// Tag filter dropdown — populate from /tags on page load and after tag delete
function refreshTagDropdown() {{
  var sel = document.getElementById('tag-filter');
  var current = sel.getAttribute('data-current') || '';
  while (sel.options.length > 1) sel.remove(1);
  fetch('/tags').then(function(r) {{ return r.json(); }}).then(function(data) {{
    data.tags.forEach(function(t) {{
      var opt = document.createElement('option');
      opt.value = t;
      opt.textContent = t;
      if (t === current) opt.selected = true;
      sel.appendChild(opt);
    }});
  }});
}}
refreshTagDropdown();
function applyTagFilter(val) {{
  var params = new URLSearchParams(window.location.search);
  if (val) {{ params.set('tag', val); }} else {{ params.delete('tag'); }}
  window.location = '?' + params.toString();
}}
function applySortFilter(val) {{
  var params = new URLSearchParams(window.location.search);
  params.set('sort', val);
  window.location = '?' + params.toString();
}}
// Manage tags panel
function toggleManageTags() {{
  var panel = document.getElementById('manage-tags-panel');
  var showing = panel.style.display !== 'none';
  panel.style.display = showing ? 'none' : 'block';
  if (!showing) loadManageTags();
}}
function loadManageTags() {{
  fetch('/tags').then(function(r) {{ return r.json(); }}).then(function(data) {{
    var list = document.getElementById('manage-tags-list');
    if (!data.tags.length) {{
      list.innerHTML = '<em style="color:#888;font-size:.85rem">No tags yet</em>';
      return;
    }}
    list.innerHTML = data.tags.map(function(t) {{
      var safe = t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/'/g,"\\'");
      return '<span class="tag-manage-item"><span>' + t.replace(/&/g,'&amp;').replace(/</g,'&lt;') + '</span>' +
        '<button class="tag-manage-delete" onclick="deleteTag(\\'' + safe + '\\')" title="Delete tag">&#128465;</button></span>';
    }}).join('');
  }});
}}
function deleteTag(tag) {{
  if (!confirm('Delete tag "' + tag + '" from all photos?')) return;
  fetch('/tags/' + encodeURIComponent(tag), {{method: 'DELETE'}})
    .then(function(r) {{ return r.json(); }})
    .then(function() {{ loadManageTags(); refreshTagDropdown(); }});
}}
</script>

<script>
document.getElementById('upload-form').addEventListener('submit', function (e) {{
  e.preventDefault();
  var fd = new FormData();
  var files = document.getElementById('file-input').files;
  for (var i = 0; i < files.length; i++) {{ fd.append('files', files[i]); }}
  var out = document.getElementById('upload-results');
  out.innerHTML = 'Uploading…';
  fetch('/upload', {{ method: 'POST', body: fd }})
    .then(function (r) {{ return r.json(); }})
    .then(function (data) {{
      var html = '';
      data.results.forEach(function (r) {{
        if (r.error) {{
          html += '<div class="ur err">' + (r.filename || 'file') + ': ' + r.error + '</div>';
        }} else if (r.stored === false) {{
          html += '<div class="ur dup">' + r.filename + ': duplicate</div>';
        }} else {{
          html += '<div class="ur ok">' + r.filename + ': stored</div>';
        }}
      }});
      out.innerHTML = html;
      window.location.reload();
    }})
    .catch(function (err) {{ out.innerHTML = 'Upload failed: ' + err; }});
}});
</script>

<script>
var selecting = false;
function toggleSelectMode() {{
  selecting = !selecting;
  document.getElementById('photo-grid').classList.toggle('select-mode', selecting);
  document.getElementById('btn-select').textContent = selecting ? 'Done' : 'Select';
  if (!selecting) clearSelection();
}}
function itemClick(el) {{
  if (selecting && !el.classList.contains('photo-pending')) {{
    el.classList.toggle('selected');
    updateDeleteBar();
  }} else if (!selecting) {{
    openModal(el);
  }}
}}
function updateDeleteBar() {{
  var n = document.querySelectorAll('.photo-item.selected').length;
  document.getElementById('select-count').textContent = n + ' selected';
  document.getElementById('delete-bar').classList.toggle('visible', n > 0);
}}
function clearSelection() {{
  document.querySelectorAll('.photo-item.selected').forEach(function(el) {{ el.classList.remove('selected'); }});
  document.getElementById('delete-bar').classList.remove('visible');
  selecting = false;
  document.getElementById('photo-grid').classList.remove('select-mode');
  document.getElementById('btn-select').textContent = 'Select';
}}
function deleteSelected() {{
  var hashes = Array.from(document.querySelectorAll('.photo-item.selected')).map(function(el) {{ return el.getAttribute('data-hash'); }});
  if (!hashes.length) return;
  if (!confirm('Delete ' + hashes.length + ' item(s)? This cannot be undone.')) return;
  fetch('/photos/delete', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{hashes: hashes}})
  }})
    .then(function(r) {{ return r.json(); }})
    .then(function(data) {{
      data.deleted.forEach(function(h) {{
        var el = document.querySelector('[data-hash="' + h + '"]');
        if (el) el.remove();
      }});
      if (data.errors.length) {{
        alert('Some items could not be deleted: ' + data.errors.map(function(e) {{ return e.hash.slice(0,8) + ': ' + e.error; }}).join(', '));
      }}
      clearSelection();
    }})
    .catch(function(err) {{ alert('Delete failed: ' + err); }});
}}
</script>
<script>
// Faces section in lightbox
function loadModalFaces() {{
  if (!_modalHash || !_modalMime.startsWith('image/')) {{ return; }}
  fetch('/photos/' + _modalHash + '/faces')
    .then(function(r) {{ return r.json(); }})
    .then(function(data) {{
      var container = document.getElementById('modal-faces');
      if (!data.faces || !data.faces.length) {{ container.innerHTML = ''; return; }}
      var allPersons = data.all_persons || [];
      var personsOpts = allPersons.map(function(p) {{
        var label = (p.name || 'Unnamed #' + p.id).replace(/&/g,'&amp;').replace(/</g,'&lt;');
        return '<option value="' + p.id + '">' + label + '</option>';
      }}).join('');
      container.innerHTML = data.faces.map(function(f) {{
        var label = (f.person_name || 'Unnamed').replace(/&/g,'&amp;').replace(/</g,'&lt;');
        return '<div style="background:#1a1a1a;border-radius:4px;padding:.4rem;text-align:center;min-width:120px">' +
          '<img src="/faces/crops/' + f.photo_hash + '/' + f.id + '" ' +
            'style="width:80px;height:80px;object-fit:cover;border-radius:3px;display:block;margin:0 auto .3rem">' +
          '<div style="font-size:.75rem;margin-bottom:.3rem">' + label + '</div>' +
          '<div style="display:flex;flex-direction:column;gap:.2rem">' +
            '<select id="reassign-sel-' + f.id + '" ' +
              'style="background:#222;color:#eee;border:1px solid #555;border-radius:3px;padding:.2rem .3rem;font-size:.75rem">' +
              '<option value="">Reassign to…</option>' +
              personsOpts +
            '</select>' +
            '<button onclick="reassignFace(' + f.id + ')" ' +
              'style="font-size:.75rem;padding:.2rem .4rem">Reassign</button>' +
            '<button onclick="rematchFace(' + f.id + ', this)" ' +
              'style="font-size:.75rem;padding:.2rem .4rem">Re-match</button>' +
          '</div>' +
        '</div>';
      }}).join('');
    }}).catch(function(err) {{ console.error('loadModalFaces failed:', err); }});
}}
function reassignFace(faceId) {{
  var sel = document.getElementById('reassign-sel-' + faceId);
  var personId = sel.value;
  if (!personId) return;
  fetch('/face_embeddings/' + faceId + '/assign/' + personId, {{method: 'POST'}})
    .then(function(r) {{
      if (!r.ok) {{ return r.json().then(function(d) {{ alert('Reassign failed: ' + (d.error || r.status)); }}); }}
      return r.json().then(function() {{ loadModalFaces(); }});
    }})
    .catch(function(err) {{ alert('Reassign failed: ' + err); }});
}}
function rematchFace(faceId, btn) {{
  btn.disabled = true;
  btn.textContent = '…';
  fetch('/face_embeddings/' + faceId + '/rematch', {{method: 'POST'}})
    .then(function(r) {{ return r.json(); }})
    .then(function() {{ loadModalFaces(); btn.disabled = false; btn.textContent = 'Re-match'; }})
    .catch(function() {{ btn.disabled = false; btn.textContent = 'Re-match'; }});
}}
</script>
{poll_js}
</body>
</html>"""


@router.get("/")
async def root_redirect():
    return RedirectResponse(url="/gallery", status_code=307)


@router.get("/gallery", response_class=HTMLResponse)
async def gallery(
    sort: str = Query(default="date_desc"),
    tag: str = Query(default=""),
    db: Session = Depends(get_db),
):
    order_sql = _SORT_ORDER.get(sort, _SORT_ORDER["date_desc"])
    if tag:
        stmt = (
            select(photos)
            .join(photo_tags, photos.c.hash == photo_tags.c.photo_hash)
            .join(tags, photo_tags.c.tag_id == tags.c.id)
            .where(tags.c.name == tag)
            .order_by(text(order_sql))
        )
    else:
        stmt = select(photos).order_by(text(order_sql))
    rows = db.execute(stmt).fetchall()
    return HTMLResponse(content=_build_gallery_html(rows, sort, tag), status_code=200)


@router.get("/gallery/status")
async def gallery_status(db: Session = Depends(get_db)):
    result = db.execute(select(photos))
    rows = result.fetchall()
    items = [
        {
            "hash": row.hash,
            "status": row.status,
            "thumbnail_path": row.thumbnail_path,
            "mime_type": row.mime_type,
        }
        for row in rows
    ]
    return JSONResponse(content={"items": items})

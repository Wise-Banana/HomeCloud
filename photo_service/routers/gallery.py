from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy import select, text

from photo_service.database import get_db, photos

router = APIRouter()


def _build_gallery_html(rows) -> str:
    items_html = ""
    has_pending = False

    if not rows:
        items_html = '<p class="empty-msg">No photos yet</p>'
    else:
        for row in rows:
            h = row.hash
            if row.status == "ready" and row.thumbnail_path:
                items_html += (
                    f'\n  <div class="photo-item" data-hash="{h}">'
                    f'<a href="/media/{h}" target="_blank">'
                    f'<img src="/thumbnails/{h}" alt="{h}" loading="lazy">'
                    f"</a></div>"
                )
            else:
                has_pending = True
                items_html += (
                    f'\n  <div class="photo-item photo-pending" data-hash="{h}">'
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
          if (item.status === 'ready' && item.thumbnail_path) {
            var el = document.querySelector('[data-hash="' + item.hash + '"]');
            if (el && el.classList.contains('photo-pending')) {
              el.classList.remove('photo-pending');
              el.innerHTML =
                '<a href="/media/' + item.hash + '" target="_blank">' +
                '<img src="/thumbnails/' + item.hash + '" loading="lazy"></a>';
            }
          }
        });
        if (!document.querySelectorAll('.photo-pending').length) { clearInterval(iv); }
      });
  }, 4000);
}());
</script>"""

    upload_js = """
<script>
document.getElementById('upload-form').addEventListener('submit', function (e) {
  e.preventDefault();
  var fd = new FormData();
  var files = document.getElementById('file-input').files;
  for (var i = 0; i < files.length; i++) { fd.append('files', files[i]); }
  var out = document.getElementById('upload-results');
  out.innerHTML = 'Uploading…';
  fetch('/upload', { method: 'POST', body: fd })
    .then(function (r) { return r.json(); })
    .then(function (data) {
      var html = '';
      data.results.forEach(function (r) {
        if (r.error) {
          html += '<div class="ur err">' + (r.filename || 'file') + ': ' + r.error + '</div>';
        } else if (r.stored === false) {
          html += '<div class="ur dup">' + r.filename + ': duplicate</div>';
        } else {
          html += '<div class="ur ok">' + r.filename + ': stored</div>';
        }
      });
      out.innerHTML = html;
      window.location.reload();
    })
    .catch(function (err) { out.innerHTML = 'Upload failed: ' + err; });
});
</script>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Photo Gallery</title>
<style>
body{{font-family:sans-serif;margin:0;padding:1rem;background:#111;color:#eee}}
h1{{margin-top:0}}
#upload-form{{margin-bottom:1rem;display:flex;gap:.5rem;align-items:center;flex-wrap:wrap}}
#upload-results{{margin-bottom:1rem;font-size:.9rem}}
.ur.ok{{color:#8f8}}.ur.dup{{color:#fa0}}.ur.err{{color:#f88}}
.photo-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:.5rem}}
.photo-item{{background:#222;border-radius:4px;overflow:hidden;aspect-ratio:1;display:flex;align-items:center;justify-content:center}}
.photo-item img{{width:100%;height:100%;object-fit:cover}}
.photo-item a{{display:block;width:100%;height:100%}}
.photo-pending{{background:#2a2a2a}}
.spinner{{width:2rem;height:2rem;border:3px solid #444;border-top-color:#aaa;border-radius:50%;animation:spin 1s linear infinite}}
@keyframes spin{{to{{transform:rotate(360deg)}}}}
.empty-msg{{color:#888}}
button{{padding:.4rem .8rem;cursor:pointer}}
</style>
</head>
<body>
<h1>Photos</h1>
<form id="upload-form">
  <input id="file-input" type="file" multiple accept="image/*,video/*">
  <button type="submit">Upload</button>
</form>
<div id="upload-results"></div>
<div class="photo-grid">{items_html}
</div>
{poll_js}
{upload_js}
</body>
</html>"""


@router.get("/")
async def root_redirect():
    return RedirectResponse(url="/gallery", status_code=307)


@router.get("/gallery", response_class=HTMLResponse)
async def gallery(db: Session = Depends(get_db)):
    result = db.execute(
        select(photos).order_by(text("COALESCE(taken_at, uploaded_at) DESC"))
    )
    rows = result.fetchall()
    return HTMLResponse(content=_build_gallery_html(rows), status_code=200)


@router.get("/gallery/status")
async def gallery_status(db: Session = Depends(get_db)):
    result = db.execute(select(photos))
    rows = result.fetchall()
    items = [
        {
            "hash": row.hash,
            "status": row.status,
            "thumbnail_path": row.thumbnail_path,
        }
        for row in rows
    ]
    return JSONResponse(content={"items": items})

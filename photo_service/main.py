import uvicorn
from photo_service import config
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from photo_service.routers.upload import router as upload_router
from photo_service.routers.gallery import router as gallery_router
from photo_service.routers.media import router as media_router
from photo_service.routers.tags import router as tags_router
from photo_service.routers.faces import router as faces_router
from photo_service.routers.music import router as music_router
from photo_service.database import create_tables

app = FastAPI()

_HOME_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HomeCloud</title>
<style>
*{box-sizing:border-box}
body{font-family:sans-serif;margin:0;min-height:100vh;background:#111;color:#eee;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:2rem 1rem}
h1{font-size:1.8rem;margin:0 0 .4rem;letter-spacing:.03em}
.subtitle{color:#888;font-size:.95rem;margin:0 0 2.5rem}
.cards{display:flex;flex-wrap:wrap;gap:1.25rem;justify-content:center;width:100%;max-width:600px}
.card{background:#1e1e1e;border:1px solid #2e2e2e;border-radius:10px;padding:2rem 1.75rem;text-decoration:none;color:#eee;width:260px;display:flex;flex-direction:column;align-items:center;gap:.75rem;transition:background .15s,border-color .15s;cursor:pointer}
.card:hover{background:#252525;border-color:#4a90d9}
.card-icon{font-size:2.75rem;line-height:1}
.card-title{font-size:1.15rem;font-weight:600;letter-spacing:.02em}
.card-desc{font-size:.85rem;color:#888;text-align:center;line-height:1.5}
</style>
</head>
<body>
<h1>HomeCloud</h1>
<p class="subtitle">Your private home server</p>
<div class="cards">
  <a class="card" href="/gallery">
    <div class="card-icon">🖼️</div>
    <div class="card-title">Photos</div>
    <div class="card-desc">Browse and upload your photo library</div>
  </a>
  <a class="card" href="/music">
    <div class="card-icon">🎵</div>
    <div class="card-title">Audio Library</div>
    <div class="card-desc">Transfer music and audiobooks between devices</div>
  </a>
</div>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    return HTMLResponse(_HOME_HTML)

app.include_router(upload_router)
app.include_router(gallery_router)
app.include_router(media_router)
app.include_router(tags_router)
app.include_router(faces_router)
app.include_router(music_router)


@app.on_event("startup")
def startup_event() -> None:
    create_tables()


if __name__ == "__main__":
    uvicorn.run(app, host=config.BIND_HOST, port=8000, reload=False)

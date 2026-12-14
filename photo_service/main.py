import uvicorn
from photo_service import config
from fastapi import FastAPI
from photo_service.routers.upload import router as upload_router
from photo_service.routers.gallery import router as gallery_router
from photo_service.routers.media import router as media_router
from photo_service.routers.tags import router as tags_router
from photo_service.routers.faces import router as faces_router
from photo_service.database import create_tables

app = FastAPI()

app.include_router(upload_router)
app.include_router(gallery_router)
app.include_router(media_router)
app.include_router(tags_router)
app.include_router(faces_router)


@app.on_event("startup")
def startup_event() -> None:
    create_tables()


if __name__ == "__main__":
    uvicorn.run(app, host=config.BIND_HOST, port=8000, reload=False)

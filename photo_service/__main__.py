import uvicorn
from photo_service import config
from photo_service.main import app

uvicorn.run(app, host=config.BIND_HOST, port=8000, reload=False)

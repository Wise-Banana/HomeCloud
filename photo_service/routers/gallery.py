from fastapi import APIRouter, HTTPException

router = APIRouter()


@router.get("/gallery")
async def gallery():
    raise HTTPException(status_code=501, detail="Not implemented")

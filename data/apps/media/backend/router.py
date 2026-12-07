from fastapi import APIRouter

router = APIRouter(prefix="/api/apps/media", tags=["Media App"])

@router.get("/status")
def get_media_status():
    return {"app": "media", "status": "online", "agent": "creative-producer"}

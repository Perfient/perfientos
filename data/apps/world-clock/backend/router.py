"""Backend router for PerfientOS App: World Clock."""
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/api/apps/world-clock", tags=["World Clock"])


class EchoRequest(BaseModel):
    message: str


@router.get("/status")
def app_status():
    return {"app": "world-clock", "status": "online"}


@router.post("/echo")
def app_echo(req: EchoRequest):
    return {"ok": True, "reply": req.message}

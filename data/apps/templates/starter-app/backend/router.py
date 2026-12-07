"""
Customer Support Backend APIs.
"""
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/api/customer-support", tags=["Customer Support"])


class TicketCreateRequest(BaseModel):
    subject: str
    message: str
    visitor_id: str


@router.get("/status")
def get_service_status():
    return {
        "status": "online",
        "app": "customer-support",
        "version": "1.0.0",
        "agent": "support-specialist",
    }


@router.post("/tickets")
def create_support_ticket(req: TicketCreateRequest):
    return {
        "ticket_id": "tkt_10928",
        "subject": req.subject,
        "status": "queued",
        "assigned_agent": "support-specialist",
    }

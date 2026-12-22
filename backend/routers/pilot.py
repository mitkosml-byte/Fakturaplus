"""The pilot as a company sees it: until when it lasts, and - for its owner,
from the sixth week - the question whether they will go on at the founders'
price. The answer is the board's early signal; the owner of the program sees
it in the panel."""
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import server
from server import User, get_current_user, limiter, require_permission
from services import ai_pause, pilot

router = APIRouter(prefix="/api/pilot")

NOT_IN_PILOT = "Фирмата не е в пилота."


def _can_answer(user: User) -> bool:
    return "manage_billing" in set(user.permissions or [])


@router.get("/status")
async def pilot_status(current_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    status = await pilot.status_for(server.db, current_user.company_id, _can_answer(current_user))
    if status["in_pilot"]:
        # Said on Home, so no one finds out by trying.
        status["ai_paused"] = await ai_pause.paused_for(server.db, current_user.company_id)
    return status


class PilotAnswer(BaseModel):
    answer: Literal["yes", "maybe", "no"]
    note: Optional[str] = Field(default=None, max_length=500)


@router.post("/answer")
@limiter.limit("10/minute")
async def pilot_answer(
    request: Request, body: PilotAnswer, current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """The owner's answer; it can be changed by answering again."""
    require_permission(current_user, "manage_billing")
    note = (body.note or "").strip() or None
    if not current_user.company_id or not await pilot.save_answer(
        server.db, current_user.company_id, body.answer, note, current_user.user_id,
    ):
        raise HTTPException(status_code=404, detail=NOT_IN_PILOT)
    return await pilot.status_for(server.db, current_user.company_id, True)

"""A company's plan as it sees it: the founders' offer after the pilot, paid
at once through Stripe, and whether the company is read-only. What the plan
does is in services/plans; a payment counts only from Stripe's verified
message (routers/scan_credits.stripe_webhook)."""
from typing import Any, Dict, Literal

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

import server
from server import User, get_current_user, limiter, logger, require_permission
from services import plans

router = APIRouter(prefix="/api/plans")

PAYMENTS_CLOSED = "Плащанията временно не са налични. Опитайте по-късно."
PAYMENT_SERVICE_ERROR = "Грешка при свързване с платежната система."


@router.get("/status")
async def plan_status(current_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    status = await plans.status_for(server.db, current_user.company_id)
    return {
        **status,
        "can_buy": "manage_billing" in set(current_user.permissions or []),
        "billing": bool(server.BILLING_ENABLED),
    }


class FounderCheckout(BaseModel):
    months: Literal[3, 12]


@router.post("/founder/checkout")
@limiter.limit("10/minute")
async def founder_checkout(
    request: Request, body: FounderCheckout, current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Stripe's page for paying the founders' plan at once - no
    subscription, nothing renewed by itself."""
    require_permission(current_user, "manage_billing")
    if not server.BILLING_ENABLED:
        raise HTTPException(status_code=503, detail=PAYMENTS_CLOSED)
    try:
        price_eur = await plans.check_founder_purchase(server.db, current_user.company_id, body.months)
    except plans.PlanRefused as refused:
        raise HTTPException(status_code=refused.status, detail=refused.message)
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "price_data": {
                    "currency": "eur",
                    "unit_amount": round(price_eur * 100),
                    "product_data": {"name": f"Фактура+ — план „Основател“, {body.months} месеца"},
                },
                "quantity": 1,
            }],
            metadata={
                "company_id": current_user.company_id or "",
                "user_id": current_user.user_id,
                "user_name": current_user.name,
                "purchase_type": "founder",
                "months": str(body.months),
                "price_eur": str(price_eur),
            },
            success_url=f"{server.FRONTEND_URL}/plans?purchase=success",
            cancel_url=f"{server.FRONTEND_URL}/plans?purchase=cancelled",
        )
    except stripe.error.StripeError as error:
        logger.error(f"Stripe checkout session error (founder): {error}")
        raise HTTPException(status_code=502, detail=PAYMENT_SERVICE_ERROR)
    return {"checkout_url": session.url}

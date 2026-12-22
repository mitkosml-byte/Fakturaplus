"""Module 1 audit finding - extracted from the former monolithic server.py.
Shares server.py's db/models/helpers/services via `from server import *`;
`db` and `AI_FEATURES_ENABLED` are the two globals tests/startup reassign
after module load, so this file always accesses them as `server.db` /
`server.AI_FEATURES_ENABLED` (qualified), never via the star-import, to
stay correct when server.py's test fixture monkeypatches them."""
from fastapi import APIRouter
from server import *
from server import (
    _eik_check_digit,
    _compare_key,
    _similarity,
    _scan_packages_catalogue,
    _require_billing_enabled,
    _month_bounds,
    _compute_month_profit,
    _business_digest_period,
    _business_digest_top_expenses,
    _signal_unpaid_invoices,
    _signal_receivables,
    _signal_scan_credits,
    _signal_budget,
    _signal_price_alerts,
    _signal_reorder,
    _signal_forecast,
    _orthodox_easter,
    _holiday_name_for_date,
    _get_employee_for_company,
    _ym_add,
    _ym_diff,
    _team_channel_id,
)
import server
from services import codes
from services import people
from services import pilot

router = APIRouter(prefix="/api")

ACCOUNTANT_NOT_TEAM = "Счетоводителят отвън получава достъп, но не е човек от екипа - поканете го без да избирате човек."
PERSON_HAS_ACCOUNT = "Този човек вече има профил в приложението."
INVALID_INVITATION = "Невалиден или изтекъл код"
INVITATION_EXPIRED = "Поканата е изтекла"
INVITATION_OTHER_EMAIL = "Тази покана е издадена за друг имейл адрес"
OWN_COMPANY_INVITATION = "Това е покана за вашата фирма - изпратете линка на човека, за когото е."


def invitation_link(code: str) -> str:
    """The link an invitation is shared with: it opens the sign-up (or the
    sign-in, for an email that has an account) with the code in it."""
    return f"{server.FRONTEND_URL}/login?code={code}"


async def pending_invitation(raw_code: Optional[str]) -> Tuple[Optional[dict], Optional[str]]:
    """The invitation a code is for while it can still be taken up - or
    None and why not. The code as typed: Cyrillic look-alikes, spaces and
    an O for a 0 are read as meant (services/codes)."""
    code = codes.invitation(raw_code)
    if not code:
        return None, INVALID_INVITATION
    invitation = await server.db.invitations.find_one({"code": code, "status": "pending"}, {"_id": 0})
    if not invitation:
        return None, INVALID_INVITATION
    expires_at = invitation["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        await server.db.invitations.update_one({"id": invitation["id"]}, {"$set": {"status": "expired"}})
        return None, INVITATION_EXPIRED
    return invitation, None


# What a company made at sign-up holds by itself before anything is done in
# it: the account and its membership, the account's person card and credit
# balance, and the AI line and errors of its screens. A company with
# anything else - a record, a pilot place, a purchase, another person - was
# used and stays.
UNTOUCHED_COLLECTIONS = {
    "users", "company_memberships", "employees", "scan_balances", "day_lines", "ai_usage_log", "error_log",
}
# Of those, what goes with the company when it is removed (the cost and
# error history stays with the program's owner).
UNTOUCHED_REMOVED = ("company_memberships", "employees", "scan_balances", "day_lines")


async def untouched_own_company(company_id: Optional[str], user_id: str) -> bool:
    """Whether a company the account owns is the one made for it at sign-up
    and never used - nothing to keep when the account joins a team."""
    if not company_id:
        return False
    company = await server.db.companies.find_one({"id": company_id}, {"_id": 0, "eik": 1})
    if not company or not str(company.get("eik") or "").startswith("AUTO"):
        return False
    for name in await server.db.list_collection_names():
        if name in UNTOUCHED_COLLECTIONS:
            continue
        if await server.db[name].find_one({"company_id": company_id}, {"_id": 1}):
            return False
    others = {"company_id": company_id, "user_id": {"$ne": user_id}}
    if await server.db.users.find_one(others, {"_id": 1}) or await server.db.company_memberships.find_one(others, {"_id": 1}):
        return False
    cards = await server.db.employees.find({"company_id": company_id}, {"_id": 0, "linked_user_id": 1}).to_list(10)
    return all(card.get("linked_user_id") == user_id for card in cards)


# Who joins a team as one of its people: a company of their own, never
# used, is only in the way. An accountant or a co-owner keeps theirs - they
# may well run a business of their own in it later.
TEAM_ROLES = ("staff", "manager")


async def remove_untouched_company(company_id: str) -> None:
    for name in UNTOUCHED_REMOVED:
        await server.db[name].delete_many({"company_id": company_id})
    await server.db.companies.delete_one({"id": company_id})

@router.get("/utils/validate-eik")
async def check_eik(eik: str, current_user: User = Depends(get_current_user)):
    """Format + checksum check for a Bulgarian ЕИК/Булстат, used by the UI
    for live feedback while entering or reviewing a supplier's tax ID."""
    return validate_eik(eik)

@router.get("/company/owner-actions")
async def list_owner_actions(current_user: User = Depends(get_current_user)):
    """Чакащи заявки за премахване/понижаване на собственик - видими за
    всички собственици на фирмата, включително целта на заявката (пълна
    прозрачност е самата защита срещу злоупотреба)."""
    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Само собственик може да вижда тези заявки")
    if not current_user.company_id:
        return []
    return await server.db.owner_actions.find(
        {"company_id": current_user.company_id, "status": "pending"}, {"_id": 0}
    ).sort("created_at", -1).to_list(100)

@router.post("/company/owner-actions/{action_id}/approve")
async def approve_owner_action(action_id: str, current_user: User = Depends(get_current_user)):
    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Само собственик може да одобрява")
    action = await server.db.owner_actions.find_one({"id": action_id, "company_id": current_user.company_id}, {"_id": 0})
    if not action or action["status"] != "pending":
        raise HTTPException(status_code=404, detail="Заявката не е намерена")
    if current_user.user_id not in action["required_approver_ids"]:
        raise HTTPException(status_code=403, detail="Не сте сред собствениците, чието одобрение се изисква за тази заявка")

    approved_by = sorted(set(action.get("approved_by", [])) | {current_user.user_id})
    all_approved = set(action["required_approver_ids"]).issubset(set(approved_by))
    update: Dict[str, Any] = {"approved_by": approved_by}
    if all_approved:
        await execute_owner_action(action, executed_by=current_user)
        update["status"] = "executed"
        update["resolved_at"] = datetime.now(timezone.utc)
    await server.db.owner_actions.update_one({"id": action_id}, {"$set": update})
    return {"message": "Одобрено", "status": update.get("status", "pending")}

@router.post("/company/owner-actions/{action_id}/reject")
async def reject_owner_action(action_id: str, current_user: User = Depends(get_current_user)):
    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Само собственик може да отхвърля")
    action = await server.db.owner_actions.find_one({"id": action_id, "company_id": current_user.company_id}, {"_id": 0})
    if not action or action["status"] != "pending":
        raise HTTPException(status_code=404, detail="Заявката не е намерена")
    # The target can always object to their own removal (extra protection
    # on top of the required-approvers rule), same as any required approver
    # or the person who requested it in the first place (their own withdrawal).
    allowed = current_user.user_id in (action["required_approver_ids"] + [action["target_user_id"], action["requested_by"]])
    if not allowed:
        raise HTTPException(status_code=403, detail="Нямате право да отхвърлите тази заявка")
    await server.db.owner_actions.update_one(
        {"id": action_id},
        {"$set": {"status": "rejected", "resolved_at": datetime.now(timezone.utc)}}
    )
    return {"message": "Заявката е отхвърлена"}

@router.post("/invitations")
async def create_invitation(invitation_data: InvitationCreate, current_user: User = Depends(get_current_user)):
    """Създава покана за нов потребител (само Owner)"""
    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Само титулярят може да изпраща покани")

    if not current_user.company_id:
        raise HTTPException(status_code=400, detail="Нямате фирма")

    if not invitation_data.email and not invitation_data.phone:
        raise HTTPException(status_code=400, detail="Въведете имейл или телефон")

    if invitation_data.role not in ["manager", "staff", "accountant", "owner"]:
        raise HTTPException(status_code=400, detail="Невалидна роля за покана")
    
    # Check if user with this email already exists in the company
    if invitation_data.email:
        existing_user = await server.db.users.find_one({
            "email": invitation_data.email,
            "company_id": current_user.company_id
        })
        if existing_user:
            raise HTTPException(status_code=400, detail="Потребител с този имейл вече е член на фирмата")
    
    # Check for pending invitation - only match on whichever contact method
    # was actually provided; a bare {"phone": None}/{"email": None} clause
    # for the one NOT provided would otherwise match every other pending
    # invitation that also omitted it, flagging unrelated invites as
    # duplicates.
    contact_clauses = []
    if invitation_data.email:
        contact_clauses.append({"email": invitation_data.email})
    if invitation_data.phone:
        contact_clauses.append({"phone": invitation_data.phone})

    pending = await server.db.invitations.find_one({
        "company_id": current_user.company_id,
        "$or": contact_clauses,
        "status": "pending"
    })
    if pending:
        raise HTTPException(status_code=400, detail="Вече има активна покана за този контакт")

    # Access for a person already in the team: theirs once taken up.
    if invitation_data.employee_id:
        if invitation_data.role == "accountant":
            raise HTTPException(status_code=400, detail=ACCOUNTANT_NOT_TEAM)
        person = await server.db.employees.find_one(
            {"id": invitation_data.employee_id, "company_id": current_user.company_id, "active": True},
            {"_id": 0, "linked_user_id": 1},
        )
        if not person:
            raise HTTPException(status_code=404, detail="Служителят не е намерен")
        if person.get("linked_user_id"):
            raise HTTPException(status_code=400, detail=PERSON_HAS_ACCOUNT)

    invitation = Invitation(
        company_id=current_user.company_id,
        invited_by=current_user.user_id,
        email=invitation_data.email,
        phone=invitation_data.phone,
        role=invitation_data.role,
        permissions=resolve_permissions(invitation_data.role, invitation_data.permissions),
        employee_id=invitation_data.employee_id,
    )
    
    await server.db.invitations.insert_one(invitation.model_dump())
    
    # Get company name for response
    company = await server.db.companies.find_one({"id": current_user.company_id}, {"name": 1})
    company_name = company.get("name", "Unknown") if company else "Unknown"
    
    return {
        "message": "Поканата е създадена",
        "invitation": {
            "id": invitation.id,
            "code": invitation.code,
            "link": invitation_link(invitation.code),
            "expires_at": invitation.expires_at.isoformat(),
            "company_name": company_name
        }
    }

NEW_ACCOUNT_NONE_YET = "Този човек още няма профил - дайте му достъп с „Дай достъп“."
NEW_ACCOUNT_SELF = "Собствения си профил не можете да смените оттук."
NEW_ACCOUNT_OWNER = "Собственик се сменя само с одобрението на другите собственици."
NEW_ACCOUNT_SAME_EMAIL = "Това е имейлът на стария профил - въведете новия."


class NewAccount(BaseModel):
    """The new email of a person of the team who cannot get into their
    account - any address sign-up takes, so the invitation and the account
    it is for always match."""
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@router.post("/employees/{employee_id}/new-account")
async def new_account_for_person(employee_id: str, body: NewAccount, current_user: User = Depends(get_current_user)):
    """A person of the team who cannot get into their account any more - the
    password forgotten and the email it would go to lost - is given a new
    one: the old account leaves this company, the person stays with all of
    their history, and an invitation for this same person goes to the new
    email with the role and rights they had. Taken up, the new account has
    their shifts, leave, pay and notes (services/people). No one sets
    another's password: an account, private parts and all, stays its
    owner's - only the company's place for the person moves."""
    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Само титулярят може да изпраща покани")
    company_id = current_user.company_id
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате фирма")
    person = await server.db.employees.find_one({"id": employee_id, "company_id": company_id, "active": True}, {"_id": 0})
    if not person:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    old_id = person.get("linked_user_id")
    if not old_id:
        raise HTTPException(status_code=400, detail=NEW_ACCOUNT_NONE_YET)
    if old_id == current_user.user_id:
        raise HTTPException(status_code=400, detail=NEW_ACCOUNT_SELF)
    email = body.email.strip().lower()
    old = await server.db.users.find_one(
        {"user_id": old_id}, {"_id": 0, "email": 1, "company_id": 1, "role": 1, "permissions": 1, "permissions_schema_version": 1},
    ) or {}
    if (old.get("email") or "").lower() == email:
        raise HTTPException(status_code=400, detail=NEW_ACCOUNT_SAME_EMAIL)
    # The role and rights the person has here - the new account gets the same.
    membership = await server.db.company_memberships.find_one({"company_id": company_id, "user_id": old_id}, {"_id": 0}) or {}
    here = old if old.get("company_id") == company_id else membership
    role = here.get("role") or "staff"
    if role == "owner":
        raise HTTPException(status_code=400, detail=NEW_ACCOUNT_OWNER)
    if role not in TEAM_ROLES:
        raise HTTPException(status_code=400, detail=ACCOUNTANT_NOT_TEAM)
    # The new email: no one of this company already, nor invited here for another.
    newcomer = await server.db.users.find_one({"email": email}, {"_id": 0, "user_id": 1, "company_id": 1})
    if newcomer and (
        newcomer.get("company_id") == company_id
        or await server.db.company_memberships.find_one({"company_id": company_id, "user_id": newcomer["user_id"]}, {"_id": 1})
    ):
        raise HTTPException(status_code=400, detail="Потребител с този имейл вече е член на фирмата")
    if await server.db.invitations.find_one(
        {"company_id": company_id, "email": email, "status": "pending", "employee_id": {"$ne": employee_id}}, {"_id": 1},
    ):
        raise HTTPException(status_code=400, detail="Вече има активна покана за този контакт")

    # The old account out of here; the person stays, their history under their own key.
    await end_membership(old_id, company_id)
    await people.unlink_account(server.db, company_id, person)
    # A waiting invitation for this person gives way to this one.
    await server.db.invitations.update_many(
        {"company_id": company_id, "employee_id": employee_id, "status": "pending"}, {"$set": {"status": "cancelled"}},
    )
    invitation = Invitation(
        company_id=company_id, invited_by=current_user.user_id, email=email, role=role,
        permissions=effective_permissions({**here, "role": role}), employee_id=employee_id,
    )
    await server.db.invitations.insert_one(invitation.model_dump())
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="update",
        entity_type="employee",
        entity_id=employee_id,
        company_id=company_id,
        details={"new_account_invited": email, "old_account": old_id},
    )
    company = await server.db.companies.find_one({"id": company_id}, {"_id": 0, "name": 1})
    return {
        "message": "Поканата е създадена",
        "invitation": {
            "id": invitation.id,
            "code": invitation.code,
            "link": invitation_link(invitation.code),
            "expires_at": invitation.expires_at.isoformat(),
            "company_name": (company or {}).get("name") or "",
        },
    }


@router.get("/invitations")
async def get_invitations(current_user: User = Depends(get_current_user)):
    """Връща всички покани за фирмата (само Owner)"""
    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Само титулярят може да вижда покани")
    
    if not current_user.company_id:
        return []
    
    invitations = await server.db.invitations.find(
        {"company_id": current_user.company_id},
        {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    for invitation in invitations:
        invitation["link"] = invitation_link(invitation["code"])
    return invitations


@router.get("/invitations/lookup")
@limiter.limit("20/minute")
async def look_up_invitation(request: Request, code: str = ""):
    """What an invitation's link is for, before any account is made: whose
    team, in what role, for which email and person - and whether that email
    already has an account here, which then signs in and joins instead of
    making a second one. Public: the code is the invitation."""
    invitation, problem = await pending_invitation(code)
    if not invitation:
        raise HTTPException(status_code=404, detail=problem)
    company = await server.db.companies.find_one({"id": invitation["company_id"]}, {"_id": 0, "name": 1})
    person = None
    if invitation.get("employee_id"):
        person = await server.db.employees.find_one(
            {"id": invitation["employee_id"], "company_id": invitation["company_id"]}, {"_id": 0, "name": 1},
        )
    email = (invitation.get("email") or "").strip().lower() or None
    has_account = bool(email and await server.db.users.find_one({"email": email}, {"_id": 1}))
    return {
        "code": invitation["code"],
        "company_id": invitation["company_id"],
        "company_name": (company or {}).get("name") or "",
        "role": invitation["role"],
        "email": email,
        "name": (person or {}).get("name"),
        "has_account": has_account,
        "expires_at": invitation["expires_at"].isoformat() if isinstance(invitation["expires_at"], datetime) else invitation["expires_at"],
    }

@router.delete("/invitations/{invitation_id}")
async def cancel_invitation(invitation_id: str, current_user: User = Depends(get_current_user)):
    """Отменя покана (само Owner)"""
    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Само титулярят може да отменя покани")
    
    invitation = await server.db.invitations.find_one({
        "id": invitation_id,
        "company_id": current_user.company_id
    })
    
    if not invitation:
        raise HTTPException(status_code=404, detail="Поканата не е намерена")
    
    if invitation["status"] != "pending":
        raise HTTPException(status_code=400, detail="Поканата вече не е активна")
    
    await server.db.invitations.update_one(
        {"id": invitation_id},
        {"$set": {"status": "cancelled"}}
    )
    
    return {"message": "Поканата е отменена"}

EMAIL_NOT_VERIFIED_FOR_INVITATION = "Първо потвърдете имейла си с кода, който ви изпратихме - после влезте във фирмата."


@router.post("/invitations/accept")
@limiter.limit("10/minute")
async def accept_invitation(request: Request, current_user: User = Depends(get_current_user)):
    """Приема покана по код"""
    body = await request.json()
    return await accept_invitation_code(current_user, body.get("code", ""))


async def _join_pilot(current_user: User, code: str) -> dict:
    """The user's company into the pilot with a code typed in after the
    account was made."""
    if current_user.role != "owner" or not current_user.company_id:
        raise HTTPException(status_code=403, detail=pilot.OWNER_ONLY)
    try:
        record = await pilot.join_with_code(server.db, server.scan_credit_service, current_user.company_id, code)
    except pilot.PilotRefused as refused:
        raise HTTPException(status_code=400, detail=refused.message)
    company = await server.db.companies.find_one({"id": current_user.company_id}, {"_id": 0})
    return {
        "message": f"Фирмата ви е в пилота до {pilot.local_date_text(record['until'])}: "
                   f"{pilot.PILOT_CREDITS} AI кредита на месец.",
        "company": company,
    }


async def accept_invitation_code(current_user: User, raw_code: str) -> dict:
    """Joins the company of an invitation - from the code typed in, or the
    one kept at registration until the email was confirmed. Only an account
    whose email is confirmed may join: invitations go to a person by their
    email, and an account opened with someone else's email must not walk
    into that person's team."""
    code = codes.clean(raw_code)

    if not code:
        raise HTTPException(status_code=400, detail="Въведете код на поканата")
    # A code for the pilot brings the company the user is in, by its owner -
    # it goes to no one in particular, so it does not wait for the email.
    if await pilot.is_pilot_code(server.db, code):
        return await _join_pilot(current_user, code)
    if not current_user.email_verified:
        raise HTTPException(status_code=403, detail=EMAIL_NOT_VERIFIED_FOR_INVITATION)

    invitation, problem = await pending_invitation(code)
    if not invitation:
        raise HTTPException(status_code=404 if problem == INVALID_INVITATION else 400, detail=problem)

    # If the invitation was issued to a specific email, only that account may accept it
    if invitation.get("email") and invitation["email"].lower() != current_user.email.lower():
        raise HTTPException(status_code=403, detail=INVITATION_OTHER_EMAIL)
    # The owner trying the link on their own phone: not theirs to take.
    if invitation["company_id"] == current_user.company_id:
        raise HTTPException(status_code=400, detail=OWN_COMPANY_INVITATION)

    # Accountant AND owner invitations don't require leaving your current
    # company first - a счетоводител can hold access to several client
    # companies at once (see /companies/switch), and someone becoming a
    # co-owner here very plausibly already owns a different business
    # elsewhere. Every other role keeps the one-company rule, UNLESS the
    # current company would be left with no one in it anyway (e.g. the
    # throwaway company that registration auto-creates for someone who
    # wasn't invited yet) - in that case there's no one to strand, so let
    # them switch straight over.
    if invitation["role"] not in ("accountant", "owner") and current_user.company_id:
        if await company_has_other_members(current_user.company_id, current_user.user_id):
            raise HTTPException(status_code=400, detail="Вече сте член на фирма. Първо напуснете текущата фирма.")

    # The rights exactly as ticked in the invitation, with the version of
    # the list they were ticked from - nothing added on top when read.
    invitation_permissions, rights_version = invitation_rights(invitation)

    # Preserve whatever company/role the user is switching away from as a
    # membership, so they can switch back to it later - unless it is the
    # company made at sign-up and never used (a code that did not work
    # once made one): nothing in it to switch back to, and no second
    # company to puzzle over.
    if current_user.company_id:
        if (
            invitation["role"] in TEAM_ROLES and current_user.role == "owner"
            and await untouched_own_company(current_user.company_id, current_user.user_id)
        ):
            await remove_untouched_company(current_user.company_id)
        else:
            await ensure_membership(current_user.user_id, current_user.company_id, current_user.role, current_user.permissions)
    await ensure_membership(
        current_user.user_id, invitation["company_id"], invitation["role"], invitation_permissions, rights_version,
    )

    # Accept invitation - link user to company (this becomes their new
    # active company/role; for a счетоводител accepting a 2nd+ invitation
    # this switches them into the newly-joined company)
    await server.db.users.update_one(
        {"user_id": current_user.user_id},
        {"$set": {
            "company_id": invitation["company_id"],
            "role": invitation["role"],
            "permissions": invitation_permissions,
            "permissions_schema_version": rights_version,
        }}
    )

    # Mark invitation as accepted
    await server.db.invitations.update_one(
        {"id": invitation["id"]},
        {"$set": {"status": "accepted"}}
    )
    # The person of the team it was for gets this account - with their
    # shifts and notes; without one, the team list finds or makes theirs.
    if invitation.get("employee_id"):
        await people.take_card(server.db, invitation["company_id"], invitation["employee_id"], current_user.user_id)
    await people.sync_company(server.db, invitation["company_id"])
    
    # Get company info
    company = await server.db.companies.find_one({"id": invitation["company_id"]}, {"_id": 0})
    
    return {
        "message": f"Успешно се присъединихте към {company['name'] if company else 'фирмата'}",
        "company": company
    }

@router.get("/companies/memberships")
async def get_company_memberships(current_user: User = Depends(get_current_user)):
    """Списък с всички фирми, до които потребителят има достъп (за
    счетоводители с достъп до няколко фирми клиенти) - използва се за
    менюто за превключване на активната фирма."""
    memberships = await server.db.company_memberships.find(
        {"user_id": current_user.user_id}, {"_id": 0}
    ).to_list(100)
    # A person of a team still holding the company once made for them and
    # never used (joined before such a company went on joining): it goes.
    if current_user.role in TEAM_ROLES:
        for membership in [m for m in memberships if m.get("role") == "owner" and m["company_id"] != current_user.company_id]:
            if await untouched_own_company(membership["company_id"], current_user.user_id):
                await remove_untouched_company(membership["company_id"])
                memberships.remove(membership)

    # Backfill: make sure the currently-active company is always
    # represented, even for users who never went through /companies/switch
    if current_user.company_id and not any(m["company_id"] == current_user.company_id for m in memberships):
        await ensure_membership(current_user.user_id, current_user.company_id, current_user.role, current_user.permissions)
        memberships.append({"company_id": current_user.company_id, "role": current_user.role})

    company_ids = [m["company_id"] for m in memberships]
    companies = await server.db.companies.find(
        {"id": {"$in": company_ids}}, {"_id": 0, "id": 1, "name": 1}
    ).to_list(1000)
    company_names = {c["id"]: c["name"] for c in companies}

    result = []
    for m in memberships:
        result.append({
            "company_id": m["company_id"],
            "company_name": company_names.get(m["company_id"], "—"),
            "role": m["role"],
            "is_active": m["company_id"] == current_user.company_id,
        })

    result.sort(key=lambda m: (not m["is_active"], m["company_name"]))
    return result

@router.post("/companies/switch")
async def switch_active_company(request: Request, current_user: User = Depends(get_current_user)):
    """Превключва коя фирма е активна за потребителя. Работи само за фирми,
    за които вече има запис в company_memberships (собствена фирма или
    приета покана като счетоводител)."""
    body = await request.json()
    target_company_id = body.get("company_id")
    if not target_company_id:
        raise HTTPException(status_code=400, detail="Липсва company_id")

    if target_company_id == current_user.company_id:
        user_doc = await server.db.users.find_one({"user_id": current_user.user_id}, {"_id": 0})
        assert user_doc is not None  # current_user was just authenticated from this same user_id
        return sanitize_user(user_doc)

    membership = await server.db.company_memberships.find_one({
        "user_id": current_user.user_id,
        "company_id": target_company_id,
    })
    if not membership:
        raise HTTPException(status_code=403, detail="Нямате достъп до тази фирма")

    # Preserve the company/role we're switching away from as a membership
    if current_user.company_id:
        await ensure_membership(current_user.user_id, current_user.company_id, current_user.role, current_user.permissions)

    await server.db.users.update_one(
        {"user_id": current_user.user_id},
        {"$set": {"company_id": target_company_id, **membership_rights(membership)}}
    )

    user_doc = await server.db.users.find_one({"user_id": current_user.user_id}, {"_id": 0})
    return sanitize_user(user_doc)

@router.post("/company/leave")
async def leave_company(current_user: User = Depends(get_current_user)):
    """Напускане на фирма (не може Owner)"""
    if not current_user.company_id:
        raise HTTPException(status_code=400, detail="Не сте член на фирма")

    if current_user.role == "accountant":
        # Just drop this one client relationship - switch back to another
        # membership (typically their own home company) if they have one.
        await end_membership(current_user.user_id, current_user.company_id)
        return {"message": "Успешно напуснахте фирмата"}

    if current_user.role == "owner":
        # Leaving is fine as long as at least one OTHER owner remains to
        # keep the company running - with a co-owner still in place, other
        # (non-owner) teammates aren't being stranded either. Only a truly
        # sole owner of a company that has other people in it is blocked,
        # since there'd be no one left with owner authority at all.
        other_owners = await server.db.users.count_documents({
            "company_id": current_user.company_id, "role": "owner", "user_id": {"$ne": current_user.user_id}
        })
        if other_owners == 0 and await company_has_other_members(current_user.company_id, current_user.user_id):
            raise HTTPException(status_code=400, detail="Вие сте единственият собственик на фирма с други членове. Добавете друг собственик, преди да напуснете.")

    # Out for good: the membership goes too, or the company switcher would
    # bring them straight back (server.end_membership).
    await end_membership(current_user.user_id, current_user.company_id)

    return {"message": "Успешно напуснахте фирмата"}

@router.get("/notifications/settings", response_model=NotificationSettings)
async def get_notification_settings(current_user: User = Depends(get_current_user)):
    settings = await server.db.notification_settings.find_one({"user_id": current_user.user_id}, {"_id": 0})
    if not settings:
        # Create default settings
        default_settings = NotificationSettings(user_id=current_user.user_id)
        await server.db.notification_settings.insert_one(default_settings.model_dump())
        return default_settings
    return NotificationSettings(**settings)

@router.put("/notifications/settings", response_model=NotificationSettings)
async def update_notification_settings(
    settings_update: NotificationSettingsUpdate,
    current_user: User = Depends(get_current_user)
):
    update_data = {k: v for k, v in settings_update.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc)

    if "periodic_dates" in update_data:
        update_data["periodic_dates"] = sorted(set(update_data["periodic_dates"]))
    existing = await server.db.notification_settings.find_one({"user_id": current_user.user_id}, {"_id": 0})

    if not existing:
        # Create new settings
        new_settings = NotificationSettings(user_id=current_user.user_id, **update_data)
        await server.db.notification_settings.insert_one(new_settings.model_dump())
        return new_settings
    
    await server.db.notification_settings.update_one(
        {"user_id": current_user.user_id},
        {"$set": update_data}
    )
    
    updated = await server.db.notification_settings.find_one({"user_id": current_user.user_id}, {"_id": 0})
    return NotificationSettings(**updated)

# Settings an owner clears by sending null - back to the default: the
# profit tax rate goes back to the law's for the legal form.
CLEARABLE_COMPANY_FIELDS = ("profit_tax_percent",)


def _cleared_fields(payload: BaseModel) -> Dict[str, str]:
    """The clearable settings sent as null - for $unset."""
    return {
        field: "" for field in CLEARABLE_COMPANY_FIELDS
        if field in payload.model_fields_set and getattr(payload, field) is None
    }


@router.post("/company", response_model=Company)
async def create_or_update_company(company_data: CompanyCreate, current_user: User = Depends(get_current_user)):
    """Създава нова фирма или обновява съществуваща (само Owner може да редактира)"""
    
    # Check if user already has a company
    user_doc = await server.db.users.find_one({"user_id": current_user.user_id}, {"_id": 0})
    
    if user_doc and user_doc.get("company_id"):
        # User has a company - only owner can edit
        if user_doc.get("role") != "owner":
            raise HTTPException(status_code=403, detail="Само титулярят може да редактира данните на фирмата")
        
        # Update existing company
        update_data = {k: v for k, v in company_data.model_dump().items() if v is not None}
        update_data["updated_at"] = datetime.now(timezone.utc)
        cleared = _cleared_fields(company_data)
        
        # Don't allow EIK change if company has other users
        other_users = await server.db.users.count_documents({
            "company_id": user_doc["company_id"],
            "user_id": {"$ne": current_user.user_id}
        })
        if other_users > 0 and "eik" in update_data:
            existing = await server.db.companies.find_one({"id": user_doc["company_id"]})
            if existing and existing.get("eik") != update_data["eik"]:
                raise HTTPException(status_code=400, detail="Не може да се промени ЕИК на фирма с други потребители")
        
        await server.db.companies.update_one(
            {"id": user_doc["company_id"]},
            {"$set": update_data, **({"$unset": cleared} if cleared else {})}
        )
        
        updated_company = await server.db.companies.find_one({"id": user_doc["company_id"]}, {"_id": 0})
        return Company(**updated_company)
    else:
        # Check if company with this EIK already exists
        existing_company = await server.db.companies.find_one({"eik": company_data.eik}, {"_id": 0})
        
        if existing_company:
            raise HTTPException(status_code=400, detail="Фирма с този ЕИК вече съществува. Използвайте код за присъединяване.")
        
        # Create new company
        company = Company(**company_data.model_dump())
        await server.db.companies.insert_one(company.model_dump())
        
        # Link current user to this company as owner
        await server.db.users.update_one(
            {"user_id": current_user.user_id},
            {"$set": {"company_id": company.id, "role": "owner", "permissions": resolve_permissions("owner", None)}}
        )
        
        return company

@router.post("/companies", response_model=Company)
async def create_additional_company(company_data: CompanyCreate, current_user: User = Depends(get_current_user)):
    """Създава ДОПЪЛНИТЕЛНА фирма за потребител, който вече притежава (или
    членува в) поне една - за собственик на няколко отделни фирми/ООД-та.
    За разлика от POST /company (което създава само ако потребителят
    изобщо няма фирма, иначе редактира текущата), този endpoint винаги
    създава нова фирма, запазва достъпа до старата чрез company_memberships
    (същият механизъм, по който счетоводител държи няколко клиента) и
    превключва потребителя в новата - той може да се върне към старата по
    всяко време през превключвателя на фирми."""
    existing_company = await server.db.companies.find_one({"eik": company_data.eik}, {"_id": 0})
    if existing_company:
        raise HTTPException(status_code=400, detail="Фирма с този ЕИК вече съществува. Използвайте код за присъединяване.")

    company = Company(**company_data.model_dump())
    await server.db.companies.insert_one(company.model_dump())

    if current_user.company_id:
        await ensure_membership(current_user.user_id, current_user.company_id, current_user.role, current_user.permissions)
    permissions = resolve_permissions("owner", None)
    await ensure_membership(current_user.user_id, company.id, "owner", permissions)

    await server.db.users.update_one(
        {"user_id": current_user.user_id},
        {"$set": {"company_id": company.id, "role": "owner", "permissions": permissions}}
    )
    return company

@router.get("/company", response_model=Optional[Company])
async def get_my_company(current_user: User = Depends(get_current_user)):
    """Връща фирмата на текущия потребител"""
    user_doc = await server.db.users.find_one({"user_id": current_user.user_id}, {"_id": 0})
    
    if not user_doc or not user_doc.get("company_id"):
        return None
    
    company = await server.db.companies.find_one({"id": user_doc["company_id"]}, {"_id": 0})
    if not company:
        return None
    
    return Company(**company)

@router.put("/company", response_model=Company)
async def update_company(company_update: CompanyUpdate, current_user: User = Depends(get_current_user)):
    """Обновява фирмата на текущия потребител (само Owner)"""
    user_doc = await server.db.users.find_one({"user_id": current_user.user_id}, {"_id": 0})

    if not user_doc or not user_doc.get("company_id"):
        raise HTTPException(status_code=404, detail="Нямате свързана фирма. Първо създайте фирма.")

    if user_doc.get("role") != "owner":
        raise HTTPException(status_code=403, detail="Само титулярят може да редактира данните на фирмата")

    update_data = {k: v for k, v in company_update.model_dump().items() if v is not None}
    cleared = _cleared_fields(company_update)
    if not update_data and not cleared:
        raise HTTPException(status_code=400, detail="Няма данни за обновяване")
    
    update_data["updated_at"] = datetime.now(timezone.utc)
    
    await server.db.companies.update_one(
        {"id": user_doc["company_id"]},
        {"$set": update_data, **({"$unset": cleared} if cleared else {})}
    )
    
    updated_company = await server.db.companies.find_one({"id": user_doc["company_id"]}, {"_id": 0})
    return Company(**updated_company)

class ModulesUpdate(BaseModel):
    modules: Dict[str, bool]


@router.get("/company/getting-started")
async def getting_started(current_user: User = Depends(get_current_user)):
    """A new business's first steps, for Home's "Започни оттук" to tick
    off: a day's revenue entered, a supplier invoice saved, an expense
    without invoice, an invoice issued to a customer. Each is whether the
    business has one at all - nothing more is read."""
    _, scope = await get_company_scope(current_user)

    async def has_any(collection: str, extra: Optional[Dict[str, Any]] = None) -> bool:
        return bool(await server.db[collection].find_one({**scope, **(extra or {})}, {"_id": 1}))

    return {
        "revenue": await has_any("daily_revenue"),
        "invoice": await has_any("invoices"),
        "expense": await has_any("expenses"),
        "issued": await has_any("billing_documents", {"doc_type": "invoice"}),
    }


@router.get("/company/modules")
async def get_company_modules(current_user: User = Depends(get_current_user)):
    """The parts of the program this business uses - for everyone in it (the
    menus follow), set by the owner."""
    company_id, _ = await get_company_scope(current_user)
    return {"modules": await modules_for_company(company_id), "can_edit": current_user.role == "owner" and bool(company_id)}


@router.put("/company/modules")
async def update_company_modules(payload: ModulesUpdate, current_user: User = Depends(get_current_user)):
    """The owner says which parts the business uses. Leaving one out hides
    it and keeps what was entered in it."""
    if current_user.role != "owner" or not current_user.company_id:
        raise HTTPException(status_code=403, detail="Само собственикът избира какво ползва бизнесът")
    unknown = sorted(set(payload.modules) - set(BUSINESS_MODULES))
    if unknown:
        raise HTTPException(status_code=400, detail=f"Непознат модул: {', '.join(unknown)}")
    company = await server.db.companies.find_one({"id": current_user.company_id}, {"_id": 0, "modules": 1})
    before = company_modules(company)
    modules = {**before, **payload.modules}
    await server.db.companies.update_one(
        {"id": current_user.company_id},
        {"$set": {"modules": modules, "updated_at": datetime.now(timezone.utc)}},
    )
    changed = {module: on for module, on in modules.items() if before.get(module) != on}
    if changed:
        await audit_service.log_action(
            user_id=current_user.user_id, user_name=current_user.name, action="update", entity_type="company_modules",
            entity_id=current_user.company_id, company_id=current_user.company_id, details={"modules": changed},
        )
    return {"modules": modules, "can_edit": True}


@router.get("/company/closed-date-exceptions", response_model=List[ClosedDateException])
async def get_closed_date_exceptions(current_user: User = Depends(get_current_user)):
    """Връща еднократните изключения от седмичния график (празници,
    извънредни затваряния или отваряния)."""
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        return []
    exceptions = await server.db.closed_date_exceptions.find(
        {"company_id": company_id}, {"_id": 0}
    ).sort("date", 1).to_list(2000)
    return [ClosedDateException(**e) for e in exceptions]

@router.put("/company/closed-date-exceptions", response_model=ClosedDateException)
async def upsert_closed_date_exception(payload: ClosedDateExceptionUpsert, current_user: User = Depends(get_current_user)):
    """Добавя/обновява изключение за конкретна дата (само Owner)."""
    require_permission(current_user, "manage_company")
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате фирма")

    existing = await server.db.closed_date_exceptions.find_one({"company_id": company_id, "date": payload.date})
    if existing:
        await server.db.closed_date_exceptions.update_one(
            {"company_id": company_id, "date": payload.date},
            {"$set": {"closed": payload.closed, "label": payload.label}}
        )
        saved = await server.db.closed_date_exceptions.find_one({"company_id": company_id, "date": payload.date}, {"_id": 0})
    else:
        exception = ClosedDateException(company_id=company_id, date=payload.date, closed=payload.closed, label=payload.label)
        await server.db.closed_date_exceptions.insert_one(exception.model_dump())
        saved = exception.model_dump()
    return ClosedDateException(**saved)

@router.delete("/company/closed-date-exceptions/{date}")
async def delete_closed_date_exception(date: str, current_user: User = Depends(get_current_user)):
    """Премахва изключение за дата - денят се връща към седмичния график по подразбиране."""
    require_permission(current_user, "manage_company")
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате фирма")
    result = await server.db.closed_date_exceptions.delete_one({"company_id": company_id, "date": date})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Няма изключение за тази дата")
    return {"message": "Изключението е премахнато"}

@router.get("/company/open-days-count")
async def get_open_days_count(start_date: str, end_date: str, current_user: User = Depends(get_current_user)):
    """Брой работни (неизключени) дни в затворен интервал [start_date, end_date]
    (YYYY-MM-DD, включително двата края) - използва се за коректно смятане
    на среден дневен оборот, без почивните дни да го влачат надолу."""
    company_id, _ = await get_company_scope(current_user)
    closed_weekdays, exceptions_map = await get_closed_days_lookup(company_id)

    start = datetime.strptime(start_date, "%Y-%m-%d").date()
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    if end < start:
        raise HTTPException(status_code=400, detail="Крайната дата е преди началната")

    total_days = (end - start).days + 1
    if total_days > 1827:  # ~5 years - far more than any real averaging window needs
        raise HTTPException(status_code=400, detail="Периодът е твърде голям (максимум 5 години)")
    open_days = 0
    d = start
    while d <= end:
        date_str = d.strftime("%Y-%m-%d")
        if not is_date_closed(date_str, closed_weekdays, exceptions_map):
            open_days += 1
        d += timedelta(days=1)

    return {"open_days": open_days, "closed_days": total_days - open_days, "total_days": total_days}

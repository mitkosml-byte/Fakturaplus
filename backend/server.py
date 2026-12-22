from fastapi import FastAPI, APIRouter, HTTPException, Depends, UploadFile, File, Response, Request, BackgroundTasks
from fastapi.responses import StreamingResponse, JSONResponse
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import asyncio
import contextvars
import math
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from pydantic import BaseModel, Field, EmailStr, ValidationError, model_validator
from typing import Annotated, List, Optional, Dict, Any, Literal, Tuple
from enum import Enum
import uuid
from datetime import datetime, timezone, timedelta, date
import base64
import httpx
import io
import re
import statistics
import json
import difflib
import hashlib
import ipaddress
from passlib.context import CryptContext
import certifi
from anthropic import AsyncAnthropic
import anthropic as anthropic_sdk
import stripe

# The anthropic SDK's HTTP client (httpx2) verifies TLS against the
# operating system's native certificate store by default. That store isn't
# reliably populated on minimal container hosts (Render's included), which
# surfaces as a generic httpx2 "Connection error" on every request with no
# other symptom. Pointing it at certifi's bundled CA file (what every other
# HTTP client in this app already relies on) sidesteps the OS store entirely.
os.environ.setdefault('SSL_CERT_FILE', certifi.where())

# Rate limiting
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

# Imported at module scope (not down with the other services/* imports
# further below) because PurchaseCustomRequest's Field(...) bounds, defined
# early in this file, need its constants to exist already at class-body
# evaluation time - unlike a plain function body, that isn't deferred to
# first call.
import services.scan_credit_service as scan_credit_service_module
from services.scan_credit_service import CreditHold, ScanCreditService
from services import ai_pause
from services import plans as plans_service
from services import people as people_service
from services.business_calendar import (
    BUSINESS_TZ, OPEN_END, OPEN_START, Period, business_day, day_start_utc, days_in_month, is_stored_day,
    now_local, stored_day, today_local,
)
# Private: the routers that `from server import *` keep their own add_months.
from services.business_calendar import add_months as _add_months
from services import revenue_vat
from services.money_text import fmt_amount, fmt_eur
from services.money import cents
from services.month_names import MONTHS_BG as _MONTHS_BG_GENITIVE
from services import error_log
from services import error_text
from services import object_storage
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exception_handlers import http_exception_handler as fastapi_http_exception_handler

ROOT_DIR = Path(__file__).parent

# cursor.to_list(ALL_ROWS) = every matching document - never a silent first-N
# slice of data that feeds a sum. (Motor's stubs type the length as int; the
# driver takes None for "all", hence Any.)
ALL_ROWS: Any = None
load_dotenv(ROOT_DIR / '.env')

# Environment
IS_PRODUCTION = os.environ.get('ENVIRONMENT', 'development') == 'production'

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def client_address(request: Request) -> str:
    """The address of the person behind a request, for the rate limits.

    The app runs behind the host's proxies, so the connection itself comes
    from a proxy every visitor shares - one limit for everybody. Each proxy
    appends the address it saw to X-Forwarded-For, and a visitor can write
    anything at the left of that list, so it is read from the right: the
    first public address there is the one the host's edge saw, the
    visitor's own. Private and loopback addresses are proxies inside the
    host's network. Without one (a direct request, a test), the connection's."""
    forwarded = request.headers.get("x-forwarded-for", "")
    for part in reversed(forwarded.split(",")):
        try:
            address = ipaddress.ip_address(part.strip())
        except ValueError:
            continue
        if address.is_global:
            return str(address)
    return get_remote_address(request)


# Rate limiter
limiter = Limiter(key_func=client_address)

# MongoDB connection. serverSelectionTimeoutMS caps how long any single
# operation waits to find a usable server - without it, the driver's
# 30s-per-attempt default means the ~12 sequential index-creation calls in
# create_indexes() below can take minutes to fail if the database is
# unreachable at startup, which blocks the port binding that Render (and
# any other host) waits on to consider the deploy alive.
mongo_url = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
# Explicit generic parameter (as a STRING annotation - the installed
# motor version's AsyncIOMotorClient isn't actually subscriptable at
# runtime despite its .pyi stub declaring it generic, so a real
# `AsyncIOMotorClient[Dict[str, Any]]` expression here would raise
# TypeError on import; a string annotation is read by mypy but never
# evaluated by Python). Without this, mypy can't infer _DocumentType
# from this call and silently falls back to treating every
# db.<collection>.find_one/find/etc. result as None - the single
# largest source of noise in this file's type-check output.
# The motor wheel itself ships no motor_asyncio.pyi (a clean install, as
# in CI): there AsyncIOMotorClient is a runtime-made class mypy cannot use
# as a type - the ignores below are for that case only.
client: "AsyncIOMotorClient[Dict[str, Any]]" = AsyncIOMotorClient(mongo_url, serverSelectionTimeoutMS=5000)  # type: ignore[valid-type,unused-ignore]
db = client[os.environ.get('DB_NAME', 'test_database')]  # type: ignore[index,unused-ignore]

# AI features (OCR scanning, AI item merge, AI ROI insights) run on the
# Anthropic API directly. Disabled automatically when no key is configured
# (e.g. a fresh deploy before the Render env var is set), so the rest of the
# app keeps working without them.
ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
AI_FEATURES_ENABLED = bool(ANTHROPIC_API_KEY)
anthropic_client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY) if AI_FEATURES_ENABLED else None

# Outgoing email (password-reset codes) via Resend's REST API. Same
# disabled-until-configured pattern as the AI features above - the rest of
# the app, including registration/login, works without it.
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
RESEND_FROM_EMAIL = os.environ.get('RESEND_FROM_EMAIL', 'Pulse AI <onboarding@resend.dev>')
EMAIL_FEATURES_ENABLED = bool(RESEND_API_KEY)

# The person who runs the program (not a role in any company): reads the
# feedback inbox and sees every company's errors on the status screen.
# Nobody when it is not set.
ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL', '').strip().lower()


def is_app_admin(email: Optional[str]) -> bool:
    return bool(ADMIN_EMAIL) and (email or '').strip().lower() == ADMIN_EMAIL


# A second step at login is required of whoever sees all of a business's
# money and people - the owner and the accountant - after TWO_FACTOR_GRACE_DAYS
# from the day this came in, or from the day the account was opened. Until
# then Home asks for it; after, the app only opens the screen that turns it
# on. TWO_FACTOR_REQUIRED=false lifts the requirement.
TWO_FACTOR_REQUIRED = os.environ.get('TWO_FACTOR_REQUIRED', 'true').strip().lower() != 'false'
TWO_FACTOR_REQUIRED_ROLES = ("owner", "accountant")
TWO_FACTOR_GRACE_DAYS = 14
TWO_FACTOR_REQUIRED_FROM = datetime(2026, 11, 26, tzinfo=timezone.utc)
# What an account that is past its day may still reach: itself, turning the
# second step on, its email, its password - and leaving.
TWO_FACTOR_SETUP_PATHS = {
    "/api/auth/me", "/api/auth/logout", "/api/auth/2fa", "/api/auth/2fa/setup", "/api/auth/2fa/enable",
    "/api/auth/verify-email", "/api/auth/verify-email/resend", "/api/auth/change-password", "/api/client-errors",
}


def two_factor_due(user_doc: Dict[str, Any]) -> Optional[datetime]:
    """By when this account must have the second step on - None when it
    need not (its role, the setting, or it is on already)."""
    if not TWO_FACTOR_REQUIRED or user_doc.get("role") not in TWO_FACTOR_REQUIRED_ROLES:
        return None
    if (user_doc.get("two_factor") or {}).get("method") or user_doc.get("two_factor_enabled"):
        return None
    opened = user_doc.get("created_at")
    if isinstance(opened, datetime):
        opened = opened if opened.tzinfo else opened.replace(tzinfo=timezone.utc)
    else:
        opened = TWO_FACTOR_REQUIRED_FROM
    return max(opened, TWO_FACTOR_REQUIRED_FROM) + timedelta(days=TWO_FACTOR_GRACE_DAYS)


def email_is_verified(user_doc: Dict[str, Any]) -> bool:
    """Whether the account's email was confirmed with the code sent to it.
    An account from before the check (no mark) counts as confirmed; so does
    every account while the program sends no email - there is no code to
    send then, and nobody may be held back by a step they cannot take."""
    if not EMAIL_FEATURES_ENABLED:
        return True
    return user_doc.get("email_verified") is not False


# The background jobs and how often each runs (seconds), in the order the
# status screen lists them.
JOB_INTERVALS: Dict[str, int] = {
    "morning_push": 600,
    "calendar_reminders": 180,
    "recurring_expenses": 3600,
    "team_moments": 3600,
    "budget_alerts": 3600,
    "scan_credits": 3600,
    "backup_email": 3600,
    "daily_backup": 3600,
    "photos_to_storage": 3600,
}

# Stripe (scan-credit purchases, see SCAN CREDITS below). Same
# disabled-until-configured pattern as the AI/email features above - the
# purchase/auto-reload endpoints return a clear 503 instead of crashing
# until both keys are set on the deploy. STRIPE_WEBHOOK_SECRET is what lets
# /webhooks/stripe cryptographically verify that a request claiming "this
# payment succeeded" really came from Stripe and wasn't forged by a client -
# without it, balance credits would be impossible to secure.
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
BILLING_ENABLED = bool(STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET)
if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

# Temporary pause switch for the AI credits (every AI action a person
# starts costs one), set via a Render env var - not a per-company setting,
# since this is meant for "I'm between billing setups, let everyone use AI
# for free for now" rather than an ongoing per-customer discount. While off,
# no AI action blocks on an empty balance or takes a credit, so turning it
# back on later resumes exactly where the balance was left, instead of
# having silently drained it to a large negative number the whole time.
SCAN_CREDITS_ENFORCED = os.environ.get('SCAN_CREDITS_ENFORCED', 'true').strip().lower() != 'false'

async def send_email(to_email: str, subject: str, html_body: str,
                     attachments: Optional[List[Dict[str, str]]] = None) -> bool:
    """Sends an email through Resend; attachments are {"filename",
    "content" (base64)}. False when email is not set up or it failed."""
    if not EMAIL_FEATURES_ENABLED:
        return False
    payload: Dict[str, Any] = {"from": RESEND_FROM_EMAIL, "to": [to_email], "subject": subject, "html": html_body}
    if attachments:
        payload["attachments"] = attachments
    try:
        async with httpx.AsyncClient() as client_http:
            resp = await client_http.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {RESEND_API_KEY}"},
                json=payload,
                timeout=60.0 if attachments else 10.0,
            )
            if resp.status_code >= 300:
                logger.error(f"Resend API error {resp.status_code}: {resp.text}")
                return False
            return True
    except Exception as e:
        logger.error(f"Failed to send email via Resend: {e}")
        return False

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup - calls resolved at runtime (the module finishes executing,
    # defining each of these, well before the ASGI server ever fires this
    # event), in the same order the old @app.on_event("startup") handlers
    # below used to register in.
    await start_morning_push_loop()
    await start_calendar_reminder_loop()
    await start_budget_alert_loop()
    await start_scan_credit_depletion_loop()
    await start_recurring_expense_loop()
    await start_backup_email_loop()
    await start_daily_backup_loop()
    await start_photo_move_loop()
    await team_moments_router.start_team_moments_loop()
    await create_indexes()
    await run_data_migrations()
    yield
    # Shutdown
    await shutdown_db_client()

# Create the main app
app = FastAPI(
    title="Invoice Manager API",
    version="1.0.0",
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    lifespan=lifespan,
)

# Add rate limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]  # slowapi's documented handler; Starlette's stub wants Callable[[Request, Exception], ...]


async def _unexpected_error(request: Request, error: Exception) -> JSONResponse:
    """A request the server could not answer: written to the error log -
    with the company, when the person is signed in - and answered with a
    plain 500 the app can show."""
    user = await get_current_user_optional(request)
    route = request.scope.get("route")
    await error_log.record_exception(
        db, error, source="server",
        where=f"{request.method} {getattr(route, 'path', None) or request.url.path}",
        company_id=user.company_id if user else None,
        user_id=user.user_id if user else None,
        path=request.url.path,
    )
    message = "Нещо се обърка на сървъра. Опитайте отново."
    if error_text.wants_english(request.headers.get("x-app-language")):
        message = error_text.to_english(message)
    response = JSONResponse(status_code=500, content={"detail": message})
    # This answer is sent from outside the CORS layer: without these the
    # browser hides it and the app only sees "no connection".
    origin = request.headers.get("origin")
    if origin and origin in _cors_origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Vary"] = "Origin"
    return response


app.add_exception_handler(Exception, _unexpected_error)


async def _refusal_in_app_language(request: Request, exc: Exception) -> Response:
    """A refusal in the app's language: the app says which with the
    X-App-Language header; in English the message is given in English
    (services/error_text), in Bulgarian as it is written."""
    assert isinstance(exc, StarletteHTTPException)
    if error_text.wants_english(request.headers.get("x-app-language")):
        exc = StarletteHTTPException(
            status_code=exc.status_code, detail=error_text.localize(exc.detail), headers=getattr(exc, "headers", None),
        )
    return await fastapi_http_exception_handler(request, exc)


app.add_exception_handler(StarletteHTTPException, _refusal_in_app_language)

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# Configure logging - less verbose in production
log_level = logging.WARNING if IS_PRODUCTION else logging.INFO
logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ===================== MODELS =====================

class Company(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str  # Име на фирмата
    eik: str  # ЕИК/Булстат
    vat_number: Optional[str] = None  # ДДС номер (BG + ЕИК)
    mol: Optional[str] = None  # МОЛ (Материално отговорно лице)
    address: Optional[str] = None  # Адрес
    city: Optional[str] = None  # Град
    phone: Optional[str] = None  # Телефон
    email: Optional[str] = None  # Имейл
    bank_name: Optional[str] = None  # Банка
    bank_iban: Optional[str] = None  # IBAN
    # Регистрирана по ЗДДС: None = по ДДС номера в профила (company_vat_registered).
    # Прагът и регистрацията са работа на счетоводството - тук е само фактът.
    vat_registered: Optional[bool] = None
    # Дни от седмицата, в които фирмата обичайно е затворена (0=понеделник
    # ... 6=неделя, Python date.weekday() конвенция) - изключват се от
    # статистиките за среден дневен оборот вместо да се броят за дни с
    # нулев оборот. None/липсващо поле = не е конфигурирано (нищо не се
    # изключва), за да не променя поведението на вече съществуващи фирми.
    closed_weekdays: Optional[List[int]] = None
    # The parts of the program the business uses (see BUSINESS_MODULES);
    # absent or missing one = used.
    modules: Optional[Dict[str, bool]] = None
    # The profit tax rate (%) for the net margin on Home; None = the law's
    # for the legal form (services/margins.profit_tax_percent).
    profit_tax_percent: Optional[float] = None
    # The owner's choice: each person sees their own pay, food vouchers and
    # holiday work from the payroll in „Моите пари“ (routers/my_money).
    my_money_pay_visible: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class CompanyCreate(BaseModel):
    name: str
    eik: str
    vat_number: Optional[str] = None
    mol: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    bank_name: Optional[str] = None
    bank_iban: Optional[str] = None
    vat_registered: Optional[bool] = None
    closed_weekdays: Optional[List[int]] = None
    profit_tax_percent: Optional[float] = Field(default=None, ge=0, le=50)

class CompanyUpdate(BaseModel):
    name: Optional[str] = None
    eik: Optional[str] = None
    vat_number: Optional[str] = None
    mol: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    bank_name: Optional[str] = None
    bank_iban: Optional[str] = None
    vat_registered: Optional[bool] = None
    closed_weekdays: Optional[List[int]] = None
    profit_tax_percent: Optional[float] = Field(default=None, ge=0, le=50)

# The parts of the program a business can use or leave out ("Какво ползвам"):
# the till and pocket money, invoices issued to customers, the team and its
# schedule, payroll, fixed assets, the owner's personal wallet. What a
# business leaves out leaves its menus, Home and the signals; whatever it
# entered stays, and comes back with the module. Everything else - expenses,
# supplier invoices, scanning, statistics - every business uses.
BUSINESS_MODULES: Tuple[str, ...] = ("till", "billing", "team", "payroll", "assets", "wallet")


def company_modules(company: Optional[dict]) -> Dict[str, bool]:
    """Which modules the business uses - each one until the owner says not."""
    chosen = (company or {}).get("modules") or {}
    return {module: chosen.get(module) is not False for module in BUSINESS_MODULES}


async def modules_for_company(company_id: Optional[str]) -> Dict[str, bool]:
    company = await db.companies.find_one({"id": company_id}, {"_id": 0, "modules": 1}) if company_id else None
    return company_modules(company)


def company_vat_registered(company: Optional[dict]) -> bool:
    """Whether the business charges and deducts VAT, as the owner set it.
    Not answered yet: as the app always was - registered - and the owner is
    asked once (vat_registration_unanswered) instead of the VAT cards
    vanishing for a registered business that never typed its VAT number."""
    if not company:
        return True
    flag = company.get("vat_registered")
    return flag if isinstance(flag, bool) else True


def vat_registration_unanswered(company: Optional[dict]) -> bool:
    """Not set, and no VAT number to say so - worth one question."""
    if not company:
        return False
    return not isinstance(company.get("vat_registered"), bool) and not str(company.get("vat_number") or "").strip()

# Printed on an invoice of a business not registered for VAT.
VAT_EXEMPT_BASIS = "чл. 113, ал. 9 от ЗДДС"


class User(BaseModel):
    user_id: str
    email: str
    name: str
    picture: Optional[str] = None
    role: str = "staff"  # "owner", "manager", or "staff"
    company_id: Optional[str] = None  # Връзка към фирмата
    permissions: List[str] = Field(default_factory=list)  # Конкретните права за тази фирма - виж ROLE_PERMISSIONS
    password_hash: Optional[str] = None  # За email/password auth
    auth_provider: str = "email"  # "google" or "email"
    has_password: bool = False  # Дали акаунтът има парола (за да предложим "задай парола" на Google потребители)
    # A second step at login (services/two_factor) - only whether it is on
    # and how; its secret and codes never leave the server (sanitize_user).
    two_factor_enabled: bool = False
    two_factor_method: Optional[str] = None
    # By when the second step must be on (owner, accountant), and whether
    # that day has passed (two_factor_due).
    two_factor_due_at: Optional[datetime] = None
    two_factor_overdue: bool = False
    # Whether the email was confirmed with the code sent to it (see
    # email_is_verified); and whether an invitation waits for that.
    email_verified: bool = True
    invite_pending: bool = False
    # The colour style the person chose for their own app (Акаунт → Външен
    # вид) - one of APP_THEMES; none: the program's own, the sky of the day.
    theme: Optional[str] = None
    # How the person reads and enters clock times: "24h" (13:30) or "12h"
    # (1:30 PM); none: 24 hours, as in Bulgaria.
    time_format: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class UserSession(BaseModel):
    user_id: str
    session_token: str
    expires_at: datetime
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Email/Password Auth Models
class UserRegister(BaseModel):
    email: str
    password: str
    name: str
    invitation_code: Optional[str] = None

class UserLogin(BaseModel):
    email: str
    password: str

class ChangePassword(BaseModel):
    current_password: Optional[str] = None  # Не се изисква, ако акаунтът все още няма парола (напр. Google вход)
    new_password: str

class DeleteAccountRequest(BaseModel):
    password: Optional[str] = None  # Не се изисква, ако акаунтът все още няма парола (напр. Google вход)

# The colour styles a person can choose for their own app - the frontend's
# theme/palettes. Each person's own: it changes nobody else's app.
APP_THEMES = ("sky", "indigo", "ocean", "sunset", "graphite")


class UpdateThemeRequest(BaseModel):
    theme: Literal["sky", "indigo", "ocean", "sunset", "graphite"]


class UpdateTimeFormatRequest(BaseModel):
    time_format: Literal["24h", "12h"]


class UpdatePictureRequest(BaseModel):
    picture: Optional[str] = None  # data: URI base64, same convention as invoice/asset/payroll images - null clears it

class PasswordResetCode(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    code: str = Field(default_factory=lambda: uuid.uuid4().hex[:8].upper())
    used: bool = False
    expires_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc) + timedelta(minutes=30))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ForgotPasswordRequest(BaseModel):
    email: str

class ResetPasswordRequest(BaseModel):
    email: str
    code: str
    new_password: str

# Invitation model for user invitations
class Invitation(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    invited_by: str  # user_id на изпращача
    email: Optional[str] = None
    phone: Optional[str] = None
    role: str = "staff"  # Роля за поканения
    permissions: List[str] = Field(default_factory=list)  # Конкретните права, избрани от титуляря при поканата
    code: str = Field(default_factory=lambda: uuid.uuid4().hex[:8].upper())  # 8-символен код
    status: str = "pending"  # "pending", "accepted", "cancelled", "expired"
    expires_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc) + timedelta(days=7))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # The person of the team this access is for (services/people): taken
    # up, the account becomes theirs instead of a new person.
    employee_id: Optional[str] = None
    # The rights list the permissions were ticked from (see sanitize_user):
    # taken up later, they stay exactly as chosen.
    permissions_schema_version: int = Field(default_factory=lambda: PERMISSIONS_SCHEMA_VERSION)

class InvitationCreate(BaseModel):
    email: Optional[str] = None
    phone: Optional[str] = None
    role: str = "staff"
    permissions: Optional[List[str]] = None  # None = ролята по подразбиране
    employee_id: Optional[str] = Field(default=None, max_length=64)

class CompanyMembership(BaseModel):
    """Проследява ВСИЧКИ фирми, до които потребител има достъп - не само
    текущата активна (users.company_id/role). За обикновен owner/manager/
    staff си остава един-единствен запис. За счетоводител с достъп до
    няколко фирми клиенти, това е списъкът, от който се "превключва"
    активната фирма (виж /companies/switch)."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    company_id: str
    role: str
    permissions: List[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class VatTreatment(str, Enum):
    STANDARD_20 = "standard_20"        # Стандартна ставка 20%
    REDUCED_9 = "reduced_9"            # Намалена ставка 9% (хотели, книги...)
    ZERO_RATE = "zero_rate"            # Нулева ставка (износ / ВОД)
    EXEMPT = "exempt"                  # Освободена доставка
    REVERSE_CHARGE = "reverse_charge"  # Обратно начисляване / ВОП (протокол чл.117/чл.84)
    OUTSIDE_SCOPE = "outside_scope"    # Извън обхвата на ЗДДС

# A supplier's credit note (кредитно известие - goods returned, or a
# discount on an earlier invoice) is kept with the invoices, its amounts
# stored below zero: every sum of purchases, VAT credit and supplier totals
# then takes it off by itself. Nothing is owed on it, so it is settled from
# the start, and its lines are what went back, not purchase prices - they
# never enter the price history.
CREDIT_NOTE = "credit_note"
NOT_A_CREDIT_NOTE: Dict[str, Any] = {"document_type": {"$ne": CREDIT_NOTE}}
InvoiceDocumentType = Literal["invoice", "credit_note"]
INVOICE_AMOUNT_FIELDS = ("amount_without_vat", "vat_amount", "total_amount")


def sign_invoice_amounts(document_type: Optional[str], amounts: Dict[str, Any]) -> Dict[str, Any]:
    """The amounts as stored: below zero on a credit note whichever way they
    were typed or printed, never below zero on an invoice (a minus there is
    a credit note entered as an invoice - said, not stored)."""
    signed: Dict[str, Any] = {}
    for field, value in amounts.items():
        if value is None:
            signed[field] = value
            continue
        number = float(value)
        if document_type == CREDIT_NOTE:
            signed[field] = -abs(number) if number else 0.0
        elif number < 0:
            raise ValueError("Отрицателна сума е възможна само при кредитно известие - изберете вида на документа")
        else:
            signed[field] = number
    return signed


class Invoice(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    # None (every invoice before credit notes existed) or "invoice" is an
    # invoice; "credit_note" is a credit note, its amounts below zero.
    document_type: Optional[str] = None
    company_id: Optional[str] = None  # Връзка към фирмата
    # The location it was bought for (routers/locations); None: the whole business.
    location_id: Optional[str] = None
    supplier: str
    supplier_eik: Optional[str] = None  # ЕИК/Булстат на доставчика
    invoice_number: str
    amount_without_vat: float
    vat_amount: float
    total_amount: float
    vat_treatment: Optional[VatTreatment] = None  # ДДС третиране за дневника на покупки
    protocol_number: Optional[str] = None  # Номер на протокол по чл.117 ЗДДС (само за reverse_charge)
    date: datetime
    image_base64: Optional[str] = None  # Legacy - фактури, сканирани преди многостраничната поддръжка
    image_base64s: Optional[List[str]] = None  # Всички страници на сканираната фактура, по ред
    notes: Optional[str] = None
    items: Optional[List[dict]] = None  # Списък с артикули
    # Плащане към доставчика - незададено (None) означава "не се следи",
    # за да не се третират стари фактури (преди тази функционалност) като
    # неплатени по подразбиране.
    payment_method: Optional[str] = None  # cash | bank_transfer | card
    is_paid: bool = False
    # Кумулативна платена сума към момента - "напълно платена" означава
    # paid_amount >= total_amount (is_paid се извежда от това, не обратното).
    # Позволява частично плащане на едра фактура на няколко вноски.
    paid_amount: float = 0.0
    payment_due_date: Optional[datetime] = None  # само при bank_transfer
    paid_at: Optional[datetime] = None
    # Each payment to the supplier on an invoice by bank: {id, amount, date
    # "YYYY-MM-DD", method} - in parts, each on its own day, as with what
    # customers pay (paid_amount is their sum, plus any paid before there
    # was a history).
    payments: List[Dict[str, Any]] = []
    # Set when this is the purchase invoice of a fixed asset (routers/assets):
    # not an expense of its day then - the asset's depreciation is.
    asset_id: Optional[str] = None
    # A credit note: the invoice it corrects, as printed ("към фактура №")
    # and, once that invoice is in, the link to it (settle_credited_invoice).
    credited_invoice_number: Optional[str] = None
    credited_invoice_id: Optional[str] = None
    # An invoice: what credit notes to it took off - no longer owed; past
    # what is left to pay, it is the supplier's to refund or offset.
    credited_amount: float = 0.0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Invoice Item models
class InvoiceItem(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str  # Име на артикула
    quantity: float = 1  # Количество
    unit: str = "бр."  # Мерна единица (бр., кг., л., м.)
    unit_price: float  # Единична цена без ДДС
    total_price: float  # Обща цена без ДДС
    vat_amount: float = 0  # ДДС за артикула

class InvoiceItemCreate(BaseModel):
    name: str
    quantity: float = Field(default=1, gt=0)
    unit: str = "бр."
    # Negative is legitimate here - a discount/rebate line ("отстъпка")
    # printed as its own row on the invoice is a real, common pattern, not
    # a bad OCR read; total_price/vat_amount below follow the same sign
    # when computed from it (quantity * a negative unit_price).
    unit_price: float
    total_price: Optional[float] = None  # Ако не е подадено, се изчислява
    vat_amount: Optional[float] = None
    # Scan review only, never stored on the line: the owner re-read this
    # line as k pieces per invoice unit (learned for the supplier + item),
    # or undid such a correction the app applied (forgotten).
    pack_multiple_applied: Optional[int] = Field(default=None, ge=2, le=100)
    pack_rule_rejected: Optional[bool] = None

class InvoiceItemUpdate(BaseModel):
    """Corrects one already-saved line item (e.g. OCR read "1 бр." for what
    was actually a 6-pack, so the real per-unit price looked 6x higher than
    it is) - id identifies which of the invoice's existing items this
    applies to; every other field is optional, only sent when it actually
    changed."""
    id: str
    name: Optional[str] = None
    quantity: Optional[float] = Field(default=None, gt=0)
    unit: Optional[str] = None
    unit_price: Optional[float] = None

# Item Price History - за проследяване на цените
class ItemPriceHistory(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    supplier: str  # Доставчик
    item_name: str  # Нормализирано име на артикул
    # The line's name as printed/typed, before normalization merged it -
    # kept so a later, better grouping can be recomputed from the original.
    raw_name: Optional[str] = None
    unit_price: float  # Единична цена
    quantity: float  # Количество
    unit: str  # Мерна единица
    invoice_id: str  # Връзка към фактурата
    # The invoice line this row came from, so editing or deleting that one
    # line updates exactly this row (older rows have none).
    line_item_id: Optional[str] = None
    invoice_number: str
    invoice_date: datetime
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Price Alert settings
class PriceAlertSettings(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    threshold_percent: float = 10.0  # Праг за аларма в %
    # The change's cost per month at this company's own usual quantity
    # (price change x typical monthly quantity), not per unit - +0.07 EUR on
    # 4000 pitas a month is 280 EUR and must alert, +2.10 EUR on one bottle
    # of cleaner a month must not.
    min_monthly_impact: float = 10.0
    # Price *drops* are also useful (renegotiate elsewhere, switch item) -
    # off by default so existing companies' alert volume doesn't change
    # until they opt in.
    alert_on_decrease: bool = False
    enabled: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class PriceAlert(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    item_name: str
    supplier: str
    # "price_change" - a real price move; "pack_suspect" - the new unit
    # price is (almost exactly) a pack multiple of the usual one, so the
    # line was most likely a pack read as one unit and the alert asks
    # instead of claiming a +500% increase.
    kind: str = "price_change"
    old_price: float  # Базова цена (медиана/средно от последните покупки) - виж baseline_purchase_count
    new_price: float
    change_percent: float
    direction: str = "increase"  # increase | decrease
    # (new - old) x this item's typical monthly quantity, in EUR per month.
    monthly_impact: Optional[float] = None
    pack_multiple: Optional[int] = None
    unit: Optional[str] = None
    # How many prior purchases the baseline (old_price) was computed from -
    # shown to the user so a one-off anomaly isn't silently treated as "the
    # real price" without any indication of where the number came from.
    baseline_purchase_count: int = 1
    invoice_id: str
    line_item_id: Optional[str] = None
    invoice_number: str
    status: str = "unread"  # unread, read, dismissed
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Lets a company say "stop alerting me about this item from this supplier"
# permanently, for items whose price is known to fluctuate normally (fuel,
# produce) instead of being forced to re-dismiss the same noisy alert
# forever.
class PriceAlertMute(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    item_name: str  # Нормализирано име (както се пази в item_price_history)
    supplier: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class InvoiceCreate(BaseModel):
    supplier: str
    supplier_eik: Optional[str] = None
    invoice_number: str
    location_id: Optional[str] = Field(default=None, max_length=64)
    document_type: InvoiceDocumentType = "invoice"
    # As printed: a credit note may be typed with or without a minus, it
    # is stored below zero either way (sign_invoice_amounts).
    amount_without_vat: float
    vat_amount: float
    total_amount: float
    vat_treatment: Optional[VatTreatment] = None
    date: str
    image_base64: Optional[str] = None  # Legacy - едностранично сканиране
    image_base64s: Optional[List[str]] = None  # Всички страници на сканираната фактура, по ред
    notes: Optional[str] = None
    items: Optional[List[InvoiceItemCreate]] = None  # Артикули
    payment_method: Optional[Literal["cash", "bank_transfer", "card"]] = None  # paid on the spot: cash, card
    payment_due_date: Optional[str] = None  # само при bank_transfer; ако липсва се изчислява
    # Credit note only: the number of the invoice it corrects.
    credited_invoice_number: Optional[str] = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def _signed_amounts(self) -> "InvoiceCreate":
        signed = sign_invoice_amounts(self.document_type, {f: getattr(self, f) for f in INVOICE_AMOUNT_FIELDS})
        for field, value in signed.items():
            setattr(self, field, value)
        return self

class InvoiceUpdate(BaseModel):
    supplier: Optional[str] = None
    supplier_eik: Optional[str] = None
    invoice_number: Optional[str] = None
    # "" takes it off any location.
    location_id: Optional[str] = Field(default=None, max_length=64)
    document_type: Optional[InvoiceDocumentType] = None
    # Signed by the route, against the document's type after this edit.
    amount_without_vat: Optional[float] = None
    vat_amount: Optional[float] = None
    total_amount: Optional[float] = None
    vat_treatment: Optional[VatTreatment] = None
    protocol_number: Optional[str] = None
    date: Optional[str] = None
    notes: Optional[str] = None
    payment_method: Optional[Literal["cash", "bank_transfer", "card"]] = None
    payment_due_date: Optional[str] = None
    is_paid: Optional[bool] = None
    paid_amount: Optional[float] = None  # checked by the route (never below 0 on an invoice)
    items: Optional[List[InvoiceItemUpdate]] = None
    # Credit note only: the number of the invoice it corrects ("" clears it).
    credited_invoice_number: Optional[str] = Field(default=None, max_length=50)

class VatGroupAmount(BaseModel):
    """One VAT group of the till's daily report: its rate and its sales
    (with VAT)."""
    rate_percent: float = Field(ge=0, le=100)
    amount: float = Field(ge=0)


class DailyRevenue(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    company_id: Optional[str] = None
    date: str
    fiscal_revenue: float = 0
    pocket_money: float = 0  # "бакшиш" (бивше "джобче") - оборот извън касовия апарат, не влиза в ДДС
    card_revenue: float = 0  # Частта от fiscal_revenue, платена с карта (остатъкът се приема за в брой)
    vat_rate_percent: float = 20.0  # Ставката на фискализирания оборот (20% стандартна, 9% намалена, 0%)
    # The day's till revenue by VAT rate, as the fiscal device's daily
    # report gives it (they add up to fiscal_revenue); empty when the whole
    # day is at vat_rate_percent (services/revenue_vat).
    vat_groups: List[VatGroupAmount] = Field(default_factory=list)
    # Stored beside these, never in a reply: "by_location" - each location's
    # part of the day (routers/revenue_expenses._save_revenue_part); the
    # day's own fields stay its total.
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ZReportSnapshot(BaseModel):
    """The till's daily report as it was scanned for the day: kept beside
    the day (z_reports, by location; "_" for none) so that what is entered
    can be compared with what the till reported (routers/financial_health)."""
    number: Optional[str] = Field(default=None, max_length=40)
    total: float = Field(ge=0, le=100_000_000)
    card: Optional[float] = Field(default=None, ge=0, le=100_000_000)
    cash: Optional[float] = Field(default=None, ge=0, le=100_000_000)


class DailyRevenueCreate(BaseModel):
    """A day's revenue as entered. A field left out (None) keeps what the
    day already holds - an Excel row with an empty "Бакшиш" cell, or a
    teammate who may not see the tips, never wipes it out. A new day
    starts from 0 (20% VAT)."""
    date: str
    fiscal_revenue: Optional[float] = Field(default=None, ge=0)
    pocket_money: Optional[float] = Field(default=None, ge=0)
    card_revenue: Optional[float] = Field(default=None, ge=0)
    vat_rate_percent: Optional[float] = Field(default=None, ge=0, le=100)
    # The day by VAT rate, as the till's daily report gives it: the till
    # total is then their sum. An empty list: the whole day at one rate.
    vat_groups: Optional[List[VatGroupAmount]] = None
    # The figures are this location's for the day (routers/locations).
    location_id: Optional[str] = Field(default=None, max_length=64)
    # The daily report the figures were read from, when they were scanned.
    z_report: Optional[ZReportSnapshot] = None


class PocketMoneyAdd(BaseModel):
    """Money added to a day's pocket money - added to what is there,
    never replacing it (a paid bill logged as revenue)."""
    date: str
    amount: float = Field(gt=0)
    # Added to this location's part of the day (routers/locations).
    location_id: Optional[str] = Field(default=None, max_length=64)

# An expense record that is wages paid by Work Schedule (one per day
# worked): counted with payroll, never as an off-book expense, and managed
# only through its schedule payment.
SCHEDULE_WAGES = "schedule_wages"
NOT_WAGES: Dict[str, Any] = {"kind": {"$ne": SCHEDULE_WAGES}}

class NonInvoiceExpense(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    company_id: Optional[str] = None
    description: str
    amount: float
    date: str
    kind: Optional[str] = None  # SCHEDULE_WAGES, or None for an ordinary off-book expense
    location_id: Optional[str] = None  # the location it was for; None: the whole business
    schedule_payment_id: Optional[str] = None
    # A recurring expense's payment for a month ("YYYY-MM") - see
    # routers/recurring.py; one per recurring expense and month.
    recurring_id: Optional[str] = None
    recurring_month: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class NonInvoiceExpenseCreate(BaseModel):
    description: str
    amount: float = Field(gt=0)
    date: str
    location_id: Optional[str] = Field(default=None, max_length=64)

class NonInvoiceExpenseUpdate(BaseModel):
    description: Optional[str] = None
    amount: Optional[float] = Field(default=None, gt=0)
    date: Optional[str] = None
    location_id: Optional[str] = Field(default=None, max_length=64)

# ===================== PERSONAL EXPENSES & ROI MODELS =====================

class PersonalExpenseType(str, Enum):
    INVESTMENT = "investment"  # Инвестиция
    RECURRING = "recurring"    # Текущ разход
    ONE_TIME = "one_time"      # Еднократен

class PersonalExpenseCategory(str, Enum):
    GOODS = "goods"            # Стока
    SERVICE = "service"        # Услуга
    PERSONNEL = "personnel"    # Персонал
    RENT = "rent"              # Наем
    EXTRAORDINARY = "extraordinary"  # Извънреден
    OTHER = "other"            # Друго

class PersonalExpense(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    company_id: str
    amount: float
    description: str
    expense_type: PersonalExpenseType = PersonalExpenseType.RECURRING
    category: PersonalExpenseCategory = PersonalExpenseCategory.OTHER
    period_month: int  # 1-12
    period_year: int
    supplier_id: Optional[str] = None  # Връзка с доставчик (ако има)
    project_name: Optional[str] = None  # Връзка с проект (ако има)
    notes: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class PersonalExpenseCreate(BaseModel):
    amount: float = Field(gt=0)
    description: str
    expense_type: str = "recurring"
    category: str = "other"
    period_month: int = Field(ge=1, le=12)
    period_year: int
    supplier_id: Optional[str] = None
    project_name: Optional[str] = None
    notes: Optional[str] = None

class PersonalWalletCategory(str, Enum):
    LOAN = "loan"                  # Кредит
    LEASE = "lease"                # Лизинг
    UTILITY = "utility"            # Комунални
    INSURANCE = "insurance"        # Застраховка
    SUBSCRIPTION = "subscription"  # Абонамент
    DAILY = "daily"                # Ежедневни
    ONE_OFF = "one_off"            # Еднократно

class PersonalWalletEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    company_id: str
    category: PersonalWalletCategory
    description: str
    amount: float
    date: str
    is_recurring: bool = False
    next_due_date: Optional[str] = None
    # Term end for a recurring obligation (lease/contract/subscription expiry) -
    # once past, the entry stops being surfaced as an upcoming due payment
    # (see /personal-wallet/summary) instead of nagging forever after the
    # underlying contract has actually ended.
    recurring_until: Optional[str] = None
    notes: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: Optional[datetime] = None

class PersonalWalletEntryCreate(BaseModel):
    category: PersonalWalletCategory
    description: str
    amount: float = Field(gt=0)
    date: str
    is_recurring: bool = False
    next_due_date: Optional[str] = None
    recurring_until: Optional[str] = None
    notes: Optional[str] = None

class PersonalWalletEntryUpdate(BaseModel):
    category: Optional[PersonalWalletCategory] = None
    description: Optional[str] = None
    amount: Optional[float] = Field(default=None, gt=0)
    date: Optional[str] = None
    is_recurring: Optional[bool] = None
    next_due_date: Optional[str] = None
    recurring_until: Optional[str] = None
    notes: Optional[str] = None

class PersonalWalletSettingsUpdate(BaseModel):
    alert_threshold_percent: float = Field(gt=0, le=200)

class ROIAnalysis(BaseModel):
    period_start: str
    period_end: str
    total_personal_investment: float
    total_revenue: float
    total_profit: float
    roi_percent: float
    is_profitable: bool
    investment_covered: bool
    ai_insights: List[str]

# The morning push - the top of the daily review - goes out once a day
# per person, at the hour they choose on the business's own calendar.
# Never at night: from DAILY_PUSH_QUIET_FROM the day is skipped, so a
# morning the server slept through is not delivered at midnight.
DAILY_PUSH_DEFAULT_HOUR = 8
DAILY_PUSH_EARLIEST_HOUR = 5
DAILY_PUSH_LATEST_HOUR = 20
DAILY_PUSH_QUIET_FROM = 21

class NotificationSettings(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    # The daily review as a push: only when something in it is worth an
    # interruption (PROACTIVE_PUSH_WORTHY_PRIORITY), at daily_push_hour.
    daily_push_enabled: bool = True
    daily_push_hour: int = DAILY_PUSH_DEFAULT_HOUR
    # A reminder on chosen days of the month, sent at the same morning
    # hour, always (it says what waits, or that nothing does). A day past
    # a short month's end (31 in April, 30 in February) falls on its last day.
    periodic_enabled: bool = False
    periodic_dates: List[int] = []  # Days of month (1-31)
    # Dedup state - never set by the client, only by _morning_push_tick.
    periodic_last_sent_date: Optional[str] = None  # "YYYY-MM-DD"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class NotificationSettingsUpdate(BaseModel):
    daily_push_enabled: Optional[bool] = None
    daily_push_hour: Optional[int] = Field(default=None, ge=DAILY_PUSH_EARLIEST_HOUR, le=DAILY_PUSH_LATEST_HOUR)
    periodic_enabled: Optional[bool] = None
    periodic_dates: Optional[List[Annotated[int, Field(ge=1, le=31)]]] = Field(default=None, max_length=31)

class OCRItemResult(BaseModel):
    name: str
    quantity: float = 1
    unit: str = "бр."
    unit_price: float
    total_price: float

class OCRResult(BaseModel):
    supplier: str
    supplier_eik: Optional[str] = None  # ЕИК на доставчика, ако е видим на фактурата
    invoice_number: str
    document_type: Optional[str] = None  # invoice | credit_note (озаглавен "КРЕДИТНО ИЗВЕСТИЕ")
    credited_invoice_number: Optional[str] = None  # credit note: "към фактура №"
    buyer: Optional[str] = None  # получателят - за фактура, издадена от самата фирма
    buyer_eik: Optional[str] = None
    amount_without_vat: float
    vat_amount: float
    total_amount: float
    invoice_date: Optional[str] = None  # Дата на издаване от фактурата
    payment_due_date: Optional[str] = None  # Срок за плащане, ако е отпечатан на фактурата
    payment_method: Optional[str] = None  # cash | bank_transfer | card - ако е отпечатан
    items: List[OCRItemResult] = []  # Разпознати продукти от таблицата с артикули
    corrections: Optional[List[str]] = None  # Списък с направени корекции
    confidence: Optional[float] = None  # Увереност в резултата (0-1)
    # The photos as read: each page straightened and cut out of its
    # background (data URI), None where a photo was read as it came - the
    # app shows and keeps these instead (services/document_scan).
    pages: Optional[List[Optional[str]]] = None

# ===================== AUTH HELPERS =====================

VALID_ROLES = {"owner", "manager", "staff", "accountant"}

CSRF_COOKIE_NAME = "csrf_token"
CSRF_HEADER_NAME = "x-csrf-token"
SESSION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60

def set_session_cookies(response: Response, session_token: str) -> str:
    """Sets both halves of the session: the httponly session_token cookie
    (as before) plus a second, JS-readable csrf_token cookie the web
    frontend echoes back as a header on state-changing requests - a
    double-submit CSRF defense, needed specifically because samesite="none"
    (required for the cross-origin frontend/backend split) gives up the
    browser's own default CSRF protection. Returns the csrf token so a
    caller that also needs it (none today) can reuse it without re-reading
    the cookie."""
    response.set_cookie(
        key="session_token",
        value=session_token,
        httponly=True,
        secure=True,
        samesite="none",
        max_age=SESSION_MAX_AGE_SECONDS,
        path="/"
    )
    csrf_token = uuid.uuid4().hex
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,  # the frontend must be able to read this one
        secure=True,
        samesite="none",
        max_age=SESSION_MAX_AGE_SECONDS,
        path="/"
    )
    return csrf_token

def clear_session_cookies(response: Response) -> None:
    # With the attributes they were set with: a browser keeps a
    # SameSite=None; Secure cookie otherwise.
    response.delete_cookie(key="session_token", path="/", secure=True, httponly=True, samesite="none")
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/", secure=True, samesite="none")

async def repair_invalid_role(user_doc: dict) -> dict:
    """Поправя легаси/невалидни стойности на role (напр. от стари версии на схемата).

    Ако фирмата на потребителя няма нито един owner, той/тя става owner
    (най-вероятно е основателят на фирмата и просто данните му са останали
    с остаряла стойност). В противен случай, за да не ескалираме права без
    основание, се връща към най-ниската роля - staff.
    """
    company_id = user_doc.get("company_id")
    fixed_role = "staff"
    if company_id:
        has_owner = await db.users.count_documents({"company_id": company_id, "role": "owner"})
        if not has_owner:
            fixed_role = "owner"
    await db.users.update_one({"user_id": user_doc["user_id"]}, {"$set": {"role": fixed_role}})
    user_doc["role"] = fixed_role
    return user_doc

def sanitize_user(user_doc: dict) -> dict:
    """Премахва password_hash от документа на потребителя и добавя has_password флаг.

    Also backfills permissions for any account from before per-user
    permissions existed, so every response that returns a user (login,
    register, /auth/me, company switch...) always carries a real list -
    never an empty one that would silently strip a legacy owner's access.

    Two backfill rules on top of the "empty -> role default" one above:
    - The owner's permission set is never partially configurable (see
      ROLE_PERMISSIONS/ROLE_CONFIGURABLE_PERMISSIONS above), so an owner
      document always gets the FULL current owner set force-unioned in -
      this is what makes newly added permission strings (like the four
      view_* sensitive-data ones) reach every owner account automatically,
      including ones created long before those strings existed.
    - A non-owner's stored permissions are trusted completely once their
      permissions_schema_version reaches PERMISSIONS_SCHEMA_VERSION - which
      update_user_role stamps on every explicit checklist save. Below that
      version, this account's permissions predate whatever was added at a
      later version (see _PERMISSIONS_ADDED_AT_VERSION), so this role's
      default set for each version this account hasn't reached yet is
      unioned in (read-time only, never persisted) until the owner's next
      real edit stamps the current version. This can't be told apart from
      "an explicit save that deliberately unticked those permissions" by
      inspecting the stored list alone - so the version stamp, not the
      list's content, is what carries that distinction."""
    user_doc = dict(user_doc)
    user_doc["has_password"] = bool(user_doc.get("password_hash"))
    user_doc.pop("password_hash", None)
    # The second step's secret and codes stay on the server; only whether it
    # is on, and how, goes out.
    due = two_factor_due(user_doc)
    two_factor = user_doc.pop("two_factor", None) or {}
    user_doc.pop("two_factor_pending", None)
    user_doc["two_factor_enabled"] = bool(two_factor.get("method"))
    user_doc["two_factor_method"] = two_factor.get("method")
    user_doc["two_factor_due_at"] = due
    user_doc["two_factor_overdue"] = bool(due and datetime.now(timezone.utc) >= due)
    user_doc["email_verified"] = email_is_verified(user_doc)
    # An invitation waits only for an email still to be confirmed.
    user_doc["invite_pending"] = bool(user_doc.pop("pending_invitation_code", None)) and not user_doc["email_verified"]
    # The person's colour style, chosen or not: the app on a device they
    # sign in on follows it.
    user_doc.setdefault("theme", None)
    user_doc.setdefault("time_format", None)
    user_doc["permissions"] = effective_permissions(user_doc)
    return user_doc


def effective_permissions(doc: dict) -> List[str]:
    """What a member may do, from a stored role, list and version - a user
    document or a membership (see sanitize_user's docstring). An empty list
    with no version is from before lists were kept: the role's own. With a
    version it was chosen, nothing ticked included."""
    role = doc.get("role") or "staff"
    stored = doc.get("permissions") or []
    if role == "owner":
        return sorted(set(stored) | ROLE_PERMISSIONS.get("owner", set()))
    stamped = doc.get("permissions_schema_version")
    if not stored and not stamped:
        return resolve_permissions(role, None)
    stamped_version = stamped or 1
    if stamped_version >= PERMISSIONS_SCHEMA_VERSION:
        return sorted(stored)
    defaults = set()
    for version, added in _PERMISSIONS_ADDED_AT_VERSION.items():
        if stamped_version < version:
            defaults |= ROLE_PERMISSIONS.get(role, set()) & added
    # Payroll used to come with "Бюджет": whoever had it keeps
    # payroll rather than losing a screen they used.
    if stamped_version < 6 and "manage_budget" in stored:
        defaults.add("manage_payroll")
    # Invoices used to come with entering revenue: kept likewise.
    if stamped_version < 7 and "add_revenue" in stored:
        defaults.add("issue_invoices")
    return sorted(set(stored) | defaults)

def simple_scope_query(company_id: Optional[str], user_id: str, **extra) -> dict:
    """Shared shape for the budget/employees/assets/items endpoints: scope
    to the whole company when there is one, else fall back to just this
    user's own records. Unlike get_company_scope(), this doesn't also
    pull in legacy null-company_id records from other teammates - these
    collections were all added after company_id scoping already existed,
    so there's no such legacy data for them to miss."""
    query = {"company_id": company_id} if company_id else {"user_id": user_id}
    query.update(extra)
    return query

async def get_company_scope(current_user: User) -> tuple:
    """Resolves the current user's company_id and a MongoDB query filter
    that scopes a read to the WHOLE company's records (every teammate),
    not just the ones the current user personally entered.

    Also matches records that predate a collection's company_id field (or
    were created by a solo user before they had a company) - identified by
    company_id being null/missing - as long as they belong to a CURRENT
    member of this company, so this fix doesn't hide pre-existing history.
    Returns (company_id, query_filter_dict).
    """
    user_doc = await db.users.find_one({"user_id": current_user.user_id}, {"_id": 0, "company_id": 1})
    company_id = user_doc.get("company_id") if user_doc else None
    if not company_id:
        return None, {"user_id": current_user.user_id}

    return company_id, await company_data_scope(company_id)

async def company_data_scope(company_id: str) -> dict:
    """The company-wide half of get_company_scope's filter, usable from
    background tasks that only have a company_id (no logged-in User) - the
    budget-alert tick below is the first such caller."""
    member_docs = await db.users.find({"company_id": company_id}, {"_id": 0, "user_id": 1}).to_list(1000)
    member_ids = [m["user_id"] for m in member_docs]
    return {
        "$or": [
            {"company_id": company_id},
            {"user_id": {"$in": member_ids}, "company_id": None},
        ]
    }

# Mirrors the role-permission matrix in frontend/src/utils/permissions.ts.
# That copy decides what a role can SEE (which menu links/screens render);
# this one is what actually protects the data - keep both in sync whenever
# a role or a gated feature changes here.
#
# ROLE_PERMISSIONS is the DEFAULT set a role starts with (used the moment
# someone is invited or switched to that role, before any fine-tuning).
# ROLE_CONFIGURABLE_PERMISSIONS is the ceiling of what the owner may tick
# on or off for that role via the permissions checklist - manage_users and
# manage_company never appear there for anyone but the owner, since those
# concern the company's legal data and who else gets access to it, not a
# day-to-day work permission.
# The four view_* entries below are a second, orthogonal layer: they don't
# gate a feature/screen, they gate individual SENSITIVE DATA FIELDS inside
# the statistics a role already has view_statistics for (pocket money,
# no-invoice/off-book expenses, profit, personal investments/ROI). Hiding
# one of these from a member doesn't just blank a line in the UI - every
# aggregate that would otherwise include it (total income, total expense,
# profit, the daily charts...) is recomputed server-side as if that field
# were zero, so the member sees a fully coherent analytical picture that
# matches exactly what they're allowed to see. See get_financial_visibility.
ROLE_PERMISSIONS = {
    "owner": {
        "manage_users", "manage_company", "view_audit_log", "manage_budget",
        "export_data", "view_statistics", "manage_invoices", "add_revenue", "add_expenses",
        "view_pocket_money", "view_off_book_expenses", "view_profit", "view_personal_investments",
        "team_collaboration", "manage_billing", "restore_deleted_data",
        "view_personal_wallet", "add_personal_wallet_entries", "manage_personal_wallet",
        "manage_payroll", "issue_invoices",
    },
    "manager": {
        "manage_budget", "export_data", "view_statistics", "manage_invoices",
        "add_revenue", "add_expenses", "issue_invoices",
        # Not view_personal_investments - a manager enters revenue/expenses
        # themselves but has no stake in the owner's personal investments.
        "view_pocket_money", "view_off_book_expenses", "view_profit",
        "team_collaboration",
    },
    # Empty by design: a newly invited staff member starts with no
    # permission at all - every screen/tab this gates (invoices/scan,
    # statistics, pocket money, off-book expenses, ...) is opt-in, ticked
    # explicitly per person via the permissions checklist. What's NOT
    # gated by any of these - their own Work Schedule shifts and their own
    # Account/profile settings - is what they can always reach regardless.
    # This was a real incident, not a hypothetical: a newly invited staff
    # member had full invoice/statistics/financial-field access before any
    # permission was ever explicitly granted, simply by being "staff".
    "staff": set(),
    "accountant": {
        "view_audit_log", "manage_budget", "export_data", "view_statistics", "manage_invoices",
        # Profit only: an accountant's typical job is exactly this figure,
        # computed correctly, without needing the pocket-money/off-book
        # line items themselves or the owner's personal investments.
        "view_profit",
        "team_collaboration",
        # Payroll is the accountant's work; a manager gets it only if ticked.
        "manage_payroll",
    },
}

_STAFF_LIKE_CONFIGURABLE = {
    "view_audit_log", "manage_budget", "manage_payroll", "export_data", "view_statistics",
    "manage_invoices", "add_revenue", "add_expenses", "issue_invoices",
    "view_pocket_money", "view_off_book_expenses", "view_profit", "view_personal_investments",
    "team_collaboration", "restore_deleted_data",
    "view_personal_wallet", "add_personal_wallet_entries", "manage_personal_wallet",
}

# The four sensitive-data-field permissions, used by sanitize_user's
# migration heuristic (see its docstring) to compute a legacy account's
# read-time backfill defaults.
_SENSITIVE_FIELD_PERMISSIONS = {
    "view_pocket_money", "view_off_book_expenses", "view_profit", "view_personal_investments",
}

# Bumped whenever ROLE_PERMISSIONS gains a new configurable entry that needs
# a read-time migration for pre-existing accounts. A user doc's own
# permissions_schema_version (stamped by update_user_role on every explicit
# checklist save, see sanitize_user's docstring for why a stamp - not just
# inspecting the stored list - is the only way to tell "never touched since
# this version" apart from "deliberately configured to have none of the new
# permissions").
PERMISSIONS_SCHEMA_VERSION = 7

# Permissions introduced after PERMISSIONS_SCHEMA_VERSION 1, keyed by the
# version that added them - see sanitize_user's migration branch below,
# which unions in every entry whose key exceeds a legacy account's stamped
# version. Kept separate from _SENSITIVE_FIELD_PERMISSIONS since that set
# has its own, unrelated (field-visibility) meaning.
_PERMISSIONS_ADDED_AT_VERSION = {
    2: _SENSITIVE_FIELD_PERMISSIONS,
    3: {"team_collaboration"},
    4: {"restore_deleted_data"},
    5: {"view_personal_wallet", "add_personal_wallet_entries", "manage_personal_wallet"},
    # Payroll split off "Бюджет" (manage_budget): salaries, payroll, Pay-run
    # and schedule payments. See sanitize_user: an account from before that
    # holds manage_budget keeps payroll too until its next real edit.
    6: {"manage_payroll"},
    # Issuing invoices to customers split off "Въвеждане на оборот"
    # (add_revenue): an invoice is a tax document, not a till entry. See
    # sanitize_user: whoever could issue them before keeps it.
    7: {"issue_invoices"},
}

# When each version went live (UTC). Stamped on everything that sets rights
# now; for what was written before - an invitation, the account that took
# it up - the day says which list its rights were chosen from.
PERMISSIONS_VERSION_STARTED = {
    2: datetime(2026, 9, 26, 1, 48, tzinfo=timezone.utc),
    3: datetime(2026, 9, 26, 10, 48, tzinfo=timezone.utc),
    4: datetime(2026, 10, 4, 12, 2, tzinfo=timezone.utc),
    5: datetime(2026, 10, 4, 14, 18, tzinfo=timezone.utc),
    6: datetime(2026, 11, 16, 0, 21, tzinfo=timezone.utc),
    7: datetime(2026, 11, 16, 17, 58, tzinfo=timezone.utc),
}


def permissions_version_at(when: Optional[datetime]) -> int:
    """The rights version in force at this moment; 1 when it is not known."""
    if not isinstance(when, datetime):
        return 1
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    version = 1
    for number, started in sorted(PERMISSIONS_VERSION_STARTED.items()):
        if when >= started:
            version = number
    return version


def invitation_rights(invitation: dict) -> Tuple[List[str], int]:
    """The rights an invitation gives and the version of the list they were
    ticked from. The owner's choice is kept as made - nothing ticked
    included; only an invitation from before invitations carried rights
    gives the role's own."""
    chosen = invitation.get("permissions")
    if chosen is None:
        return resolve_permissions(invitation.get("role") or "staff", None), PERMISSIONS_SCHEMA_VERSION
    version = invitation.get("permissions_schema_version") or permissions_version_at(invitation.get("created_at"))
    return list(chosen), version


def membership_rights(membership: dict) -> Dict[str, Any]:
    """The account's role, rights and their version for working in the
    company of this membership. One from before versions were kept leaves
    the account's own version as it is."""
    stored = membership.get("permissions")
    version = membership.get("permissions_schema_version")
    if stored or (stored is not None and version):
        fields: Dict[str, Any] = {"role": membership["role"], "permissions": stored}
        if version:
            fields["permissions_schema_version"] = version
        return fields
    return {
        "role": membership["role"],
        "permissions": resolve_permissions(membership["role"], None),
        "permissions_schema_version": PERMISSIONS_SCHEMA_VERSION,
    }

ROLE_CONFIGURABLE_PERMISSIONS = {
    "manager": _STAFF_LIKE_CONFIGURABLE,
    "staff": _STAFF_LIKE_CONFIGURABLE,
    # Deliberately narrow - see the accountant note in ROLE_PERMISSIONS above.
    "accountant": {
        "view_audit_log", "manage_budget", "manage_payroll", "export_data", "view_statistics", "manage_invoices",
        "view_pocket_money", "view_off_book_expenses", "view_profit", "view_personal_investments",
        "team_collaboration", "restore_deleted_data", "issue_invoices",
        "view_personal_wallet", "add_personal_wallet_entries", "manage_personal_wallet",
    },
}

def resolve_permissions(role: str, requested: Optional[List[str]]) -> List[str]:
    """Turns whatever permission list a client sent (possibly None, possibly
    tampered with) into the actual list to store for a member with this role.

    None (no explicit choice made) -> the role's default set. Otherwise,
    filtered down to that role's configurable ceiling, so a request can
    never grant a permission the role isn't allowed to hold - owner's set
    is fixed and never came from a request in the first place."""
    if requested is None:
        return sorted(ROLE_PERMISSIONS.get(role, set()))
    ceiling = ROLE_CONFIGURABLE_PERMISSIONS.get(role, set())
    return sorted(set(requested) & ceiling)

async def company_members_with(company_id: str, permission: str, fields: Optional[Dict[str, int]] = None) -> List[dict]:
    """A company's people who hold `permission` as the app works it out
    (sanitize_user: an owner always, the role's own when the list was never
    edited) - not only those whose stored list names it, which an older
    account may keep empty. The notifications go by this."""
    projection = fields or {"_id": 0, "password_hash": 0}
    users = await db.users.find({"company_id": company_id}, projection).to_list(500)
    return [u for u in users if permission in (sanitize_user(u).get("permissions") or [])]


def require_permission(current_user: User, permission: str):
    if permission not in set(current_user.permissions or []):
        raise HTTPException(status_code=403, detail="Нямате права за тази операция")


def require_sales_access(current_user: User) -> None:
    """Customers and the documents to them: for whoever enters revenue or
    issues invoices."""
    if not {"add_revenue", "issue_invoices"} & set(current_user.permissions or []):
        raise HTTPException(status_code=403, detail="Нямате права за тази операция")


# Only these roles cancel an issued invoice: a tax document, its number kept.
INVOICE_CANCEL_ROLES = {"owner", "manager"}

def get_financial_visibility(current_user: User) -> dict:
    """Which of the four sensitive financial data fields this viewer may
    see, plus "statistics" - the overarching gate on seeing any company-wide
    financial aggregate at all (Home's income/expense/VAT/unpaid-invoices
    cards, Stats). A newly invited staff member has none of these by
    default (see ROLE_PERMISSIONS["staff"]), so without "statistics" every
    aggregate get_summary/get_chart_data compute is withheld, not just the
    four sensitive sub-fields - seeing the real company totals is itself a
    grant, same as seeing pocket money or profit is.

    Used both to decide what get_summary/get_chart_data return raw AND to
    decide what to fold into their derived totals (income, expense, profit,
    the daily charts) - a hidden field is zeroed out of every aggregate
    that would otherwise include it, not just blanked in the UI, so the
    viewer gets a fully coherent analytical picture for the data they're
    actually allowed to see."""
    return visibility_from_permissions(current_user.permissions)


def visibility_from_permissions(permissions: Optional[List[str]]) -> dict:
    """get_financial_visibility for a permission list - for a background
    task writing to a member it has no request of (the budget alert)."""
    granted = set(permissions or [])
    return {
        "statistics": "view_statistics" in granted,
        "pocket_money": "view_pocket_money" in granted,
        "off_book_expenses": "view_off_book_expenses" in granted,
        "profit": "view_profit" in granted,
        "personal_investments": "view_personal_investments" in granted,
        # Salaries are seen by whoever keeps the payroll: for anyone else
        # the payroll is out of every total (expenses, profit, the charts,
        # the forecast...) as if it were zero - like pocket money and the
        # expenses without invoice.
        "payroll": "manage_payroll" in granted,
        # The personal notebook (company money spent personally): only its
        # viewers see it, as a line of its own under the profit - "personal
        # use" and what is left in the business. It is never a business
        # expense: everyone else's totals are the business's own.
        "personal_wallet": "view_personal_wallet" in granted,
    }

def restricted_data_note(visibility: dict) -> Optional[str]:
    """What a viewer with partial access is looking at, in one sentence -
    the same words as the screens' note (frontend utils/visibilityNote):
    which parts the totals leave out, and so which profit is shown."""
    if not visibility.get("statistics", True):
        return "Общите суми на фирмата са скрити за вашия достъп."
    left_out = [name for key, name in (
        ("pocket_money", "бакшиша"), ("off_book_expenses", "разходите без фактура"), ("payroll", "заплатите"),
    ) if not visibility.get(key, True)]
    items = ", ".join(left_out[:-1]) + " и " + left_out[-1] if len(left_out) > 1 else "".join(left_out)
    if not visibility.get("profit", True):
        return (f"Сумите са без {items} - скрити са за вашия достъп. " if left_out else "") + "Печалбата е скрита за вашия достъп."
    if not left_out:
        return None
    return f"Сумите и печалбата са без {items} (скрити за вашия достъп) - това не е действителната печалба на фирмата."

async def ensure_membership(
    user_id: str, company_id: str, role: str, permissions: Optional[List[str]] = None,
    permissions_version: Optional[int] = None,
):
    """Записва (или обновява) връзката потребител-фирма в company_memberships.

    users.company_id/role показват само коя фирма е АКТИВНА в момента за
    потребителя - именно затова всеки съществуващ endpoint в приложението
    automatически "проглежда" правилната фирма веднага щом /companies/switch
    ги смени. company_memberships пази пълния списък, от който се превключва."""
    resolved_permissions = permissions if permissions is not None else resolve_permissions(role, None)
    # The version of the list these rights come from: the current one for a
    # list worked out now (an account's own rights are always whole for
    # it), an invitation's own for the rights it was made with.
    version = permissions_version or PERMISSIONS_SCHEMA_VERSION
    await db.company_memberships.update_one(
        {"user_id": user_id, "company_id": company_id},
        {
            "$set": {"role": role, "permissions": resolved_permissions, "permissions_schema_version": version},
            "$setOnInsert": {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "company_id": company_id,
                "created_at": datetime.now(timezone.utc),
            },
        },
        upsert=True
    )

async def end_membership(user_id: str, company_id: str) -> None:
    """The account is out of this company for good - removed, or it left.
    Its membership goes too: left behind, the company switcher would let
    it straight back in, with the role and rights it had, and the team
    would still count it as signing in. When this was its active company
    it moves to another of its own, or to none."""
    await db.company_memberships.delete_many({"user_id": user_id, "company_id": company_id})
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "company_id": 1})
    if not user or user.get("company_id") != company_id:
        return
    fallback = await db.company_memberships.find_one({"user_id": user_id}, {"_id": 0})
    if fallback:
        await db.users.update_one({"user_id": user_id}, {"$set": {
            "company_id": fallback["company_id"], **membership_rights(fallback),
        }})
    else:
        await db.users.update_one(
            {"user_id": user_id},
            {"$unset": {"company_id": ""}, "$set": {
                "role": "staff", "permissions": resolve_permissions("staff", None),
                "permissions_schema_version": PERMISSIONS_SCHEMA_VERSION,
            }},
        )


async def company_has_other_members(company_id: str, excluding_user_id: str) -> bool:
    """Whether anyone besides excluding_user_id currently has this company
    as their active one. Used to let a solo owner (e.g. of the throwaway
    company auto-created on registration, before they ever invited or were
    invited by anyone) leave it or switch away freely - the "transfer
    ownership first" rule only matters when leaving would actually strand
    someone else in a company with no owner."""
    other = await db.users.find_one(
        {"company_id": company_id, "user_id": {"$ne": excluding_user_id}}, {"_id": 0, "user_id": 1}
    )
    return other is not None

# A ООД (multi-owner company) support: stripping someone's owner status -
# whether by removing them outright or demoting their role - is never a
# single owner's unilateral call. It always goes through owner_actions
# below, which requires every OTHER current owner (never the target, never
# just the requester alone) to approve before it takes effect. This is the
# most protective rule that still lets a company actually function: with 3+
# owners, a bad-faith owner can't be outvoted by just one accomplice, but
# can't block their own removal either since they're excluded from the
# approver set; with exactly 2 owners there IS no independent third
# approver, so the request is refused outright rather than silently
# auto-approving on the requester's own say-so - a two-partner disagreement
# has to be resolved between the two of them (one leaving voluntarily, or
# bringing in a third owner first), not settled by whoever clicks first.
async def get_company_owners(company_id: str) -> List[dict]:
    return await db.users.find(
        {"company_id": company_id, "role": "owner"}, {"_id": 0, "user_id": 1, "name": 1}
    ).to_list(100)

async def request_owner_status_change(company_id: str, target_user: dict, requested_by: User, action: str) -> dict:
    """Queues removing/demoting an owner for the other owners' approval.
    `action` is "remove" or the role string being demoted to. Only call
    this when target_user's role is currently "owner". Raises HTTPException
    if there aren't enough independent owners to authorize it at all."""
    owners = await get_company_owners(company_id)
    target_id = target_user["user_id"]

    if len(owners) <= 1:
        raise HTTPException(status_code=400, detail="Не можете да премахнете единствения собственик на фирмата.")

    required_approver_ids = [o["user_id"] for o in owners if o["user_id"] not in (target_id, requested_by.user_id)]
    if not required_approver_ids:
        raise HTTPException(
            status_code=400,
            detail=(
                f"При двама собственици премахването на съдружник изисква взаимно съгласие - "
                f"{target_user.get('name', 'другият собственик')} трябва сам да напусне доброволно, "
                f"или добавете трети собственик, чието независимо одобрение да разреши въпроса."
            ),
        )

    action_doc = {
        "id": str(uuid.uuid4()),
        "company_id": company_id,
        "target_user_id": target_id,
        "target_name": target_user.get("name", ""),
        "action": action,
        "requested_by": requested_by.user_id,
        "requested_by_name": requested_by.name,
        "required_approver_ids": required_approver_ids,
        "approved_by": [requested_by.user_id],
        "status": "pending",
        "created_at": datetime.now(timezone.utc),
        "resolved_at": None,
    }
    await db.owner_actions.insert_one(dict(action_doc))
    action_doc.pop("_id", None)
    return action_doc

async def execute_owner_action(action: dict, executed_by: Optional[User] = None):
    target_before: Optional[Dict[str, Any]] = await db.users.find_one({"user_id": action["target_user_id"]}, {"_id": 0})

    if action["action"] == "remove":
        new_role = "staff"
        await end_membership(action["target_user_id"], action["company_id"])
    else:
        new_role = action["action"]
        permissions = resolve_permissions(new_role, None)
        await db.users.update_one(
            {"user_id": action["target_user_id"]},
            {"$set": {"role": new_role, "permissions": permissions, "permissions_schema_version": PERMISSIONS_SCHEMA_VERSION}}
        )
        await ensure_membership(action["target_user_id"], action["company_id"], new_role, permissions)

    # This is a multi-owner-approved change to another owner's role/access -
    # exactly the kind of action the audit log must never be silent about.
    # The acting identity is whichever owner's approval completed the
    # required sign-off; the full approval chain goes in details.
    await audit_service.log_action(
        user_id=executed_by.user_id if executed_by else action["requested_by"],
        user_name=executed_by.name if executed_by else action.get("requested_by_name", ""),
        action="update_role",
        entity_type="user",
        entity_id=action["target_user_id"],
        company_id=action["company_id"],
        details={
            "target_name": action.get("target_name") or (target_before or {}).get("name"),
            "old_role": (target_before or {}).get("role"),
            "new_role": new_role,
            "via": "owner_action_approval",
            "requested_by_name": action.get("requested_by_name"),
            "approved_by": action.get("approved_by", []),
        },
    )

async def get_session_token(request: Request) -> Optional[str]:
    # Check cookie first
    session_token = request.cookies.get("session_token")
    if session_token:
        return session_token
    # Check Authorization header
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.split(" ")[1]
    return None

async def get_current_user(request: Request) -> User:
    session_token = await get_session_token(request)
    if not session_token:
        raise HTTPException(status_code=401, detail="Не сте влезли в системата")
    
    session = await db.user_sessions.find_one({"session_token": session_token}, {"_id": 0})
    if not session:
        raise HTTPException(status_code=401, detail="Невалидна сесия")
    
    expires_at = session["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Сесията е изтекла")
    
    user_doc = await db.users.find_one({"user_id": session["user_id"]}, {"_id": 0})
    if not user_doc:
        raise HTTPException(status_code=401, detail="Потребителят не е намерен")
    if user_doc.get("role") not in VALID_ROLES:
        user_doc = await repair_invalid_role(user_doc)
    user_doc = sanitize_user(user_doc)
    # Past the day for the second step: only turning it on is open.
    if user_doc.get("two_factor_overdue") and request.url.path not in TWO_FACTOR_SETUP_PATHS:
        raise HTTPException(status_code=403, detail={
            "code": "two_factor_setup_required",
            "message": "Включете втора стъпка при вход (Профил → Сигурност), за да продължите.",
        })
    # A pilot company past its pilot with no plan, once the owner of the
    # program turned read-only on: it sees and downloads everything, and
    # puts in nothing new (services/plans).
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and user_doc.get("company_id")
        and not plans_service.open_in_read_only(request.url.path)
        and await plans_service.read_only_for(db, user_doc["company_id"])
    ):
        raise HTTPException(status_code=423, detail={"code": "read_only", "message": plans_service.READ_ONLY})

    return User(**user_doc)

async def get_current_user_optional(request: Request) -> Optional[User]:
    try:
        return await get_current_user(request)
    except Exception:
        return None

# ===================== AUTH ENDPOINTS =====================



# ===================== BULGARIAN TAX ID (EIK/BULSTAT) VALIDATION =====================

def _eik_check_digit(digits: List[int], weights1: List[int], weights2: List[int]) -> int:
    """Shared mod-11 check-digit step used by both the 9-digit and the
    branch (13-digit) EIK/Bulstat algorithms: try the primary weights,
    fall back to the secondary weights on a remainder of 10, and use 0
    if even that comes out to 10."""
    total = sum(d * w for d, w in zip(digits, weights1))
    remainder = total % 11
    if remainder < 10:
        return remainder
    total = sum(d * w for d, w in zip(digits, weights2))
    remainder = total % 11
    return 0 if remainder == 10 else remainder

def validate_eik(raw: str) -> dict:
    """Validate a Bulgarian unified identification code (ЕИК/Булстат).

    Accepts the plain 9-digit form, the 13-digit branch/VAT-registration
    form, and a "BG" VAT-number prefix. Returns whether the format and
    checksum are correct, since a wrong digit is the most common way an
    OCR read or a manual entry ends up with an unusable tax ID.
    """
    if not raw:
        return {"valid": False, "normalized": "", "reason": "empty"}

    normalized = raw.strip().upper()
    if normalized.startswith("BG"):
        normalized = normalized[2:]

    if not normalized.isdigit() or len(normalized) not in (9, 13):
        return {"valid": False, "normalized": normalized, "reason": "format"}

    digits = [int(c) for c in normalized]

    check9 = _eik_check_digit(digits[:8], [1, 2, 3, 4, 5, 6, 7, 8], [3, 4, 5, 6, 7, 8, 9, 10])
    if check9 != digits[8]:
        return {"valid": False, "normalized": normalized, "reason": "checksum"}

    if len(normalized) == 9:
        return {"valid": True, "normalized": normalized, "reason": None}

    check13 = _eik_check_digit(digits[8:12], [2, 7, 3, 5], [4, 9, 5, 7])
    if check13 != digits[12]:
        return {"valid": False, "normalized": normalized, "reason": "checksum"}

    return {"valid": True, "normalized": normalized, "reason": None}



def is_placeholder_eik(eik: Any) -> bool:
    """A business made at sign-up holds an "AUTO…" stand-in until the owner
    gives the real ЕИК (routers/auth.py) - never one to print."""
    text = str(eik or "").strip().upper()
    return not text or text.startswith("AUTO")


COMPANY_DOCUMENT_FIELDS = {"eik": "ЕИК", "address": "адрес"}


def company_document_gaps(company: Optional[dict]) -> List[str]:
    """What an invoice needs of the business that issues it and is not there
    yet: "eik" - a real one, not the sign-up stand-in - and "address". An
    invoice without them is not a valid document."""
    company = company or {}
    gaps = []
    if is_placeholder_eik(company.get("eik")):
        gaps.append("eik")
    if not str(company.get("address") or "").strip():
        gaps.append("address")
    return gaps


def require_company_for_invoices(company: Optional[dict]) -> None:
    """No invoice or credit note goes out before the business has said who
    it is: a 409 the app answers by opening the company's details."""
    gaps = company_document_gaps(company)
    if gaps:
        raise HTTPException(status_code=409, detail={
            "code": "company_details_missing",
            "missing": gaps,
            "message": f"Попълнете {' и '.join(COMPANY_DOCUMENT_FIELDS[g] for g in gaps)} на фирмата, преди да издадете фактура",
        })


# ===================== EMAIL/PASSWORD AUTH =====================

def validate_email(email: str) -> bool:
    """Validate email format"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

def validate_password(password: str) -> tuple[bool, str]:
    """Validate password strength"""
    if len(password) < 8:
        return False, "Паролата трябва да е поне 8 символа"
    if not re.search(r'[A-Za-z]', password):
        return False, "Паролата трябва да съдържа поне една буква"
    if not re.search(r'\d', password):
        return False, "Паролата трябва да съдържа поне една цифра"
    return True, ""









# ===================== OWNER ACTIONS (multi-owner removal safeguard) =====================




# ===================== INVITATION ENDPOINTS =====================





# ===================== MULTI-COMPANY ACCESS (ACCOUNTANT SWITCHER) =====================




# ===================== NOTIFICATION SETTINGS ENDPOINTS =====================



# ===================== COMPANY ENDPOINTS =====================





# (/company/users used to duplicate /auth/users here - removed; /auth/users
# is the one the frontend actually calls, and it also merges in accountant
# memberships, which this one never did.)

# ===================== CLOSED DAYS (weekly pattern + one-off exceptions) =====================
# Company.closed_weekdays above holds the RECURRING pattern (e.g. "always
# closed on Sunday"). This section adds per-date OVERRIDES on top of it: an
# extra one-off closure (a holiday, an unplanned closure) with closed=True,
# or a reopening of an otherwise-closed weekday (e.g. open this one Sunday
# before a holiday rush) with closed=False. An exception always wins over
# the weekly pattern for its own date.

class ClosedDateException(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    date: str  # YYYY-MM-DD
    closed: bool
    label: Optional[str] = None  # напр. "Великден", "Ремонт"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ClosedDateExceptionUpsert(BaseModel):
    date: str
    closed: bool
    label: Optional[str] = None

def is_date_closed(date_str: str, closed_weekdays: set, exceptions_map: dict) -> bool:
    """date_str is YYYY-MM-DD. An exception for this exact date always wins;
    otherwise falls back to the recurring weekly pattern."""
    if date_str in exceptions_map:
        return exceptions_map[date_str]
    weekday = datetime.strptime(date_str, "%Y-%m-%d").weekday()
    return weekday in closed_weekdays

async def get_closed_days_lookup(company_id: Optional[str]) -> tuple:
    """Returns (closed_weekdays set, {date_str: closed bool} exceptions map)
    for a company, ready to pass into is_date_closed for every date in a
    range without re-querying per date."""
    if not company_id:
        return set(), {}
    company = await db.companies.find_one({"id": company_id}, {"_id": 0, "closed_weekdays": 1})
    closed_weekdays: set[int] = set(company.get("closed_weekdays") or []) if company else set()
    exceptions = await db.closed_date_exceptions.find(
        {"company_id": company_id}, {"_id": 0, "date": 1, "closed": 1}
    ).to_list(2000)
    exceptions_map = {e["date"]: e["closed"] for e in exceptions}
    return closed_weekdays, exceptions_map





# ===================== AI DATA CORRECTION MODULE =====================

class DataCorrectionResult(BaseModel):
    original: dict
    corrected: dict
    corrections_made: List[str] = []
    confidence: float = 1.0

def _compare_key(value: str) -> str:
    """Uppercases and strips everything but letters/digits, so two names
    that only differ by punctuation, spacing or letter case compare equal
    (e.g. 'Иванов О.О.Д.', 'ИВАНОВ-ООД' and 'иванов оод' all normalize to
    the same key)."""
    return re.sub(r'[^\w]', '', value.upper())

def _similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()

# ===================== ITEM MODEL: SIZE, CONTENT, BASE UNIT =====================
from services.item_units import (  # noqa: E402 - moved out of this file, still reachable as server.<name>
    item_content,
    base_unit_price,
    base_quantity,
    UNIT_LABELS,
    unit_label,
    item_size_signature,
    normalize_unit,
    build_variant_to_canonical,
    eik_key,
    invoice_number_key,
)


async def _supplier_names(company_id: str) -> Dict[str, Dict[str, Any]]:
    """Every supplier name the company's invoices use, with the EIKs seen
    under it and how many invoices carry it."""
    rows = await db.invoices.aggregate([
        {"$match": {"company_id": company_id}},
        {"$group": {"_id": {"s": "$supplier", "e": "$supplier_eik"}, "n": {"$sum": 1}}},
    ]).to_list(ALL_ROWS)
    names: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        name = (row.get("_id") or {}).get("s")
        if not name:
            continue
        entry = names.setdefault(name, {"eiks": set(), "count": 0})
        eik = eik_key((row.get("_id") or {}).get("e"))
        if eik:
            entry["eiks"].add(eik)
        entry["count"] += row.get("n", 0)
    return names


async def find_duplicate_invoice(
    scope: dict, supplier: str, supplier_eik: Optional[str], invoice_number: str,
    document_type: Optional[str] = None, exclude_id: Optional[str] = None,
) -> Optional[dict]:
    """The company's own invoice this one would duplicate: the same
    document number from the same supplier - the same EIK when both have
    one (a different EIK is a different business, whatever the name), else
    the same name. Judged over everything the company holds, not only what
    its current members entered."""
    number = invoice_number_key(invoice_number)
    if not number:
        return None
    eik = eik_key(supplier_eik)
    name_key = _compare_key(supplier or "")
    who = [{"supplier": {"$regex": f"^{re.escape((supplier or '').strip())}$", "$options": "i"}}]
    if eik:
        who.append({"supplier_eik": {"$regex": re.escape(eik)}})
    candidates = await db.invoices.find(
        {"$and": [scope, {"$or": who}]},
        {"_id": 0, "id": 1, "supplier": 1, "supplier_eik": 1, "invoice_number": 1, "user_id": 1, "date": 1, "document_type": 1},
    ).to_list(ALL_ROWS)
    kind = document_type or "invoice"
    for inv in candidates:
        if inv.get("id") == exclude_id or (inv.get("document_type") or "invoice") != kind:
            continue
        if invoice_number_key(inv.get("invoice_number")) != number:
            continue
        other_eik = eik_key(inv.get("supplier_eik"))
        if eik and other_eik:
            if eik == other_eik:
                return inv
            continue
        if _compare_key(inv.get("supplier") or "") == name_key:
            return inv
    return None


class InvoicePaymentCreate(BaseModel):
    """A payment to a supplier on an invoice by bank."""
    amount: float = Field(gt=0)
    date: Optional[str] = None  # "YYYY-MM-DD", today if left out
    method: Literal["cash", "bank_transfer", "card"] = "bank_transfer"
    # Recorded from a bank statement: that movement's id, so reading the
    # same statement again never pays the invoice twice.
    bank_transaction: Optional[str] = Field(default=None, max_length=64)


def invoice_payments_for(existing: dict, paid: float, day: date) -> List[Dict[str, Any]]:
    """The payment history for a paid amount set at once (the "paid in
    full" tick, an amount typed in, a corrected total): what was paid
    before stays and a rise is one payment of the difference on this day;
    nothing paid clears it, and a cut starts it over as one payment."""
    history = list(existing.get("payments") or [])
    before = float(existing.get("paid_amount") or 0)
    if paid <= 0.005:
        return []
    entry = {"id": str(uuid.uuid4()), "date": day.isoformat(), "method": "bank_transfer"}
    if paid < before - 0.005:
        return [{**entry, "amount": round(paid, 2)}]
    if paid > before + 0.005:
        history.append({**entry, "amount": round(paid - before, 2)})
    return history


def invoice_left(invoice: dict) -> float:
    """What is still owed on a purchase invoice: its total, less what was
    paid and what credit notes to it took off."""
    return max(
        float(invoice.get("total_amount") or 0) - float(invoice.get("paid_amount") or 0)
        - float(invoice.get("credited_amount") or 0),
        0.0,
    )


def invoice_refund_due(invoice: dict) -> float:
    """A credit note to an invoice already paid: what the supplier owes
    back (refund or offset against the next invoice)."""
    return max(
        float(invoice.get("paid_amount") or 0) + float(invoice.get("credited_amount") or 0)
        - float(invoice.get("total_amount") or 0),
        0.0,
    )


def same_supplier(a: dict, b: dict) -> bool:
    """Two documents from the same supplier: the same EIK when both have
    one, else the same name (case, spacing and punctuation aside)."""
    eik_a, eik_b = eik_key(a.get("supplier_eik")), eik_key(b.get("supplier_eik"))
    if eik_a and eik_b:
        return eik_a == eik_b
    return bool(_compare_key(a.get("supplier") or "")) and _compare_key(a.get("supplier") or "") == _compare_key(b.get("supplier") or "")


async def find_credited_invoice(scope: dict, credit_note: dict) -> Optional[dict]:
    """The invoice a credit note names ("към фактура №"), from its supplier."""
    if not (credit_note.get("credited_invoice_number") or "").strip():
        return None
    return await find_duplicate_invoice(
        scope, credit_note.get("supplier") or "", credit_note.get("supplier_eik"),
        credit_note["credited_invoice_number"], "invoice",
    )


async def settle_credited_invoice(invoice_id: Optional[str], scope: dict) -> None:
    """Recounts what credit notes took off an invoice - and, for one paid by
    bank, whether anything is still owed on it."""
    if not invoice_id:
        return
    invoice = await db.invoices.find_one({**scope, "id": invoice_id}, {"_id": 0})
    if not invoice or invoice.get("document_type") == CREDIT_NOTE:
        return
    notes = await db.invoices.find(
        {**scope, "document_type": CREDIT_NOTE, "credited_invoice_id": invoice_id}, {"_id": 0, "total_amount": 1},
    ).to_list(ALL_ROWS)
    credited = round(sum(abs(float(note.get("total_amount") or 0)) for note in notes), 2)
    update: Dict[str, Any] = {"credited_amount": credited}
    if invoice.get("payment_method") == "bank_transfer":
        settled = float(invoice.get("paid_amount") or 0) + credited >= float(invoice.get("total_amount") or 0) - 0.01
        update["is_paid"] = settled
        if settled and not invoice.get("paid_at"):
            update["paid_at"] = datetime.now(timezone.utc)
        elif not settled:
            update["paid_at"] = None
    await db.invoices.update_one({**scope, "id": invoice_id}, {"$set": update})


async def link_waiting_credit_notes(scope: dict, invoice: dict) -> None:
    """An invoice entered after credit notes that name it: they are tied to
    it now, and what they took off counts."""
    if invoice.get("document_type") == CREDIT_NOTE:
        return
    number = invoice_number_key(invoice.get("invoice_number"))
    if not number:
        return
    waiting = await db.invoices.find(
        {**scope, "document_type": CREDIT_NOTE, "credited_invoice_id": None, "credited_invoice_number": {"$nin": [None, ""]}},
        {"_id": 0, "id": 1, "supplier": 1, "supplier_eik": 1, "credited_invoice_number": 1},
    ).to_list(ALL_ROWS)
    linked = False
    for note in waiting:
        if invoice_number_key(note.get("credited_invoice_number")) == number and same_supplier(note, invoice):
            await db.invoices.update_one({**scope, "id": note["id"]}, {"$set": {"credited_invoice_id": invoice["id"]}})
            linked = True
    if linked:
        await settle_credited_invoice(invoice["id"], scope)


async def normalize_supplier_name(
    supplier: str, company_id: Optional[str] = None, supplier_eik: Optional[str] = None,
) -> tuple[str, bool]:
    """Нормализира име на доставчик/контрагент и го съпоставя с вече познати
    доставчици на фирмата, независимо от препинателни знаци, интервали и
    регистър на буквите (главни/малки)."""
    if not supplier:
        return supplier, False

    supplier = supplier.strip()

    # Нормализиране на правните форми
    legal_forms = [
        (r'\bЕООД\b', 'ЕООД'),
        (r'\bООД\b', 'ООД'),
        (r'\bАД\b', 'АД'),
        (r'\bЕАД\b', 'ЕАД'),
        (r'\bЕТ\b', 'ЕТ'),
        (r'\bСД\b', 'СД'),
        (r'\bКД\b', 'КД'),
        (r'\bКДА\b', 'КДА'),
    ]

    normalized = supplier.upper()
    for pattern, replacement in legal_forms:
        normalized = re.sub(pattern, replacement, normalized, flags=re.IGNORECASE)

    supplier_key = _compare_key(normalized)

    # Форматиране - първа буква главна
    formatted_words = []
    for word in normalized.split():
        if word in ['ЕООД', 'ООД', 'АД', 'ЕАД', 'ЕТ', 'СД', 'КД', 'КДА', 'LIDL', 'BILLA', 'KAUFLAND']:
            formatted_words.append(word)
        else:
            formatted_words.append(word.capitalize())
    formatted = ' '.join(formatted_words)

    eik = eik_key(supplier_eik)
    # Ако има company_id, търсим съществуващ подобен доставчик
    if company_id and supplier_key:
        known = await _supplier_names(company_id)

        # The same EIK is the same supplier, whatever it was called.
        if eik:
            same_eik = [name for name, info in known.items() if eik in info["eiks"]]
            if same_eik:
                return max(same_eik, key=lambda name: known[name]["count"]), True

        best_match = None
        best_score = 0.0

        for existing, info in known.items():
            existing_key = _compare_key(existing)
            if not existing_key:
                continue
            # A name only ever seen with OTHER EIKs is another business -
            # never merged into it (before, two companies with similar
            # names became one supplier in every statistic).
            other_business = bool(eik and info["eiks"] and eik not in info["eiks"])

            # Точно съвпадение с игнориране на пунктуация/регистър
            if existing_key == supplier_key:
                if other_business:
                    return f"{formatted} (ЕИК {eik})", False
                return existing, True
            if other_business:
                continue

            # По-кратко име, съдържащо се изцяло в по-дългото (напр. "ИВАНОВ"
            # в "ИВАНОВ ЕООД"), почти винаги е същият контрагент, изписан
            # с/без правната форма.
            if existing_key in supplier_key or supplier_key in existing_key:
                containment = len(min(existing_key, supplier_key, key=len)) / len(max(existing_key, supplier_key, key=len))
            else:
                containment = 0.0

            score = max(containment, _similarity(existing_key, supplier_key))
            if score > best_score:
                best_score = score
                best_match = existing

        if best_match and best_score >= 0.82:
            return best_match, True

    return formatted, False

async def normalize_item_name(item_name: str, company_id: Optional[str] = None) -> tuple[str, bool]:
    """Нормализира име на продукт/артикул и го обединява с вече записан
    артикул на фирмата (като суровина), независимо от препинателни знаци,
    интервали и регистър на буквите - автоматичният, безплатен вариант на
    /items/ai-merge, приложен веднага при запис, вместо да се чака
    периодичното AI сравнение."""
    if not item_name:
        return item_name, False

    cleaned = re.sub(r'\s+', ' ', item_name.strip().lower())
    if not company_id or not cleaned:
        return cleaned, False

    compare_key = _compare_key(cleaned)
    if not compare_key:
        return cleaned, False
    signature = item_size_signature(cleaned)
    # Имената, за които собственикът е казал "различно", не се сливат никога.
    distinct_from = await item_distinct_names(company_id, cleaned)

    # 1. Прилагаме вече запазено AI групиране (/items/ai-merge), ако има -
    # освен ако групата слепва различни размери (виж item_size_signature).
    mapping = await db.item_merge_mappings.find_one(
        {"company_id": company_id, "variants": cleaned},
        {"_id": 0, "canonical_name": 1}
    )
    if (
        mapping and item_size_signature(mapping["canonical_name"]) == signature
        and mapping["canonical_name"] not in distinct_from
    ):
        return mapping["canonical_name"], True

    # 2. Иначе - fuzzy съпоставяне с вече записани артикули на фирмата, за
    # да се слеят очевидни варианти (правопис, регистър, пунктуация) веднага,
    # без да се чака периодичния AI анализ. Само между имена с еднакви
    # числа: "Доматен сос 1кг" и "Доматен сос 5кг" са 92% сходни, но са
    # различни артикули с различни цени.
    existing_names = await db.item_price_history.distinct("item_name", {"company_id": company_id})

    best_match = None
    best_score = 0.0
    for existing in existing_names:
        existing_key = _compare_key(existing)
        if not existing_key or item_size_signature(existing) != signature or existing in distinct_from:
            continue
        if existing_key == compare_key:
            return existing, existing != cleaned

        score = _similarity(existing_key, compare_key)
        if score > best_score:
            best_score = score
            best_match = existing

    if best_match and best_score >= 0.88:
        return best_match, True

    return cleaned, False

async def item_distinct_names(company_id: str, name: str) -> set:
    """Item names the owner said are a different product from `name` -
    never joined with it by any matching (see /items/catalog/different)."""
    docs = await db.item_distinctions.find(
        {"company_id": company_id, "$or": [{"a": name}, {"b": name}]}, {"_id": 0, "a": 1, "b": 1}
    ).to_list(500)
    return {d["b"] if d["a"] == name else d["a"] for d in docs}

from services.ocr_text import (  # noqa: E402 - moved out of this file, still reachable as server.<name>
    fix_ocr_letter_errors,
    fix_ocr_number_errors,
    parse_amount,
    normalize_invoice_number,
    normalize_date,
)


async def correct_ocr_data(
    data: dict,
    company_id: Optional[str] = None
) -> DataCorrectionResult:
    """
    AI-powered корекция на OCR данни
    """
    original = data.copy()
    corrected = data.copy()
    corrections = []
    
    # 1. Корекция на доставчик
    if data.get("supplier"):
        normalized_supplier, was_matched = await normalize_supplier_name(
            data["supplier"],
            company_id,
            data.get("supplier_eik"),
        )
        if normalized_supplier != data["supplier"]:
            corrected["supplier"] = normalized_supplier
            if was_matched:
                corrections.append(f"Доставчик съпоставен: '{data['supplier']}' → '{normalized_supplier}'")
            else:
                corrections.append(f"Доставчик нормализиран: '{data['supplier']}' → '{normalized_supplier}'")
    
    # 2. Корекция на номер на фактура
    if data.get("invoice_number"):
        normalized_number = normalize_invoice_number(data["invoice_number"])
        if normalized_number != data["invoice_number"]:
            corrected["invoice_number"] = normalized_number
            corrections.append(f"Номер на фактура коригиран: '{data['invoice_number']}' → '{normalized_number}'")
    
    # 3. Корекция на дата
    if data.get("invoice_date"):
        normalized_date = normalize_date(str(data["invoice_date"]))
        if normalized_date and normalized_date != data.get("invoice_date"):
            corrected["invoice_date"] = normalized_date
            corrections.append(f"Дата нормализирана: '{data['invoice_date']}' → '{normalized_date}'")

    # 3б. Корекция на срок за плащане (ако е разпознат на фактурата)
    if data.get("payment_due_date"):
        normalized_due_date = normalize_date(str(data["payment_due_date"]))
        if normalized_due_date and normalized_due_date != data.get("payment_due_date"):
            corrected["payment_due_date"] = normalized_due_date
            corrections.append(f"Срок за плащане нормализиран: '{data['payment_due_date']}' → '{normalized_due_date}'")

    # 4. Корекция на суми
    amount_fields = ["amount_without_vat", "vat_amount", "total_amount"]
    for field in amount_fields:
        if field in data:
            parsed = parse_amount(data[field])
            if parsed != data.get(field):
                corrected[field] = parsed
                corrections.append(f"{field} коригирано: '{data[field]}' → {parsed}")
    
    # 5. Валидация на ДДС изчисления
    amount_without_vat = corrected.get("amount_without_vat", 0)
    vat_amount = corrected.get("vat_amount", 0)
    total_amount = corrected.get("total_amount", 0)
    
    # Проверка за консистентност
    if amount_without_vat > 0 and total_amount > 0:
        expected_vat = amount_without_vat * 0.20
        expected_total = amount_without_vat + expected_vat
        
        # Ако ДДС е грешно, коригираме
        if vat_amount == 0 and total_amount > amount_without_vat:
            corrected["vat_amount"] = round(total_amount - amount_without_vat, 2)
            corrections.append(f"ДДС изчислено: {corrected['vat_amount']}")
        
        # Ако общата сума е грешна, коригираме
        elif abs(total_amount - (amount_without_vat + vat_amount)) > 0.02:
            corrected["total_amount"] = round(amount_without_vat + vat_amount, 2)
            corrections.append(f"Обща сума коригирана: {corrected['total_amount']}")

        # НЕ приемаме vat_amount == 0 и total_amount == amount_without_vat за
        # грешка на OCR - това е точно вярното четене за фактура с 0%
        # ставка, освободена доставка или обратно начисляване. Добавянето
        # на фалшиво 20% ДДС тук би подвело потребителя за легитимно
        # освободена покупка.

    # 6. Корекция на редовете с продукти - нормализиране на имена (за да се
    # обединят със същия артикул, записан преди по друг начин) и на числата.
    raw_items = data.get("items")
    if isinstance(raw_items, list) and raw_items:
        corrected_items = []
        item_corrections = 0
        for raw_item in raw_items:
            if not isinstance(raw_item, dict) or not raw_item.get("name"):
                continue
            item = dict(raw_item)
            original_name = str(item["name"]).strip()
            normalized_name, was_matched = await normalize_item_name(original_name, company_id)
            if normalized_name != original_name:
                item_corrections += 1
            item["name"] = normalized_name
            item["quantity"] = parse_amount(item.get("quantity", 1)) or 1
            item["unit_price"] = parse_amount(item.get("unit_price", 0))
            item["total_price"] = parse_amount(item.get("total_price")) or round(item["quantity"] * item["unit_price"], 2)
            if not item.get("unit"):
                item["unit"] = "бр."
            corrected_items.append(item)
        corrected["items"] = corrected_items
        if item_corrections:
            corrections.append(f"Продукти нормализирани/обединени: {item_corrections}")

    # Изчисляване на confidence
    confidence = 1.0 - (len(corrections) * 0.05)  # Намаляме увереността с всяка корекция
    confidence = max(0.5, confidence)  # Минимум 50%
    
    return DataCorrectionResult(
        original=original,
        corrected=corrected,
        corrections_made=corrections,
        confidence=confidence
    )

# ===================== OCR ENDPOINT =====================

class ClaudeInvoiceItem(BaseModel):
    name: str = Field(description="Българското описание на продукта, без водещ числов код и без английския превод след '/' (виж примера в системния промпт)")
    quantity: float = Field(description="Количество")
    unit: str = Field(description="Мерна единица: бр., кг, л, м, опаковка и т.н.")
    unit_price: float = Field(description="Единична цена без ДДС")
    total_price: float = Field(description="Обща цена за реда без ДДС")

class ClaudeInvoiceExtraction(BaseModel):
    supplier: str = Field(description="Пълното име на доставчика (издателя), НЕ на получателя/купувача")
    supplier_eik: Optional[str] = Field(default=None, description="ЕИК/Булстат на доставчика, ако е видим на фактурата")
    invoice_number: str = Field(description="Номер на фактурата")
    document_type: Literal["invoice", "credit_note"] = Field(
        default="invoice",
        description="credit_note, ако документът е озаглавен КРЕДИТНО ИЗВЕСТИЕ (връщане или отстъпка по по-ранна фактура); за всяка друга фактура - invoice",
    )
    credited_invoice_number: Optional[str] = Field(
        default=None,
        description="Само при кредитно известие: номерът на фактурата, към която е издадено (\"към фактура №\"); иначе null",
    )
    buyer: Optional[str] = Field(default=None, description="Името на получателя/купувача, както е на фактурата")
    buyer_eik: Optional[str] = Field(default=None, description="ЕИК/Булстат на получателя/купувача, ако е видим")
    buyer_city: Optional[str] = Field(default=None, description="Само населеното място от адреса на получателя/купувача, напр. \"Пловдив\", ако е видимо")
    invoice_date: Optional[str] = Field(default=None, description="Дата на издаване, формат YYYY-MM-DD")
    payment_due_date: Optional[str] = Field(default=None, description="Срок/падеж за плащане, формат YYYY-MM-DD, само ако е изрично отпечатан на фактурата")
    amount_without_vat: float = Field(description="Данъчна основа / обща сума без ДДС")
    vat_amount: float = Field(description="ДДС (обикновено 20%)")
    total_amount: float = Field(description="Обща сума за плащане с ДДС")
    payment_method: Optional[Literal["cash", "bank_transfer", "card"]] = Field(
        default=None,
        description="Начин на плащане, само ако е отпечатан: в брой → cash, по банков път/по сметка → bank_transfer, с карта/ПОС → card",
    )
    items: List[ClaudeInvoiceItem] = Field(default_factory=list, description="Всички редове от таблицата с артикули/продукти/услуги на фактурата")

OCR_SYSTEM_PROMPT = """Ти си експертен AI асистент за автоматично разпознаване на данни от български фактури.

ЗАДАЧА: Прегледай ЦЯЛОТО изображение внимателно - всеки сегмент от снимката: заглавна част, таблицата с продукти/услуги, обобщението със сумите, бележки, печати и подписи. Не пропускай части от фактурата само защото не са в центъра на кадъра.

РАЗГРАНИЧАВАНЕ НА ДОСТАВЧИК ОТ ПОЛУЧАТЕЛ (изключително важно):
Всяка фактура има ДВЕ фирми - ИЗДАТЕЛ (доставчик/продавач) и ПОЛУЧАТЕЛ (купувач). В полето "supplier" трябва да върнеш ИМЕННО ИЗДАТЕЛЯ - фирмата, която ПРОДАВА и ИЗДАВА фактурата. Обикновено тя е:
- показана в горната част/логото/заглавката на документа, или до печат
- до текст като "Доставчик", "Продавач", "Издател", "ИЗПЪЛНИТЕЛ"
НИКОГА не връщай фирмата до "Получател", "Купувач", "ВЪЗЛОЖИТЕЛ" - това е клиентът, комуто е издадена фактурата. Ако разположението е нестандартно, разчитай на контекст и логика (логото/печатът обикновено е на доставчика), а не само на буквално най-близкия текст.

АКО СЕ ВИЖДАТ ДВА РАЗЛИЧНИ ДОКУМЕНТА В ЕДНА СНИМКА:
Понякога в кадъра има едновременно касова бележка (фискален бон от ЕКАФП) И официална фактура ("ФАКТУРА - ОРИГИНАЛ"), защото двете обикновено се печатат заедно. Те съдържат почти същите данни, но ФАКТУРАТА е официалният счетоводен документ. Когато и двата се виждат, извличай данните ОТ ФАКТУРАТА (тя има ясно видимо заглавие "ФАКТУРА", номер на фактура, ЕИК на клиента и таблица "Описание на артикула"), а не от касовата бележка. Ако се вижда само касова бележка, използвай нея.

ЗА ПРОДУКТИТЕ/АРТИКУЛИТЕ:
Извлечи ВСЕКИ ред от таблицата с артикули - име на продукта, количество, мерна единица, единична цена и обща цена на реда. Не пропускай редове, дори ако таблицата е дълга, частично замъглена или пресечена в кадъра - извлечи всичко, което успееш да разчетеш логично, включително чрез съпоставка със съседни редове и типичния формат на таблицата. Не измисляй артикули, които не съществуват на фактурата.

Имената на артикулите в българските фактури често са във формат "КОД БЪЛГАРСКО ИМЕ/ANGLISH NAME" (напр. "258 ЛУКАНКОВ САЛАМ ЧОРИЗ/LUKANKA SALAMI CHORIZO 20"). За полето "name" връщай САМО българското описание, без водещия числов код и без английския превод след "/" (в примера: "Луканков салам чориз"). Ако артикулът има само едно име (без "/"), използвай него директно.

СРОК ЗА ПЛАЩАНЕ (payment_due_date):
Много фактури печатат изрично срока/падежа за плащане - текст като "Срок за плащане", "Падеж", "Платимо до", "Дата на падеж", "Due date". Ако видиш такава изрична дата, върни я в payment_due_date (YYYY-MM-DD). Ако вместо дата е отпечатан само брой дни (напр. "Срок за плащане: 14 дни от датата на издаване"), изчисли конкретната дата спрямо датата на издаване на фактурата. Ако на фактурата изобщо няма отпечатан срок или брой дни за плащане, остави payment_due_date празно (null) - НЕ гадай и НЕ прилагай стандартен срок по подразбиране, това ще бъде направено от приложението само ако полето остане празно.

НАЧИН НА ПЛАЩАНЕ (payment_method):
Повечето фактури печатат "Начин на плащане" / "Плащане". "В брой" → cash; "По банков път", "Банков превод", "По сметка" → bank_transfer; "С карта", "Карта", "ПОС", "Дебитна/кредитна карта" → card. Ако начинът на плащане не е отпечатан, остави payment_method празно (null) - НЕ гадай: приложението ще попита човека.

КРЕДИТНО ИЗВЕСТИЕ (document_type):
Ако документът е озаглавен "КРЕДИТНО ИЗВЕСТИЕ" (връщане на стока или отстъпка по по-ранна фактура), върни document_type = "credit_note"; за всяка друга фактура (включително "ДЕБИТНО ИЗВЕСТИЕ") върни "invoice". При кредитно известие връщай сумите така, както са отпечатани, без знак минус - приложението само ги отчита като намаление на покупките. Номерът е собственият номер на известието, а не номерът на фактурата, към която е издадено - него върни отделно в credited_invoice_number.

ОБЩИ ПРАВИЛА:
- Всички суми в полетата на артикулите и amount_without_vat са БЕЗ ДДС.
- ДДС в България обикновено е 20%.
- Датата винаги във формат YYYY-MM-DD.
- Ако дадена стойност наистина не може да се прочете - остави я празна ("" за текст, 0 за число, null за дата), но НЕ измисляй данни, които не се виждат на изображението.
- Разпознавай възможно най-много от вариациите в изписването (главни/малки букви, съкращения на правни форми, различно разположение на текста).

МНОГОСТРАНИЧНИ ФАКТУРИ:
Понякога ще получиш НЯКОЛКО изображения една след друга (в реда, в който са заснети) - това са СТРАНИЦИ НА ЕДНА И СЪЩА ФАКТУРА, а не отделни документи. Заглавната част (доставчик, ЕИК, номер, дата) обикновено е само на първата страница - вземи я оттам. Таблицата с артикули може да продължава през няколко страници - извлечи РЕДОВЕТЕ ОТ ВСИЧКИ СТРАНИЦИ ПОРЕД, като ги обединиш в един общ списък, без да пропускаш или дублираш редове (внимавай ако последният ред на една страница и първият на следващата съвпадат - това е една и съща позиция, не я брой два пъти). Общите суми (данъчна основа, ДДС, обща сума за плащане) обикновено са отпечатани само на ПОСЛЕДНАТА страница - вземи ги оттам, а не сумирай ръчно от отделните страници."""

async def log_ai_usage(company_id: Optional[str], endpoint: str, response, extra: Optional[dict] = None):
    """Records the real per-call token usage Anthropic's own response
    reports, so "how much is AI actually costing us" can be answered from
    real data instead of estimated from the code and published rates - see
    the cost-optimization pass this was built from (no Admin API key was
    available to pull historical numbers, so this is the measurement
    channel going forward). Never raises - a logging failure must not break
    the AI response it's piggybacking on."""
    try:
        usage = response.usage
        await db.ai_usage_log.insert_one({
            "id": str(uuid.uuid4()),
            "company_id": company_id,
            "endpoint": endpoint,
            "model": response.model,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            **(extra or {}),
            "created_at": datetime.now(timezone.utc),
        })
    except Exception as e:
        logger.warning(f"Failed to log AI usage for {endpoint}: {e}")



def ai_exception_to_http(e: Exception, log_context: str) -> HTTPException:
    """Maps a raised Anthropic SDK exception to the same kind of clear,
    Bulgarian, status-coded error /ocr/scan already returns - for AI
    features where a failure means "the feature didn't work" rather than
    "here's an empty/legitimate result" (see run_ai_item_merge)."""
    if isinstance(e, anthropic_sdk.AuthenticationError):
        logger.error(f"{log_context}: invalid or missing Anthropic API key")
        return HTTPException(status_code=503, detail="AI функцията не е конфигурирана правилно на сървъра.")
    if isinstance(e, (anthropic_sdk.RateLimitError, anthropic_sdk.OverloadedError)):
        return HTTPException(status_code=503, detail="AI услугата е временно претоварена. Моля, опитайте отново след малко.")
    if isinstance(e, anthropic_sdk.PermissionDeniedError):
        # See the matching comment in /ocr/scan - a 403 here almost always
        # means a depleted/too-low credit balance, not a real permission issue.
        logger.error(f"{log_context}: Anthropic API permission denied - likely a depleted/too-low credit balance")
        return HTTPException(status_code=503, detail="AI акаунтът на приложението няма достатъчен баланс в момента. Моля, свържете се със системния администратор.")
    if isinstance(e, anthropic_sdk.RequestTooLargeError):
        return HTTPException(status_code=413, detail="Заявката е твърде голяма за AI услугата.")
    if isinstance(e, anthropic_sdk.APIConnectionError):
        logger.exception(f"{log_context}: could not reach the Anthropic API (network/TLS)")
        return HTTPException(status_code=502, detail="Сървърът не успя да се свърже с AI услугата (мрежов проблем).")
    if isinstance(e, anthropic_sdk.APIStatusError):
        logger.error(f"{log_context} (API status): {e}")
        # See the matching comment in /ocr/scan - a depleted credit balance
        # comes back as a plain 400 invalid_request_error, not a 403.
        if "credit balance" in str(e).lower():
            return HTTPException(status_code=503, detail="AI акаунтът на приложението няма достатъчен баланс в момента. Моля, свържете се със системния администратор.")
        return HTTPException(status_code=502, detail="Грешка при връзка с AI услугата.")
    logger.exception(log_context)
    return HTTPException(status_code=500, detail=f"Грешка: {str(e)}")

# ===================== SCAN CREDITS =====================
# The app's entire monetization surface - see ScanCreditService's module
# docstring for the reasoning. Everything else in Pulse AI stays free;
# only AI invoice scanning (the one feature with a real per-use cost) is
# metered, via a shared per-company credit balance. Purchases never
# directly increment a balance from a client-authenticated request - only
# a verified Stripe webhook event does that (see /webhooks/stripe), so a
# forged or replayed client request can never mint free credits.

FRONTEND_URL = os.environ.get("FRONTEND_URL", "https://fakturaplus-frontend.onrender.com")

class ScanBalanceOut(BaseModel):
    free_remaining: int
    free_quota: int
    free_reset_at: datetime
    purchased_balance: int
    total_remaining: int
    auto_reload_enabled: bool
    auto_reload_package_id: Optional[str] = None
    # Until when the company's credits are the pilot's (services/pilot).
    pilot_until: Optional[datetime] = None

class ScanTransactionOut(BaseModel):
    id: str
    type: str
    delta: int
    description: str
    price_eur: Optional[float] = None
    created_at: datetime

class ScanPackageOut(BaseModel):
    id: str
    name: str
    total_scans: int
    bonus_scans: int
    price_eur: float
    price_per_scan: float

class PurchasePackageRequest(BaseModel):
    package_id: str

class PurchaseCustomRequest(BaseModel):
    quantity: int = Field(ge=scan_credit_service_module.CUSTOM_MIN_SCANS, le=scan_credit_service_module.CUSTOM_MAX_SCANS)

class AutoReloadRequest(BaseModel):
    enabled: bool
    package_id: Optional[str] = None

def _scan_packages_catalogue() -> List[ScanPackageOut]:
    out = []
    for pkg_id in scan_credit_service_module.SCAN_PACKAGE_ORDER:
        pkg = scan_credit_service_module.SCAN_PACKAGES[pkg_id]
        total = pkg["paid_scans"] + pkg["bonus_scans"]
        out.append(ScanPackageOut(
            id=pkg_id, name=pkg["name"], total_scans=total, bonus_scans=pkg["bonus_scans"],
            price_eur=pkg["price_eur"], price_per_scan=round(pkg["price_eur"] / total, 4),
        ))
    return out






def _require_billing_enabled():
    if not BILLING_ENABLED:
        raise HTTPException(
            status_code=503,
            detail="Покупката на AI кредити временно не е налична. Моля, опитайте по-късно.",
        )





# ===================== PROTOCOL BY чл.117 ЗДДС NUMBERING =====================

async def next_protocol_number(company_id: Optional[str], user_id: str, year: int) -> str:
    """Atomically issue the next sequential протокол number for a
    reverse-charge self-billing document (чл.117 ЗДДС), scoped per
    company (or per user without one) and reset each calendar year -
    matches how these protocols are numbered in practice."""
    scope = company_id or f"user:{user_id}"
    counter_id = f"protocol_{scope}_{year}"
    result: Dict[str, Any] = await db.counters.find_one_and_update(
        {"_id": counter_id},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True
    )
    return f"{result['seq']}/{year}"

# ===================== INVOICE ENDPOINTS =====================








# ===================== DAILY REVENUE ENDPOINTS =====================





# ===================== CUSTOMERS & RECEIVABLES (Module 7 Finding #2) =====

class Customer(BaseModel):
    """Deliberately lightweight - a name and a way to reach them, never a
    CRM. Exists only so a receivable can say "this customer" without
    re-typing their contact details every time; see the Module 7 audit
    decision this was built from."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: Optional[str] = None
    user_id: str
    name: str
    phone: Optional[str] = None
    email: Optional[str] = None
    notes: Optional[str] = None
    # What an invoice to them names: EIK/Bulstat, VAT number, address.
    eik: Optional[str] = None
    vat_number: Optional[str] = None
    address: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class CustomerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: Optional[str] = Field(default=None, max_length=50)
    email: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=1000)
    eik: Optional[str] = Field(default=None, max_length=20)
    vat_number: Optional[str] = Field(default=None, max_length=20)
    address: Optional[str] = Field(default=None, max_length=300)

class CustomerUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    phone: Optional[str] = Field(default=None, max_length=50)
    email: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=1000)
    eik: Optional[str] = Field(default=None, max_length=20)
    vat_number: Optional[str] = Field(default=None, max_length=20)
    address: Optional[str] = Field(default=None, max_length=300)


async def remember_customer(
    company_id: Optional[str], scope: dict, user_id: str, name: Optional[str],
    eik: Optional[str] = None, address: Optional[str] = None, vat_number: Optional[str] = None,
) -> Optional[str]:
    """The customer a document is to: found by EIK (else by name, case and
    punctuation aside), its missing EIK or address filled in from the
    document - never overwritten; or saved as a new customer, so the next
    invoice to them is a pick, not typing again."""
    name = (name or "").strip()
    if not company_id or not name:
        return None
    eik = (eik or "").strip() or None
    address = (address or "").strip() or None
    vat_number = (vat_number or "").strip().upper() or None
    customers = await db.customers.find(scope, {"_id": 0, "id": 1, "name": 1, "eik": 1, "address": 1, "vat_number": 1}).to_list(ALL_ROWS)
    found = None
    if eik:
        found = next((c for c in customers if eik_key(c.get("eik")) and eik_key(c.get("eik")) == eik_key(eik)), None)
    if not found:
        key = _compare_key(name)
        found = next(
            (c for c in customers if _compare_key(c.get("name") or "") == key and (not eik or not c.get("eik"))),
            None,
        )
    if found:
        missing = {
            field: value for field, value in (("eik", eik), ("address", address), ("vat_number", vat_number))
            if value and not found.get(field)
        }
        if missing:
            await db.customers.update_one({"id": found["id"]}, {"$set": missing})
        return found["id"]
    customer = Customer(user_id=user_id, company_id=company_id, name=name, eik=eik, address=address, vat_number=vat_number)
    await db.customers.insert_one(customer.model_dump())
    return customer.id

class Receivable(BaseModel):
    """The mirror image of an unpaid bank-transfer invoice (what the
    business owes suppliers) - what a customer owes the business.
    customer_name is always present and denormalized (typed freely or
    copied from a Customer) so recording one never requires creating a
    Customer record first."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: Optional[str] = None
    user_id: str
    customer_id: Optional[str] = None
    customer_name: str
    description: Optional[str] = None
    amount: float
    due_date: Optional[str] = None  # "YYYY-MM-DD"
    is_paid: bool = False
    paid_amount: float = 0
    paid_at: Optional[datetime] = None
    # Each payment received: {id, amount, date "YYYY-MM-DD", method}. A
    # customer can pay in parts, by bank or in cash, on a day of their own.
    payments: List[Dict[str, Any]] = []
    # Owed on an invoice the business issued: that invoice is already
    # revenue (and VAT) on its own date, so a payment on it is money
    # coming in, never new revenue to log.
    billing_document_id: Optional[str] = None
    revenue_counted: bool = False
    # Taken off what is owed by credit notes to its invoice - not money in.
    credited_amount: float = 0
    # Its document was cancelled (or deleted) after money came in: nothing
    # is owed any more, and what was paid is the customer's to get back.
    cancelled: bool = False
    # Owed on a bill of a location (routers/locations): a cash payment logged
    # as revenue goes to that location's day.
    location_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ReceivableView(Receivable):
    """A receivable as shown: what is still owed and what is to give back."""
    left_amount: float = 0
    refund_due: float = 0


def receivable_view(r: dict) -> "ReceivableView":
    return ReceivableView(**{**r, "left_amount": round(receivable_left(r), 2), "refund_due": round(receivable_refund_due(r), 2)})

class ReceivableCreate(BaseModel):
    customer_id: Optional[str] = None
    customer_name: str
    description: Optional[str] = None
    amount: float = Field(gt=0)
    due_date: Optional[str] = None

# A bill is due this many days after it is issued unless given a date.
BILL_TERM_DAYS = 7

class ReceivablePaymentCreate(BaseModel):
    amount: float = Field(gt=0)
    date: Optional[str] = None  # "YYYY-MM-DD", today if left out
    method: Literal["cash", "bank_transfer", "card"] = "cash"
    # Recorded from a bank statement: that movement's id (see InvoicePaymentCreate).
    bank_transaction: Optional[str] = Field(default=None, max_length=64)

class ReceivableUpdate(BaseModel):
    customer_name: Optional[str] = None
    description: Optional[str] = None
    amount: Optional[float] = Field(default=None, gt=0)
    due_date: Optional[str] = None
    is_paid: Optional[bool] = None
    paid_amount: Optional[float] = Field(default=None, ge=0)










# ===================== BILLING DOCUMENTS (non-fiscal bill/quote) =========
# Module 7, Finding #3 (decided: build the non-fiscal version). A simple
# document a craftsman or service business can hand a customer for a job -
# explicitly NOT a sequentially-numbered VAT invoice, no fiscal metadata,
# no NAP-declaration implications. Issuing a "bill" automatically creates
# a Receivable (Module 11's "full non-fiscal loop": quote -> job -> bill
# -> paid), so the owner doesn't have to record the same amount twice.

class BillingDocumentType(str, Enum):
    QUOTE = "quote"
    BILL = "bill"
    # An invoice issued to a customer: numbered in sequence, with VAT,
    # revenue and VAT on its issue date, owed (a receivable) until paid.
    INVOICE = "invoice"
    # A credit note to a customer on one of those invoices: numbered in the
    # same sequence, its amounts below zero - it takes revenue and VAT off on
    # its own date, and what it credits off what is owed on the invoice.
    CREDIT_NOTE = "credit_note"

class BillingDocumentItem(BaseModel):
    name: str
    quantity: float = Field(default=1, gt=0)
    unit: str = "бр."
    unit_price: float = Field(ge=0)  # on an invoice: without VAT
    vat_rate: float = Field(default=20, ge=0, le=100)  # an invoice's line only

# The documents numbered in the invoice sequence: invoices and the credit
# notes to them.
NUMBERED_DOC_TYPES = ["invoice", "credit_note"]
# Issued invoices (and credit notes, below zero) that count: every one not
# cancelled. A cancelled one keeps its number (the numbering stays
# unbroken) and counts for nothing.
ISSUED_INVOICES: Dict[str, Any] = {"doc_type": {"$in": NUMBERED_DOC_TYPES}, "cancelled": {"$ne": True}}
# What issued invoices add to income and VAT: not those rung up at the till,
# whose money the day's till revenue already holds.
ISSUED_INVOICE_REVENUE: Dict[str, Any] = {**ISSUED_INVOICES, "in_till": {"$ne": True}}


async def company_logs_till(scope: dict, company_id: Optional[str] = None) -> bool:
    """Does the business enter its till's daily revenue? Then a sale paid in
    cash or by card went through the till (a fiscal receipt) and is in it.
    A business that left the till out enters none: its sales are their own."""
    if company_id and not (await modules_for_company(company_id))["till"]:
        return False
    since = (today_local() - timedelta(days=90)).isoformat()
    return bool(await db.daily_revenue.find_one({**scope, "date": {"$gte": since}, "fiscal_revenue": {"$gt": 0}}, {"_id": 1}))
INVOICE_TERM_DAYS = 14  # an issued invoice paid by bank is due 14 days on, unless given
INVOICE_NUMBER_DIGITS = 10  # "0000000001" - the usual Bulgarian invoice number


def invoice_vat_breakdown(items: List[Any]) -> Dict[str, Any]:
    """An issued invoice's amounts: the base and the VAT of each rate (VAT
    worked out on the rate's whole base, as an invoice prints it) and the
    totals."""
    bases: Dict[float, float] = {}
    for item in items:
        line = item if isinstance(item, dict) else item.model_dump()
        rate = float(line.get("vat_rate", 20))
        bases[rate] = bases.get(rate, 0.0) + float(line["quantity"]) * float(line["unit_price"])
    by_rate = [
        {"rate": rate, "base": cents(base), "vat": cents(base * rate / 100)}
        for rate, base in sorted(bases.items(), reverse=True)
    ]
    net = round(sum(r["base"] for r in by_rate), 2)
    vat = round(sum(r["vat"] for r in by_rate), 2)
    return {"by_rate": by_rate, "amount_without_vat": net, "vat_amount": vat, "total_amount": round(net + vat, 2)}

class BillingDocument(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: Optional[str] = None
    user_id: str
    doc_type: BillingDocumentType = BillingDocumentType.BILL
    customer_id: Optional[str] = None
    customer_name: str
    items: List[BillingDocumentItem] = []
    notes: Optional[str] = None
    issue_date: str  # "YYYY-MM-DD"
    # When a bill is due (its receivable's due date) - BILL_TERM_DAYS after
    # the issue date unless given; quotes have none.
    due_date: Optional[str] = None
    total_amount: float = 0
    receivable_id: Optional[str] = None  # set when this doc created a receivable (bills, invoices owed)
    # An issued invoice only: its number, the customer as the invoice names
    # them, how it is paid, the base and the VAT (total_amount is with VAT).
    invoice_number: Optional[str] = None
    customer_eik: Optional[str] = None
    # The customer's VAT number (BG + EIK), when they are registered for VAT.
    customer_vat_number: Optional[str] = None
    customer_address: Optional[str] = None
    # card: paid when issued; cash: paid when issued, or owed by due_date;
    # bank_transfer: owed by due_date.
    payment_method: Optional[str] = None
    # The date of the tax event (the supply), printed when it is not the
    # issue date; the invoice counts on its issue date either way.
    tax_event_date: Optional[str] = None
    amount_without_vat: float = 0
    vat_amount: float = 0
    vat_by_rate: List[Dict[str, Any]] = []
    # Set when the business is not registered for VAT: the invoice carries
    # no VAT and says why.
    vat_exempt_basis: Optional[str] = None
    # A business registered for VAT with a line at 0%: the law it applies
    # (e.g. чл. 53 ЗДДС for a supply within the EU), printed on the invoice.
    vat_basis: Optional[str] = None
    cancelled: bool = False
    cancelled_at: Optional[datetime] = None
    # Issued in another program and entered here (scanned or typed): its own
    # number, kept in the numbering, but no PDF of ours.
    external: bool = False
    # Paid in cash or by card through the till: the sale is on that day's
    # fiscal receipts already, so its money is in the day's till revenue -
    # never counted a second time as income or VAT (ISSUED_INVOICE_REVENUE).
    in_till: bool = False
    # A credit note: the invoice it is to (its number and date are printed on it).
    credited_document_id: Optional[str] = None
    credited_invoice_number: Optional[str] = None
    credited_issue_date: Optional[str] = None
    # An invoice: what its credit notes (not cancelled) took off, above zero.
    credited_amount: float = 0
    # A quote: valid until (YYYY-MM-DD), open / accepted / declined (an open
    # one past its date reads as expired), and the bill or invoice made of it.
    valid_until: Optional[str] = None
    quote_status: Optional[str] = None
    converted_document_id: Optional[str] = None
    # A bill or an invoice made of a quote: that quote.
    source_quote_id: Optional[str] = None
    # Issued from an invoice that repeats (routers/recurring_invoices), for
    # its month "YYYY-MM": the month's invoice is this one, never a second.
    recurring_invoice_id: Optional[str] = None
    recurring_month: Optional[str] = None
    # The location it was sold at (routers/locations); None: the whole business.
    location_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BillingDocumentView(BillingDocument):
    """A bill or an invoice as listed, with where its money stands: paid,
    partly_paid, owed, overdue or credited (settled by credit notes) - from
    its receivable, or paid when issued in cash or by card."""
    payment_status: Optional[str] = None
    paid_amount: Optional[float] = None
    amount_left: Optional[float] = None
    refund_due: Optional[float] = None


def billing_payment_of(doc: dict, receivable: Optional[dict], today: str) -> Dict[str, Any]:
    """Where a document's money stands (see BillingDocumentView)."""
    if doc.get("doc_type") not in ("bill", "invoice") or doc.get("cancelled"):
        return {}
    if receivable:
        left = receivable_left(receivable)
        paid = float(receivable.get("paid_amount") or 0)
        if left <= 0.005:
            status = "paid" if paid > 0 else "credited"
        elif receivable.get("due_date") and str(receivable["due_date"]) < today:
            status = "overdue"
        else:
            status = "partly_paid" if paid > 0 else "owed"
        return {"payment_status": status, "paid_amount": round(paid, 2), "amount_left": round(left, 2),
                "refund_due": round(receivable_refund_due(receivable), 2)}
    if doc.get("payment_method") in ("cash", "card"):
        return {"payment_status": "paid", "paid_amount": round(float(doc.get("total_amount") or 0), 2),
                "amount_left": 0.0, "refund_due": 0.0}
    return {}

class BillingDocumentCreate(BaseModel):
    doc_type: BillingDocumentType = BillingDocumentType.BILL
    customer_id: Optional[str] = None
    customer_name: str
    items: List[BillingDocumentItem] = Field(min_length=1)
    notes: Optional[str] = None
    issue_date: Optional[str] = None
    # An invoice: by when it is paid - by bank, or in cash later (cash with
    # no due date is paid when issued; card always is). Left out by bank,
    # INVOICE_TERM_DAYS after the issue date.
    due_date: Optional[str] = None
    customer_eik: Optional[str] = None
    customer_vat_number: Optional[str] = Field(default=None, max_length=20)
    customer_address: Optional[str] = None
    payment_method: Optional[Literal["cash", "bank_transfer", "card"]] = None
    # An invoice: the date of the tax event when it is not the issue date.
    tax_event_date: Optional[str] = None
    # An invoice of a business registered for VAT with a line at 0%: the
    # basis for it, which the invoice must print.
    vat_basis: Optional[str] = Field(default=None, max_length=300)
    # An invoice only: a number of the business's own to continue from (its
    # last one issued elsewhere + 1); left out, the next after the last one here.
    invoice_number: Optional[str] = Field(default=None, pattern=r"^\d{1,10}$")
    # An invoice issued in another program, entered with its own number.
    external: bool = False
    # Paid in cash or by card: was it rung up at the till (a fiscal receipt)?
    # Left out, yes when the business enters its till's daily revenue.
    in_till: Optional[bool] = None
    # A credit note: the invoice it is to (its customer, rates and payment
    # are that invoice's). Its notes are the reason for it.
    credited_document_id: Optional[str] = None
    # A quote: valid until (YYYY-MM-DD); left out, QUOTE_VALID_DAYS on.
    valid_until: Optional[str] = None
    # A bill or an invoice made of a quote: that quote (it is then accepted).
    from_quote_id: Optional[str] = None
    location_id: Optional[str] = Field(default=None, max_length=64)


# A quote is valid this many days after it is issued unless given a date.
QUOTE_VALID_DAYS = 30
QUOTE_STATUSES = ("open", "accepted", "declined")


class QuoteStatusUpdate(BaseModel):
    status: Literal["open", "accepted", "declined"]






# ===================== NON-INVOICE EXPENSE ENDPOINTS =====================





# ===================== PERSONAL EXPENSES & ROI ENDPOINTS =====================





# ===================== PERSONAL WALLET (Лично тефтерче) =====================
# A household-finance ledger for money the owner withdraws FROM the company
# for personal spending (loans, leasing, utilities, subscriptions, daily
# life...) - the mirror image of PersonalExpense above, which tracks money
# the owner puts INTO the company. Company-scoped like every other
# collection here, gated by its own three-tier permission (view/add/manage)
# so the owner can delegate exactly as much trust as they choose - e.g. a
# spouse who may log spending but not edit the history.

WALLET_NEEDS_CATEGORIES = {
    PersonalWalletCategory.LOAN, PersonalWalletCategory.LEASE,
    PersonalWalletCategory.UTILITY, PersonalWalletCategory.INSURANCE,
}
WALLET_WANTS_CATEGORIES = {
    PersonalWalletCategory.SUBSCRIPTION, PersonalWalletCategory.DAILY, PersonalWalletCategory.ONE_OFF,
}

def _month_bounds(dt: datetime) -> tuple:
    """Same inclusive-end-of-month convention as get_summary, reused here
    so 'this month' means the same thing across the whole app."""
    start = dt.replace(day=1).strftime("%Y-%m-%d")
    if dt.month == 12:
        last_day = dt.replace(year=dt.year + 1, month=1, day=1) - timedelta(days=1)
    else:
        last_day = dt.replace(month=dt.month + 1, day=1) - timedelta(days=1)
    return start, last_day.strftime("%Y-%m-%d")

def _profit_formula(
    fiscal_revenue: float, pocket_money: float, invoice_total: float,
    off_book_expenses: float, payroll_cost: float, depreciation_cost: float,
    issued_invoices: float = 0.0,
) -> tuple:
    """The one income/expense formula get_summary (routers/statistics.py)
    and _compute_month_profit below both must stay in sync on: income =
    fiscal revenue + pocket money; expense = supplier invoices + off-book
    expenses + payroll + depreciation. Pulled out as its own function so
    there is exactly one formula to get right, not two hand-maintained
    copies that could silently drift apart - each caller still decides
    separately whether pocket_money/off_book_expenses is the real value
    or zeroed out for a viewer who can't see it (or, for
    _compute_month_profit, always the real value - see its own docstring).
    Returns (total_income, total_expense), not the subtraction, since
    get_summary also reports each side on its own. Invoices the business
    issued to customers are income on their issue date, like the till."""
    total_income = fiscal_revenue + pocket_money + issued_invoices
    total_expense = invoice_total + off_book_expenses + payroll_cost + depreciation_cost
    return total_income, total_expense

# Invoices that are expenses of their day: not the purchase of a fixed
# asset (asset_id set when an asset is linked to its invoice).
NOT_AN_ASSET: Dict[str, Any] = {"asset_id": None}

# An invoice's amount without VAT - an old record without one: its total
# less its VAT. The database's form, and the same for a record in hand.
INVOICE_NET_EXPRESSION: Dict[str, Any] = {"$ifNull": [
    "$amount_without_vat",
    {"$subtract": [{"$ifNull": ["$total_amount", 0]}, {"$ifNull": ["$vat_amount", 0]}]},
]}


def invoice_net(doc: Dict[str, Any]) -> float:
    if doc.get("amount_without_vat") is not None:
        return float(doc["amount_without_vat"])
    return float(doc.get("total_amount") or 0) - float(doc.get("vat_amount") or 0)


def counted_period(period: Period) -> Period:
    """The days of a period that count now: a period still running counts
    through today ("so far" - its revenue and invoices up to today, and the
    share of the month's payroll and depreciation for the days gone by),
    any other period as a whole. The one rule Home's summary, the budget,
    the personal wallet, ROI and the chat read the current month by -
    before, only Home did, and the rest set a whole month of salaries
    against half a month of revenue."""
    today = today_local()
    return (period.through(today) if period.contains(today) else None) or period


async def period_totals(company_id: Optional[str], scope: dict, user_id: str, period: Period) -> Dict[str, Any]:
    """Every money total of one period, read the one way all modules share:
    the period's whole business days (services/business_calendar), every
    record in them - summed in the database, never a first-1000 slice - and
    monthly costs (payroll, depreciation) by their share of days in the
    period. Raw values, no visibility redaction: each caller applies its
    viewer's own (period_income_expense below does it for the profit
    formula), so two screens asking for the same period start from the
    same numbers."""
    # An invoice for a fixed asset is not an expense of its day - the asset
    # is expensed through its depreciation month by month - but its VAT is
    # still a credit, and it is still one of the period's invoices. A credit
    # note takes its (negative) amounts off every sum and is not counted as
    # an invoice.
    invoices = await db.invoices.aggregate([
        {"$match": {**scope, "date": period.datetime_filter(), **NOT_AN_ASSET}},
        {"$group": {"_id": None, "total": {"$sum": "$total_amount"}, "net": {"$sum": INVOICE_NET_EXPRESSION}}},
    ]).to_list(ALL_ROWS)
    all_invoices = await db.invoices.aggregate([
        {"$match": {**scope, "date": period.datetime_filter()}},
        {"$group": {"_id": None, "total": {"$sum": "$total_amount"}, "vat": {"$sum": "$vat_amount"},
                    "count": {"$sum": {"$cond": [{"$eq": ["$document_type", CREDIT_NOTE]}, 0, 1]}}}},
    ]).to_list(ALL_ROWS)
    revenue = await db.daily_revenue.aggregate([
        {"$match": {**scope, "date": period.text_filter()}},
        {"$group": {"_id": None, "fiscal": {"$sum": "$fiscal_revenue"},
                    "pocket": {"$sum": "$pocket_money"}, "card": {"$sum": "$card_revenue"}}},
    ]).to_list(ALL_ROWS)
    # The till's sales by VAT rate: a day split by the groups of its daily
    # report counts each group at its own rate, any other day whole at its
    # one rate (services/revenue_vat).
    revenue_by_rate = await db.daily_revenue.aggregate([
        {"$match": {**scope, "date": period.text_filter(), "vat_groups.0": {"$exists": False}}},
        {"$group": {"_id": "$vat_rate_percent", "fiscal": {"$sum": "$fiscal_revenue"}}},
    ]).to_list(ALL_ROWS) + await db.daily_revenue.aggregate([
        {"$match": {**scope, "date": period.text_filter(), "vat_groups.0": {"$exists": True}}},
        {"$unwind": "$vat_groups"},
        {"$group": {"_id": "$vat_groups.rate_percent", "fiscal": {"$sum": "$vat_groups.amount"}}},
    ]).to_list(ALL_ROWS)
    revenue_days = await db.daily_revenue.distinct("date", {**scope, "date": period.text_filter()})
    expenses = await db.expenses.aggregate([
        {"$match": {**scope, "date": period.text_filter(), **NOT_WAGES}},
        {"$group": {"_id": None, "total": {"$sum": "$amount"}}},
    ]).to_list(ALL_ROWS)
    # Invoices issued to customers: revenue and VAT on their issue date.
    issued_rows = await db.billing_documents.aggregate([
        {"$match": {**scope, **ISSUED_INVOICE_REVENUE, "issue_date": period.text_filter()}},
        {"$group": {"_id": "$payment_method", "total": {"$sum": "$total_amount"}, "vat": {"$sum": "$vat_amount"},
                    "net": {"$sum": "$amount_without_vat"},
                    "count": {"$sum": {"$cond": [{"$eq": ["$doc_type", "credit_note"]}, 0, 1]}}}},
    ]).to_list(ALL_ROWS)
    issued = {field: sum(float(row.get(field) or 0) for row in issued_rows) for field in ("total", "vat", "net", "count")}
    # How the money of those invoices came: cash, card, or by bank (owed until paid).
    issued_by_method: Dict[str, float] = {"cash": 0.0, "card": 0.0, "bank_transfer": 0.0}
    for row in issued_rows:
        method = row.get("_id") if row.get("_id") in issued_by_method else "bank_transfer"
        issued_by_method[method] += float(row.get("total") or 0)

    # VAT inside fiscal revenue at each part's own rate (20% unless set,
    # 9%, 0%...) - summed per rate, which is the same sum record by record.
    fiscal_vat = sum(
        revenue_vat.vat_of(revenue_vat.rate_of(row["_id"]), float(row.get("fiscal") or 0)) for row in revenue_by_rate
    )
    till = revenue[0] if revenue else {}
    invoice = invoices[0] if invoices else {}
    every_invoice = all_invoices[0] if all_invoices else {}
    return {
        "period": period,
        "fiscal_revenue": float(till.get("fiscal") or 0),
        "pocket_money": float(till.get("pocket") or 0),
        "card_revenue": float(till.get("card") or 0),
        "fiscal_vat": fiscal_vat,
        "invoice_total": float(invoice.get("total") or 0),
        "invoice_vat": float(every_invoice.get("vat") or 0),
        "invoice_net": float(invoice.get("net") or 0),
        "invoice_count": int(every_invoice.get("count") or 0),
        "asset_invoice_total": float(every_invoice.get("total") or 0) - float(invoice.get("total") or 0),
        "off_book_expenses": float(expenses[0].get("total") or 0) if expenses else 0.0,
        "issued_invoice_total": float(issued.get("total") or 0),
        "issued_invoice_vat": float(issued.get("vat") or 0),
        "issued_invoice_net": float(issued.get("net") or 0),
        "issued_invoice_count": int(issued.get("count") or 0),
        "issued_by_method": issued_by_method,
        "payroll_cost": await get_payroll_cost_for_period(company_id, user_id, period.start, period.end),
        "depreciation_cost": await get_depreciation_cost_for_period(company_id, user_id, period.start, period.end),
        "revenue_days": sorted(d for d in revenue_days if isinstance(d, str)),
        # Company money spent personally (the personal notebook) - never a
        # business expense; only its viewers see it, apart (personal_use).
        "personal_withdrawals": await personal_withdrawals_for_period(company_id, period),
    }


async def personal_withdrawals_for_period(company_id: Optional[str], period: Period) -> float:
    """What the personal notebook recorded as company money spent
    personally, on the days of the period."""
    if not company_id:
        return 0.0
    rows = await db.personal_wallet_entries.aggregate([
        {"$match": {"company_id": company_id, "date": period.text_filter()}},
        {"$group": {"_id": None, "total": {"$sum": "$amount"}}},
    ]).to_list(ALL_ROWS)
    return float(rows[0].get("total") or 0) if rows else 0.0


def personal_use(totals: Dict[str, Any], profit: Optional[float], visibility: dict) -> Dict[str, Optional[float]]:
    """The personal notebook beside the business's own numbers, for its
    viewers only: what was spent personally in the period and - for whoever
    also sees the profit - what is left in the business after it. Nulls
    for everyone else: their numbers are the business's alone."""
    if not visibility.get("personal_wallet"):
        return {"personal_withdrawals": None, "left_after_personal": None}
    spent = round(totals.get("personal_withdrawals", 0.0), 2)
    return {
        "personal_withdrawals": spent,
        "left_after_personal": round(profit - spent, 2) if profit is not None else None,
    }


def round_to_cents_keeping_total(values: List[float]) -> List[float]:
    """Amounts rounded to the cent so that together they make exactly the
    rounded total (largest remainder): the cents a day's share loses go to
    the days that lost the most, never a sum off by a few cents."""
    if not values:
        return []
    exact = [float(value or 0) * 100 for value in values]
    floors = [math.floor(cents) for cents in exact]
    missing = int(round(sum(exact))) - sum(floors)
    order = sorted(range(len(exact)), key=lambda i: exact[i] - floors[i], reverse=True)
    for i in order[:max(0, missing)]:
        floors[i] += 1
    return [round(cents / 100, 2) for cents in floors]


def vat_due_of(totals: Dict[str, Any]) -> float:
    """The VAT a period owes the state: the VAT of its sales - the till's
    and the invoices issued to customers - less the VAT of its purchase
    invoices (a fixed asset's too; a credit note takes its own off). Below
    zero it is VAT to reclaim. The one formula Home, the statistics, the
    cash flow and the assistant all read - neither pocket money nor the
    expenses without invoice carry VAT, so it is the same for every viewer."""
    return (
        float(totals.get("fiscal_vat") or 0) + float(totals.get("issued_invoice_vat") or 0)
        - float(totals.get("invoice_vat") or 0)
    )


def period_income_expense(totals: Dict[str, Any], visibility: Optional[dict] = None) -> tuple:
    """(income, expense) of period_totals through _profit_formula - with a
    viewer's visibility, hidden pocket money, off-book expenses and payroll
    count as zero (the same redaction /statistics/summary applies); without
    one, the real values. The personal notebook is never part of either."""
    show_pocket = visibility is None or visibility["pocket_money"]
    show_off_book = visibility is None or visibility["off_book_expenses"]
    show_payroll = visibility is None or visibility.get("payroll", True)
    return _profit_formula(
        fiscal_revenue=totals["fiscal_revenue"], pocket_money=totals["pocket_money"] if show_pocket else 0,
        invoice_total=totals["invoice_total"], off_book_expenses=totals["off_book_expenses"] if show_off_book else 0,
        payroll_cost=totals["payroll_cost"] if show_payroll else 0, depreciation_cost=totals["depreciation_cost"],
        issued_invoices=totals.get("issued_invoice_total", 0.0),
    )


PROFIT_COMPANY_FIELDS = {"_id": 0, "id": 1, "vat_registered": 1, "vat_number": 1, "modules": 1}


async def period_profit(
    company_id: Optional[str], scope: dict, user_id: str, period: Period,
    visibility: Optional[dict] = None, company: Optional[dict] = None,
    totals: Optional[Dict[str, Any]] = None, today: Optional[date] = None,
) -> Dict[str, Any]:
    """The one profit of a period (P1-1): Home's and the statistics'
    "Печалба", the notebook's safe-to-withdraw, the assistant, the
    locations, the PDF report and the margins' operating profit are all
    this - before, the same month came out with three different profits.

    - income: the till, the invoices issued to customers and the pocket
      money - without VAT for a business registered for VAT (the VAT is the
      state's money), as they are for one that is not;
    - expense: the purchase invoices (without VAT when registered) and the
      expenses without invoice that are no recurring cost's payment (goods
      and materials); the recurring costs - rent, utilities... - by the days
      of their month; the payroll by the days of its month, with the
      salaries not entered yet (this month and the last) by those in Екип;
      the depreciation.

    With a viewer's visibility, what they may not see (pocket money,
    expenses without invoice, payroll) is out, as out of their totals;
    without one, everything counts. `period` is taken as given - a caller
    wanting "so far" passes counted_period(...)."""
    if company is None and company_id:
        company = await db.companies.find_one({"id": company_id}, PROFIT_COMPANY_FIELDS)
    vat_registered = company_vat_registered(company)
    show_pocket = visibility is None or bool(visibility["pocket_money"])
    show_off_book = visibility is None or bool(visibility["off_book_expenses"])
    show_payroll = visibility is None or bool(visibility.get("payroll", True))
    # Salaries not entered yet are expected - for whoever sees the payroll
    # of a business that keeps it.
    expect_payroll = show_payroll and company_modules(company)["payroll"]
    today = today or today_local()

    async def _no_payroll_expected() -> float:
        return 0.0

    async def _given_totals() -> Dict[str, Any]:
        return totals  # type: ignore[return-value]

    period_sums, recurring, payroll_to_come = await asyncio.gather(
        _given_totals() if totals is not None else period_totals(company_id, scope, user_id, period),
        recurring_service.period_costs(db, company_id, scope, period, show_off_book, vat_registered),
        expected_payroll(company_id, scope, period, today) if expect_payroll else _no_payroll_expected(),
    )
    pocket = period_sums["pocket_money"] if show_pocket else 0.0
    if vat_registered:
        income = (
            period_sums["fiscal_revenue"] - period_sums["fiscal_vat"]
            + period_sums.get("issued_invoice_net", 0.0) + pocket
        )
        purchases = period_sums["invoice_net"]
    else:
        income = period_sums["fiscal_revenue"] + period_sums.get("issued_invoice_total", 0.0) + pocket
        purchases = period_sums["invoice_total"]
    # The payments of recurring costs are among the invoices and expenses
    # of their day; the costs themselves count by their days below.
    goods = max(purchases + (period_sums["off_book_expenses"] if show_off_book else 0.0) - recurring["paid"], 0.0)
    payroll = (period_sums["payroll_cost"] + payroll_to_come) if show_payroll else 0.0
    depreciation = period_sums["depreciation_cost"]
    expense = goods + payroll + recurring["accrued"] + depreciation
    # Each total rounded once, at the end, and the profit is their
    # difference: income - expense = profit to the cent wherever they are
    # shown. Rounded apart, the shares of a month's costs by its days (rent
    # 300 / 31 a day) left a cent between the profit and income - expense,
    # and between a chart's days and its total, on half the days of a
    # 31-day month.
    income, expense = round(income, 2), round(expense, 2)
    return {
        "income": income,
        "expense": expense,
        "profit": round(income - expense, 2),
        "vat_excluded": vat_registered,
        "goods": goods,
        "payroll": payroll,
        "payroll_expected": payroll_to_come if show_payroll else 0.0,
        "recurring": recurring["accrued"],
        "recurring_items": int(recurring["items"]),
        "depreciation": depreciation,
        "totals": period_sums,
    }


async def issued_invoices_by_day(scope: dict, period: Period) -> Dict[str, Dict[str, float]]:
    """Invoices issued to customers on each day of the period ("YYYY-MM-DD"
    -> {"total", "vat"}): revenue and VAT of their issue date, so a day's
    chart and the period's totals read the same documents."""
    rows = await db.billing_documents.find(
        {**scope, **ISSUED_INVOICE_REVENUE, "issue_date": period.text_filter()},
        {"_id": 0, "issue_date": 1, "total_amount": 1, "vat_amount": 1, "amount_without_vat": 1},
    ).to_list(ALL_ROWS)
    days: Dict[str, Dict[str, float]] = {}
    for row in rows:
        day = str(row.get("issue_date") or "")[:10]
        entry = days.setdefault(day, {"total": 0.0, "vat": 0.0, "net": 0.0})
        entry["total"] += float(row.get("total_amount") or 0)
        entry["vat"] += float(row.get("vat_amount") or 0)
        entry["net"] += float(row.get("amount_without_vat") or 0)
    return days


async def monthly_costs_by_day(
    company_id: Optional[str], user_id: str, period: Period, include_payroll: bool = True,
) -> Dict[str, Dict[str, float]]:
    """Payroll and depreciation falling on each day of the period, in two
    parts ("YYYY-MM-DD" -> {"monthly": EUR, "wages": EUR}): "monthly" is the
    month's payroll and depreciation spread evenly over its days - a cost of
    the month, not of the day, so a day chart keeps it out of its bars;
    "wages" is what Work Schedule paid for the shifts worked that day. A
    chart's days add up to exactly what period_totals counts for the same
    period. Without `include_payroll` (a viewer who does not keep the
    payroll) the payroll and the wages are out, as in their totals."""
    per_month: Dict[tuple, float] = {}
    for year, month in period.months():
        whole = Period.month(year, month)
        payroll = (
            await get_payroll_cost_for_period(company_id, user_id, whole.start, whole.end, include_wages=False)
            if include_payroll else 0.0
        )
        per_month[(year, month)] = payroll + await get_depreciation_cost_for_period(company_id, user_id, whole.start, whole.end)
    # Wages paid by Work Schedule fall on the days that were worked.
    wages = await schedule_wages_by_day(company_id, user_id, period) if include_payroll else {}
    return {
        day.isoformat(): {
            "monthly": per_month[(day.year, day.month)] / days_in_month(day.year, day.month),
            "wages": wages.get(day.isoformat(), 0.0),
        }
        for day in period.iter_days()
    }


# A day-by-day pace means nothing over an open-ended or many-year range.
PACE_MAX_DAYS = 1830


async def period_pace(
    company_id: Optional[str], period: Period, income: float, revenue_days: List[str],
    unprojected: float = 0.0,
) -> Optional[Dict[str, Any]]:
    """How a period is going, day by day - the rule every screen shows for
    "average per day" and "expected end":

    - average per day = income / the days revenue was entered on (a day
      nobody entered is unknown, never a zero-revenue day; a closed day
      or a day still to come is not a day of the average);
    - expected end, for a period still running = average per day x every
      open day of the period (closed days from the company's calendar).

    `income` and `revenue_days` are the period's totals so far (counted
    through today for a running period). `unprojected` is income that is
    no day's takings - invoices issued so far: added to the expected end
    as it is, never averaged over the days."""
    if period.days > PACE_MAX_DAYS:
        return None
    today = today_local()
    closed_weekdays, exceptions_map = await get_closed_days_lookup(company_id)
    open_days = [day for day in period.iter_days() if not is_date_closed(day.isoformat(), closed_weekdays, exceptions_map)]
    is_current = period.contains(today)
    entered = len(revenue_days)
    average = income / entered if entered else None
    expected = average * len(open_days) + unprojected if is_current and average is not None else None
    return {
        "is_current": is_current,
        "open_days": len(open_days),
        "open_days_so_far": sum(1 for day in open_days if day <= today),
        "revenue_days": entered,
        "avg_per_revenue_day": round(average, 2) if average is not None else None,
        "expected_income": round(expected, 2) if expected is not None else None,
    }


async def _compute_month_profit(
    company_id: Optional[str], scope: dict, user_id: str, start_date: str, end_date: str,
    visibility: Optional[dict] = None,
) -> float:
    """The one profit (period_profit) of a period so far - the business's
    own profit, before any personal use (the notebook takes that off
    itself). With a viewer's visibility, what they may not see (pocket
    money, off-book expenses, the payroll) is out of it, as out of their
    totals."""
    one_profit = await period_profit(
        company_id, scope, user_id, counted_period(Period.parse(start_date, end_date)), visibility,
    )
    return float(one_profit["profit"])

def generate_wallet_advice(
    total_spent: float,
    needs_total: float,
    wants_total: float,
    category_totals: dict,
    last_month_category_totals: dict,
    profit_this_month: Optional[float],
    safe_to_spend: Optional[float],
    threshold_percent: float,
    spent_percent_of_profit: Optional[float],
    upcoming: list,
) -> List[str]:
    """Deterministic personal-finance advice - no AI call, so it's free and
    instant. Each rule is a standard piece of household-finance guidance
    (the 50/30 needs/wants split, a fixed-obligations ceiling, a reserve
    reminder...) applied to this company's own numbers."""
    advice: List[str] = []

    if total_spent == 0:
        advice.append("📊 Няма въведени лични разходи за този месец все още")
        return advice

    # The main alert - mirrors Home's existing PriceAlertPopup threshold pattern.
    if spent_percent_of_profit is not None:
        if spent_percent_of_profit >= threshold_percent:
            advice.append(
                f"🔴 Личните тегления вече са {spent_percent_of_profit:.0f}% от печалбата за месеца "
                f"(праг {threshold_percent:.0f}%) - рискувате да вкарате фирмата в преразход"
            )
        elif spent_percent_of_profit >= threshold_percent * 0.6:
            advice.append(
                f"🟡 Личните тегления достигнаха {spent_percent_of_profit:.0f}% от печалбата - "
                "следете внимателно до края на месеца"
            )
        else:
            advice.append(f"✅ Личните тегления са {spent_percent_of_profit:.0f}% от печалбата - в норма")

    # 50/30 needs-vs-wants split (standard 50/30/20 framework, minus the
    # savings leg - this ledger doesn't track savings separately).
    if total_spent > 0:
        needs_pct = needs_total / total_spent * 100
        wants_pct = wants_total / total_spent * 100
        if needs_pct > 65:
            advice.append(
                f"⚠️ Фиксираните задължения (кредити, лизинг, комунални) са {needs_pct:.0f}% от "
                "личните разходи - при повечето бюджети здравословният дял е около 50%"
            )
        if wants_pct > 40:
            advice.append(
                f"📊 Променливите/необвързващи разходи са {wants_pct:.0f}% от тефтерчето - "
                "има пространство за съкращаване, ако месецът натежи"
            )

    # Category trend spikes vs last month.
    for category, amount in category_totals.items():
        prev = last_month_category_totals.get(category, 0)
        if prev > 20 and amount > prev * 1.2:
            growth = (amount - prev) / prev * 100
            advice.append(f"📈 Разходите за „{category}“ са нараснали с {growth:.0f}% спрямо миналия месец")

    # Reserve reminder - only when things look healthy, so it doesn't pile
    # onto someone already in the red.
    if spent_percent_of_profit is not None and spent_percent_of_profit < threshold_percent * 0.6:
        advice.append("💡 Обмислете да заделяте поне 10% от личните средства като резерв, преди да похарчите останалото")

    # Upcoming recurring obligations that would eat into what's still safe to spend.
    for item in upcoming:
        note = f"📅 Предстои плащане „{item['description']}“ ({fmt_eur(item['amount'])}) на {item['next_due_date']}"
        if safe_to_spend is not None and safe_to_spend - item["amount"] < 0:
            note += " - текущото „безопасно за теглене“ не го покрива"
        advice.append(note)

    return advice








# ===================== STATISTICS ENDPOINTS =====================


# ===================== "ASK YOUR OWN NUMBERS" AI CHAT (Module 4, Finding #3) =====================
# Explicitly NOT a general chatbot and never talks to NAP or any outside
# system - it answers only from the company's own stored invoices/
# expenses/revenue. The model never queries the database itself: this
# module computes a small, company-scoped digest of real numbers FIRST
# (the exact same visibility rules as /statistics/summary above), then
# asks the model only to phrase an answer FROM that digest. That's what
# keeps the hard part - scoping/safety - in this Python code instead of
# in anything the model decides to do, and it's also why the API always
# hands the digest back alongside the answer: the frontend shows the real
# numbers behind the answer, never a bare verdict.

async def _business_digest_period(
    company_id: Optional[str], scope: dict, user_id: str, start_date: str, end_date: str, visibility: dict
) -> dict:
    """One period's totals for the chat digest - the one profit
    (period_profit) with the same visibility as /statistics/summary, so the
    chat and Home give the same figures for the same period."""
    one_profit = await period_profit(
        company_id, scope, user_id, counted_period(Period.parse(start_date, end_date)), visibility,
    )
    totals = one_profit["totals"]
    total_income, total_expense = one_profit["income"], one_profit["expense"]
    profit = round(total_income - total_expense, 2) if visibility["profit"] else None
    return {
        "revenue": round(total_income, 2),
        "expenses": round(total_expense, 2),
        "profit": profit,
        # Revenue and expenses without VAT (a business registered for VAT).
        "vat_excluded": one_profit["vat_excluded"],
        # Company money spent personally and what is left after it - for
        # viewers of the personal notebook only (null for anyone else).
        **personal_use(totals, profit, visibility),
        "invoice_count": totals["invoice_count"],
        # Part of revenue: invoices issued to customers (with VAT).
        "issued_invoices": round(totals["issued_invoice_total"], 2),
        "issued_invoice_count": totals["issued_invoice_count"],
    }

async def _business_digest_top_expenses(scope: dict, start_date: str, end_date: str, visibility: dict, limit: int = 8) -> List[dict]:
    """Top suppliers (invoices) and, only if this viewer may see them, top
    off-book expense descriptions - for 'what are my biggest expenses'
    style questions."""
    from collections import defaultdict

    period = Period.parse(start_date, end_date)
    invoices = await db.invoices.find(
        {**scope, "date": period.datetime_filter(), **NOT_AN_ASSET}, {"_id": 0, "total_amount": 1, "supplier": 1}
    ).to_list(ALL_ROWS)

    by_name: Dict[str, float] = defaultdict(float)
    for inv in invoices:
        by_name[inv.get("supplier") or "—"] += inv.get("total_amount", 0)
    items: List[Dict[str, Any]] = [{"name": name, "amount": round(amount, 2), "source": "invoice"} for name, amount in by_name.items()]

    if visibility["off_book_expenses"]:
        expenses = await db.expenses.find(
            {**scope, "date": period.text_filter(), **NOT_WAGES}, {"_id": 0, "amount": 1, "description": 1}
        ).to_list(ALL_ROWS)
        by_desc: Dict[str, float] = defaultdict(float)
        for exp in expenses:
            by_desc[exp.get("description") or "—"] += exp.get("amount", 0)
        items += [{"name": name, "amount": round(amount, 2), "source": "off_book"} for name, amount in by_desc.items()]

    items.sort(key=lambda x: x["amount"], reverse=True)
    return items[:limit]

def receivable_left(r: dict) -> float:
    """What is still owed on a receivable - its amount less what was paid
    in parts and what credit notes took off; nothing once its document is
    cancelled."""
    if r.get("cancelled"):
        return 0.0
    owed = float(r.get("amount") or 0) - float(r.get("paid_amount") or 0) - float(r.get("credited_amount") or 0)
    return max(owed, 0.0)


def receivable_refund_due(r: dict) -> float:
    """What the business is to give back on a receivable: paid beyond what
    the credit notes left owed - or all that was paid once its document is
    cancelled."""
    paid = float(r.get("paid_amount") or 0)
    if r.get("cancelled"):
        return paid
    return max(paid + float(r.get("credited_amount") or 0) - float(r.get("amount") or 0), 0.0)


# What a receivable's balance is read from.
RECEIVABLE_BALANCE_FIELDS = {"_id": 0, "amount": 1, "paid_amount": 1, "credited_amount": 1, "cancelled": 1, "due_date": 1}


async def receivables_summary_for(scope: dict) -> dict:
    """What customers owe now and what of it is overdue - one count for the
    receivables screen, the signal and the assistant."""
    now_str = today_local().isoformat()
    unpaid = await db.receivables.find({**scope, "is_paid": False}, RECEIVABLE_BALANCE_FIELDS).to_list(ALL_ROWS)
    still_owed = [r for r in unpaid if receivable_left(r) > 0]
    overdue = [r for r in still_owed if r.get("due_date") and r["due_date"] < now_str]
    return {
        "total_owed": round(sum(receivable_left(r) for r in still_owed), 2),
        "unpaid_count": len(still_owed),
        "total_overdue": round(sum(receivable_left(r) for r in overdue), 2),
        "overdue_count": len(overdue),
    }


async def _business_digest_receivables(scope: dict) -> dict:
    """What customers owe the business - the mirror image of
    unpaid_invoices above, and a glaring gap in the original digest: a
    question like 'кой ми дължи пари?' had no data to answer from at all.
    Same aggregation as GET /receivables/summary, kept in sync by hand
    since that endpoint lives in routers/receivables.py (star-imported
    from here, not the other way around)."""
    return await receivables_summary_for(scope)

async def _business_digest_vat_due(
    company_id: Optional[str], scope: dict, user_id: str, start_date: str, end_date: str
) -> float:
    """VAT owed to NAP for this period (sales VAT minus purchase VAT) - the
    same period_totals as /statistics/summary's vat_to_pay. Role-invariant:
    neither pocket_money nor off-book expenses feed into VAT, so this needs
    no extra permission gate beyond the whole endpoint's own
    view_statistics."""
    totals = await period_totals(company_id, scope, user_id, counted_period(Period.parse(start_date, end_date)))
    return round(vat_due_of(totals), 2)

async def _business_digest_roi(company_id: Optional[str], scope: dict, user_id: str, visibility: dict) -> dict:
    """The current month's ROI snapshot for the chat digest: personal money
    put in this month against the month's profit - profit read through
    period_totals like everywhere else (payroll and depreciation
    included). Gated by view_personal_investments at the call site, same
    as the real endpoint; profit/roi_percent/investment_covered are
    independently null-able by view_profit within that."""
    month = Period.current_month()
    personal_expenses = await db.personal_expenses.find({
        "company_id": company_id, "period_month": month.start.month, "period_year": month.start.year
    }, {"_id": 0, "amount": 1}).to_list(ALL_ROWS) if company_id else []
    total_personal = sum(e.get("amount", 0) for e in personal_expenses)

    total_profit = (await period_profit(company_id, scope, user_id, counted_period(month), visibility))["profit"]
    roi_percent = (total_profit / total_personal * 100) if total_personal > 0 else (0 if total_profit <= 0 else 100)

    return {
        "total_personal_investment": round(total_personal, 2),
        "total_profit": round(total_profit, 2) if visibility["profit"] else None,
        "roi_percent": round(roi_percent, 1) if visibility["profit"] else None,
        "investment_covered": (total_profit >= total_personal) if visibility["profit"] else None,
    }

async def _business_digest_assets(scope: dict) -> dict:
    """Same aggregation as GET /assets/summary."""
    assets = await db.assets.find(scope, {"_id": 0}).to_list(ALL_ROWS)
    enriched = [enrich_asset_with_depreciation(a) for a in assets]
    active = [a for a in enriched if a["status"] != "disposed"]
    return {
        "active_count": len(active),
        "total_net_book_value": round(sum(a["net_book_value"] for a in active), 2),
        "monthly_depreciation_total": round(sum(a["monthly_depreciation"] for a in active if a["status"] == "active"), 2),
    }

async def _business_digest_payroll(company_id: Optional[str], user_id: str, scope: dict, start_date: str, end_date: str) -> dict:
    """This period's payroll cost (already folded into expenses above) plus
    a headcount, for 'колко служители имам'/'колко ми струват заплатите'
    style questions."""
    total_cost = await get_payroll_cost_for_period(company_id, user_id, start_date, end_date)
    employee_count = await db.employees.count_documents({**scope, "active": True})
    return {"total_employer_cost": round(total_cost, 2), "employee_count": employee_count}

async def _business_digest_schedule(company_id: Optional[str], start_date: str, end_date: str) -> dict:
    """Work Schedule's hours/pay for this period, what's not yet marked
    paid, and who's on leave today - the schedule-side mirror of
    _business_digest_payroll above, for "колко часа отработи екипът"/"кой
    е в отпуск" style questions that payroll's own numbers can't answer."""
    if not company_id:
        return {"total_hours": 0, "estimated_pay": 0, "unpaid_amount": 0, "on_leave_today": []}
    # Deferred import - routers/schedule.py itself does `from server import
    # *`, so a top-level import here would cycle; safe by request time.
    from routers.schedule import _resolve_occurrences, payable_totals
    shifts = await db.work_shifts.find({"company_id": company_id}, {"_id": 0}).to_list(5000)
    occurrences = await _resolve_occurrences(shifts, company_id, start_date, end_date) if shifts else []
    total_hours, total_pay, _ = payable_totals(occurrences)
    payments = await db.schedule_payments.find(
        {"company_id": company_id, "period_start": {"$lte": end_date}, "period_end": {"$gte": start_date}},
        {"_id": 0, "amount": 1},
    ).to_list(1000)
    unpaid = round(max(total_pay - sum(p.get("amount", 0) for p in payments), 0), 2)

    today_str = today_local().isoformat()
    on_leave = await db.employee_leave.find(
        {"company_id": company_id, "start_date": {"$lte": today_str}, "end_date": {"$gte": today_str}},
        {"_id": 0, "employee_name": 1, "leave_type": 1},
    ).to_list(100)
    return {
        "total_hours": total_hours, "estimated_pay": total_pay, "unpaid_amount": unpaid,
        "on_leave_today": [
            f"{e['employee_name']} (болничен)" if e.get("leave_type") == LeaveType.SICK.value else e["employee_name"]
            for e in on_leave
        ],
    }

async def _business_digest_scan_credits(company_id: Optional[str], user_id: str) -> dict:
    """No extra permission gate - same as GET /scan-credits, visible to
    any authenticated team member since it's a shared company resource,
    not private financial data."""
    summary = await scan_credit_service.get_balance_summary(company_id, user_id)
    return {
        "total_remaining": summary["free_remaining"] + summary["purchased_balance"],
        "auto_reload_enabled": summary.get("auto_reload_enabled", False),
    }

class ChatHistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str

class BusinessChatQuery(BaseModel):
    question: str
    # Prior turns of THIS chat session, oldest first - the client resends
    # them on every call since this endpoint is otherwise fully stateless.
    # Without this, every message was its own context-free request and the
    # model had no idea what a follow-up question ("сравни с него", "ами
    # миналата седмица?") was even referring to - a real bug, not just a
    # narrow-data limitation. Capped server-side regardless of what the
    # client sends (see ask_my_numbers).
    history: List[ChatHistoryTurn] = []
    # The app's current UI language - the answer used to be hardcoded to
    # Bulgarian regardless of this, so a viewer with the UI set to English
    # got an English screen around a Bulgarian answer. Defaults to "bg"
    # for an older client that doesn't send it yet.
    language: Literal["bg", "en"] = "bg"

class BusinessChatResponse(BaseModel):
    answer: str
    digest: dict


# ===================== PROACTIVE SECOND BRAIN ENGINE (Module 11, Finding #1) =====================
# Every piece of intelligence this audit found - the forecast engine,
# price alerts, scan-credit runway, budget thresholds, reorder nudges,
# receivables due dates - already existed as its own separate signal,
# each bolted onto the push pipeline independently. This is the one
# ranking layer over all of them: it recomputes each signal fresh, scores
# how urgent it is, and returns one ordered "here's what matters today"
# list - the single source both GET /proactive/signals (the Home
# morning-briefing card) and the once-daily digest push below read from,
# so a sixth or seventh signal later is one more builder in the list, not
# a new push pipeline bolted on separately.
#
# This deliberately does NOT replace any of the existing dedicated push
# triggers (budget alert, VAT threshold, scan-credit depletion, calendar
# reminders) - those already have their own proven per-signal dedup and
# are still the right way to fire the instant something genuinely urgent
# crosses a line. This engine is the layer above them.

# Below this priority, a signal is real but not worth interrupting anyone
# with a push - it still shows in GET /proactive/signals for whenever
# they next open the app. Tuned deliberately high: a once-daily digest
# that fires on every minor thing is exactly the notification-fatigue
# failure mode this engine exists to avoid.
PROACTIVE_PUSH_WORTHY_PRIORITY = 70

def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


# The language the signals are written in: the viewer's app language. Home
# and GET /proactive/signals pass it; the morning push takes the one the
# person's app last said (users.language). Every builder writes its words
# through tr(bulgarian, english) and its amounts through tr_eur - one switch
# for one computation, a context variable, so a request in the other
# language at the same moment never sees it.
_SIGNALS_ENGLISH: contextvars.ContextVar[bool] = contextvars.ContextVar("signals_english", default=False)
_MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]
_WEEKDAY_NAMES_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def signals_in_english() -> bool:
    return _SIGNALS_ENGLISH.get()


def tr(bg: str, en: str) -> str:
    """A signal's words in the viewer's language."""
    return en if _SIGNALS_ENGLISH.get() else bg


def tr_eur(value: Optional[float]) -> str:
    return fmt_eur(value, _SIGNALS_ENGLISH.get())


def tr_amount(value: Optional[float]) -> str:
    return fmt_amount(value, _SIGNALS_ENGLISH.get())


def tr_count(count: int, bg_one: str, bg_many: str, en_one: str, en_many: str) -> str:
    """"1 фактура", "3 фактури" - "1 invoice", "3 invoices"."""
    return f"{count} {tr(bg_one if count == 1 else bg_many, en_one if count == 1 else en_many)}"


def tr_day(day: date) -> str:
    """"21 ноември" - "21 November"."""
    return tr(f"{day.day} {_MONTHS_BG_GENITIVE[day.month - 1]}", f"{day.day} {_MONTHS_EN[day.month - 1]}")


def tr_month(year: int, month: int) -> str:
    """"ноември 2026" - "November 2026" (in a sentence)."""
    return tr(f"{_MONTHS_BG_GENITIVE[month - 1]} {year}", f"{_MONTHS_EN[month - 1]} {year}")


def tr_and_more(count: int) -> str:
    """" и още 2" - " and 2 more"; nothing for none."""
    return tr(f" и още {count}", f" and {count} more") if count > 0 else ""

async def _latest_invoice_date_by_supplier(scope: dict, suppliers: set) -> Dict[str, datetime]:
    """Newest invoice date per supplier (keys lower-cased), one indexed
    query per supplier - only ever asked for the few with overdue invoices."""
    latest: Dict[str, datetime] = {}
    for supplier in suppliers:
        docs = await db.invoices.find(
            {**scope, "supplier": {"$regex": f"^{re.escape(supplier)}$", "$options": "i"}},
            {"_id": 0, "date": 1},
        ).sort("date", -1).limit(1).to_list(1)
        if docs and isinstance(docs[0].get("date"), datetime):
            latest[supplier.lower()] = _as_utc(docs[0]["date"])
    return latest

async def split_overdue_invoices(scope: dict) -> tuple:
    """(unpaid, overdue, likely_paid) for bank-transfer purchase invoices.

    likely_paid = overdue invoices from a supplier the company bought from
    again AFTER the due date: suppliers rarely keep delivering to a customer
    who doesn't pay, so these are far more often paid by bank and simply
    never ticked in the app than really overdue. The rest of `overdue` is
    what stays a money-at-risk warning."""
    unpaid = await db.invoices.find(
        {**scope, "payment_method": "bank_transfer", "is_paid": False},
        {"_id": 0, "id": 1, "supplier": 1, "total_amount": 1, "paid_amount": 1, "credited_amount": 1, "payment_due_date": 1},
    ).to_list(ALL_ROWS)
    # Overdue once the due day has passed, on the business's calendar - the
    # same rule as /statistics/summary and the invoice list's filter.
    today = today_local()
    overdue = [
        inv for inv in unpaid
        if isinstance(inv.get("payment_due_date"), datetime)
        and (due_day := business_day(inv["payment_due_date"])) is not None and due_day < today
    ]
    latest = await _latest_invoice_date_by_supplier(scope, {inv.get("supplier") or "" for inv in overdue} - {""})
    likely_paid = [
        inv for inv in overdue
        if (inv.get("supplier") or "").lower() in latest
        and latest[(inv.get("supplier") or "").lower()] > _as_utc(inv["payment_due_date"])
    ]
    likely_ids = {inv["id"] for inv in likely_paid}
    really_overdue = [inv for inv in overdue if inv["id"] not in likely_ids]
    return unpaid, really_overdue, likely_paid

def _owed(invoices: List[dict]) -> float:
    return sum(invoice_left(inv) for inv in invoices)

# Where a Home signal leads: the exact tab of Statistics its card is on
# (prices, reorder and weekday cards live under Items, the forecast under
# Overview), not just the screen.
STATS_ITEMS_ROUTE = "/(tabs)/stats?tab=items"
STATS_OVERVIEW_ROUTE = "/(tabs)/stats?tab=overview"

async def _signal_unpaid_invoices(company_id, scope, current_user, visibility) -> List[dict]:
    """Unpaid supplier invoices, split three ways: really overdue (money at
    risk, critical), overdue but most likely already paid (a question with a
    one-tap "mark paid" - before, they were a permanent red alarm for any
    owner who pays by bank and doesn't tick invoices off), and not yet due.

    Only for someone who may see invoices (manage_invoices) or the
    company's figures (view_statistics) - before, anyone in the company got
    the amounts owed, on Home and in the morning push."""
    if not {"manage_invoices", "view_statistics"} & set(current_user.permissions or []):
        return []
    unpaid, overdue, likely_paid = await split_overdue_invoices(scope)
    if not unpaid:
        return []
    signals = []
    if overdue:
        signals.append({
            "key": "unpaid_invoices", "severity": "critical", "priority": 90,
            "title": tr("Просрочени фактури към доставчици", "Overdue supplier invoices"),
            "detail": tr(
                f"{len(overdue)} от {len(unpaid)} неплатени фактури са просрочени - общо {tr_eur(_owed(overdue))}.",
                f"{len(overdue)} of {len(unpaid)} unpaid {'invoice' if len(unpaid) == 1 else 'invoices'} "
                f"{'is' if len(overdue) == 1 else 'are'} overdue - {tr_eur(_owed(overdue))} in all.",
            ),
            "route": "/(tabs)/invoices?paymentFilter=overdue",
            "fingerprint": "overdue|" + ",".join(sorted(inv["id"] for inv in overdue)),
        })
    if likely_paid:
        suppliers = sorted({inv.get("supplier") or "" for inv in likely_paid} - {""})
        names = ", ".join(suppliers[:3]) + tr_and_more(len(suppliers) - 3)
        count = len(likely_paid)
        signals.append({
            "key": "invoices_likely_paid", "severity": "info", "priority": 50,
            "title": (tr(f"{count} просрочени фактури изглеждат платени", f"{count} overdue invoices look paid") if count > 1
                      else tr("Просрочена фактура изглежда платена", "An overdue invoice looks paid")),
            "detail": tr(
                f"Купувате от {names} и след падежа - най-вероятно са платени по банка, "
                f"но не са отбелязани ({tr_eur(_owed(likely_paid))}). Да ги отбележа ли като платени?",
                f"You kept buying from {names} after the due date - most likely paid by bank "
                f"but not marked ({tr_eur(_owed(likely_paid))}). Mark them as paid?",
            ),
            "route": "/(tabs)/invoices?paymentFilter=overdue",
            "fingerprint": ",".join(sorted(inv["id"] for inv in likely_paid)),
            "actions": ["mark_paid", "snooze"],
            "invoice_ids": [inv["id"] for inv in likely_paid],
        })
    if not overdue and not likely_paid:
        signals.append({
            "key": "unpaid_invoices", "severity": "warning", "priority": 45,
            "title": tr("Неплатени фактури към доставчици", "Unpaid supplier invoices"),
            "detail": tr(
                f"{len(unpaid)} неплатени фактури на обща стойност {tr_eur(_owed(unpaid))}.",
                f"{tr_count(len(unpaid), '', '', 'unpaid invoice', 'unpaid invoices')} - {tr_eur(_owed(unpaid))} in all.",
            ),
            "route": "/(tabs)/invoices?paymentFilter=unpaid",
            "fingerprint": "unpaid|" + ",".join(sorted(inv["id"] for inv in unpaid)),
        })
    return signals

def _count_bg(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


async def _signal_receivables(company_id, scope, current_user, visibility) -> Optional[dict]:
    """What customers owe - counted as debts AND as customers (before, two
    overdue invoices of one customer read "2 customers owe"), with who owes
    the most."""
    if "add_revenue" not in set(current_user.permissions or []):
        return None
    today = today_local().isoformat()
    open_debts = [
        r for r in await db.receivables.find(
            {**scope, "is_paid": False}, {**RECEIVABLE_BALANCE_FIELDS, "customer_id": 1, "customer_name": 1},
        ).to_list(ALL_ROWS)
        if receivable_left(r) > 0
    ]
    if not open_debts:
        return None
    overdue = [r for r in open_debts if r.get("due_date") and str(r["due_date"]) < today]
    shown = overdue or open_debts

    def customer_of(r: dict) -> str:
        return r.get("customer_id") or _compare_key(r.get("customer_name") or "")

    owed_by: Dict[str, float] = {}
    names: Dict[str, str] = {}
    for r in shown:
        owed_by[customer_of(r)] = owed_by.get(customer_of(r), 0.0) + receivable_left(r)
        names.setdefault(customer_of(r), (r.get("customer_name") or "").strip())
    top = max(owed_by, key=lambda key: owed_by[key])
    total = sum(owed_by.values())
    customers = tr_count(len(owed_by), "клиент", "клиента", "customer", "customers")
    most = (tr(f" Най-много дължи {names[top]} - {tr_eur(owed_by[top])}.", f" {names[top]} owes the most - {tr_eur(owed_by[top])}.")
            if len(owed_by) > 1 else tr(f" Дължи {names[top]}.", f" Owed by {names[top]}."))
    if overdue:
        debts = tr_count(len(shown), "просрочено вземане", "просрочени вземания", "overdue payment", "overdue payments")
        return {
            "key": "receivables", "severity": "critical", "priority": 85,
            "title": tr("Просрочени вземания от клиенти", "Overdue payments from customers"),
            "detail": tr(f"{debts} от {customers} - общо {tr_eur(total)}.{most}", f"{debts} from {customers} - {tr_eur(total)} in all.{most}"),
            "route": "/receivables",
        }
    debts = tr_count(len(shown), "неплатено вземане", "неплатени вземания", "unpaid payment", "unpaid payments")
    return {
        "key": "receivables", "severity": "info", "priority": 35,
        "title": tr("Чакащи плащания от клиенти", "Payments due from customers"),
        "detail": tr(f"{debts} от {customers} - общо {tr_eur(total)}.{most}", f"{debts} from {customers} - {tr_eur(total)} in all.{most}"),
        "route": "/receivables",
    }


# The owner's own copy of the data is looked at again after this long.
BACKUP_REMIND_DAYS = 45
BACKUP_REMIND_DAYS_WITH_DAILY = 120


async def _signal_backup(company_id, scope, current_user, visibility) -> Optional[dict]:
    """The owner's own copy of the data (a backup only the owner makes):
    none yet once there is something to lose, or the last one 45+ days old."""
    if current_user.role != "owner":
        return None
    # While the daily backup keeps the data outside the database, a copy of
    # one's own is asked for far less often.
    remind_days = BACKUP_REMIND_DAYS
    if company_id and object_storage.enabled():
        daily: Dict[str, Any] = await db.daily_backup_state.find_one({"company_id": company_id}, {"_id": 0, "stored_day": 1}) or {}
        stored_day = daily.get("stored_day")
        if stored_day and (today_local() - date.fromisoformat(stored_day)).days <= 2:
            remind_days = BACKUP_REMIND_DAYS_WITH_DAILY
    latest = await db.backup_metadata.find(
        {"user_id": current_user.user_id}, {"_id": 0, "created_at": 1},
    ).sort("created_at", -1).limit(1).to_list(1)
    if latest:
        last_day = business_day(latest[0].get("created_at"))
        days = (today_local() - last_day).days if last_day else 0
        if days < remind_days:
            return None
        detail = tr(f"Последният архив е отпреди {days} дни. Създайте нов и го пазете извън приложението.",
                    f"Your last backup is {days} days old. Make a new one and keep it outside the app.")
        fingerprint = f"backup|{last_day}"
    else:
        entered = await db.invoices.count_documents(scope) + await db.daily_revenue.count_documents(scope)
        if entered < 20:
            return None
        detail = tr("Още нямате архив на данните си. Създайте го и го пазете извън приложението - на телефона или в облака.",
                    "You have no backup of your data yet. Make one and keep it outside the app - on your phone or in the cloud.")
        fingerprint = "backup|none"
    return {
        "key": "backup", "severity": "info", "priority": 30, "title": tr("Архив на данните", "Data backup"),
        "detail": detail, "route": "/backup", "fingerprint": fingerprint,
    }


async def _signal_two_factor(company_id, scope, current_user, visibility) -> Optional[dict]:
    """A second step at login, suggested to whoever sees the whole business
    (owner, manager) once there is something to protect - dismissed, it
    does not come back."""
    if current_user.role not in ("owner", "manager") or current_user.two_factor_enabled:
        return None
    if current_user.two_factor_due_at:
        return None  # required of this role: Home asks for it with its day
    entered = await db.invoices.count_documents(scope) + await db.daily_revenue.count_documents(scope)
    if entered < 20:
        return None
    return {
        "key": "two_factor", "severity": "info", "priority": 28, "title": tr("Защити входа", "Protect your sign-in"),
        "detail": tr("Включете втора стъпка при вход - код от телефона след паролата. Някой с паролата ви пак няма да влезе.",
                     "Turn on a second step at sign-in - a code from your phone after the password. "
                     "Someone with your password still won't get in."),
        "route": "/account-security", "fingerprint": "two_factor|off",
    }


# An invoice's amount without VAT and its VAT may differ from its total by
# rounding - by more, something was typed wrong.
INVOICE_SUMS_TOLERANCE = 0.05


async def _signal_invoice_sums(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Invoices of the last year whose amount without VAT and VAT do not
    add up to their total: a typo - or an amount typed with a decimal
    comma that was saved without its cents (before 25.11.2026 most forms
    read "12,50" as 12). For whoever may correct invoices; a reverse-charge
    invoice keeps its own VAT apart and is left out."""
    if "manage_invoices" not in set(current_user.permissions or []):
        return None
    rows = await db.invoices.find(
        {**scope, "date": {"$gte": day_start_utc(today_local() - timedelta(days=365))},
         "vat_treatment": {"$ne": "reverse_charge"}},
        {"_id": 0, "id": 1, "supplier": 1, "invoice_number": 1, "date": 1,
         "amount_without_vat": 1, "vat_amount": 1, "total_amount": 1},
    ).to_list(ALL_ROWS)
    off = [
        row for row in rows
        if abs(float(row.get("amount_without_vat") or 0) + float(row.get("vat_amount") or 0)
               - float(row.get("total_amount") or 0)) > INVOICE_SUMS_TOLERANCE
    ]
    if not off:
        return None
    latest = max(off, key=lambda row: (str(row.get("date") or ""), str(row.get("id"))))
    which = f"{latest.get('supplier') or ''} № {latest.get('invoice_number') or ''}".strip()
    count = len(off)
    return {
        "key": "invoice_sums", "severity": "warning", "priority": 52,
        "title": tr("Фактури с несходни суми", "Invoices whose amounts do not add up"),
        "detail": tr(
            f"{count} {'фактура, в която' if count == 1 else 'фактури, в които'} сумата без ДДС и ДДС не дават общата сума"
            f" - например {which}. Може сума да е записана без стотинките.",
            f"{count} {'invoice' if count == 1 else 'invoices'} whose amount without VAT and VAT do not add up to the total"
            f" - for one, {which}. An amount may have been saved without its cents.",
        ),
        "route": f"/(tabs)/invoices?invoiceId={latest['id']}",
        "fingerprint": "invoice_sums|" + ",".join(sorted(str(row["id"]) for row in off)),
    }


def payment_week(today: date) -> Tuple[date, date, bool]:
    """The days whose payments a week's notice covers: the rest of this
    week through Sunday - or, at the weekend, the week ahead."""
    if today.weekday() >= 5:
        return today, today + timedelta(days=13 - today.weekday()), True
    return today, today + timedelta(days=6 - today.weekday()), False


async def _signal_payments_this_week(company_id, scope, current_user, visibility) -> Optional[dict]:
    """What is to be paid this week: invoices by bank falling due and the
    recurring expenses whose day comes (an invoice that already came for
    one is counted once, as the invoice)."""
    perms = set(current_user.permissions or [])
    if not {"manage_invoices", "view_statistics"} & perms:
        return None
    today = today_local()
    start, end, next_week = payment_week(today)
    unpaid, _, _ = await split_overdue_invoices(scope)
    due = [
        inv for inv in unpaid
        if isinstance(inv.get("payment_due_date"), datetime)
        and (day := business_day(inv["payment_due_date"])) is not None and start <= day <= end
        and invoice_left(inv) > 0
    ]
    recurring: List[Tuple[str, float]] = []
    seen_items: set = set()
    if company_id and {"manage_budget", "view_statistics"} & perms:
        items = await recurring_service.active_items(db, company_id)
        months = sorted({(start.year, start.month), (end.year, end.month)})
        for year, month in months if items else []:
            records = await recurring_service.load_month_records(db, scope, [item["id"] for item in items], year, month)
            occurrences = recurring_service.resolve_month(items, year, month, records)
            for item in items:
                occurrence = occurrences.get(item["id"])
                if not occurrence or occurrence["state"] not in recurring_service.UNPAID_STATES:
                    continue
                if recurring_service.item_kind(item) != recurring_service.INVOICE and not visibility.get("off_book_expenses"):
                    continue
                day = business_day(occurrence["due_date"])
                if day and start <= day <= end and (item["id"], year, month) not in seen_items:
                    seen_items.add((item["id"], year, month))
                    recurring.append((str(item.get("description") or "").strip(), float(occurrence["expected_amount"])))
    if not due and not recurring:
        return None
    parts = []
    if due:
        parts.append(tr_count(len(due), "фактура", "фактури", "invoice", "invoices")
                     + tr(" за ", " for ") + tr_eur(sum(invoice_left(inv) for inv in due)))
    if recurring:
        named = ", ".join(f"{name} {tr_eur(amount)}" for name, amount in recurring[:2])
        if len(recurring) > 2:
            rest = recurring[2:]
            named += (tr(" и още ", " and ")
                      + tr_count(len(rest), "периодичен разход", "периодични разхода", "more recurring expense", "more recurring expenses")
                      + tr(" за ", " for ") + tr_eur(sum(a for _, a in rest)))
        parts.append(named)
    when = tr("Следващата седмица", "Next week") if next_week else tr("Тази седмица", "This week")
    return {
        "key": "payments_this_week", "severity": "info", "priority": 55,
        "title": tr("Плащания следващата седмица", "Payments next week") if next_week else tr("Плащания тази седмица", "Payments this week"),
        "detail": tr(f"{when} (до {end.strftime('%d.%m')}) плащате {' и '.join(parts)}.",
                     f"{when} (through {end.strftime('%d.%m')}) you pay {' and '.join(parts)}."),
        "route": "/(tabs)/invoices?paymentFilter=unpaid",
        "fingerprint": f"{start.isoformat()}|" + ",".join(sorted(inv["id"] for inv in due))
                       + "|" + ",".join(sorted(f"{i}:{y}-{m}" for i, y, m in seen_items)),
    }

async def month_payroll(company_id: Optional[str], scope: dict, year: int, month: int, expect: bool = True) -> Dict[str, float]:
    """A month's payroll: what is recorded for it (the entries counted in
    expenses) and what is still expected - each active employee without an
    entry for the month, by their salary and the month's rates. Together
    they are the month's payroll, each person once."""
    entries = await db.payroll_entries.find(
        {**scope, "period_year": year, "period_month": month},
        {"_id": 0, "employee_id": 1, "total_employer_cost": 1, "counted_in_expenses": 1},
    ).to_list(ALL_ROWS)
    recorded = sum(float(e.get("total_employer_cost") or 0) for e in entries if e.get("counted_in_expenses") is not False)
    expected = 0.0
    if expect:
        have = {e.get("employee_id") for e in entries}
        month_key = f"{year}-{month:02d}"
        employees = await db.employees.find({**scope, "active": True}, {"_id": 0}).to_list(ALL_ROWS)
        # Only who is on the payroll here - a monthly salary, or by the hour
        # (their hours in the schedule); a person of the team without either
        # (the owner, one paid by the schedule) expects none.
        pending = [
            e for e in employees
            if e.get("id") not in have and people_service.has_pay(e)
            and not (e.get("hire_date") and str(e["hire_date"])[:7] > month_key)
        ]
        if pending:
            rates = await get_payroll_rates_dict(company_id, year, month)
            for e in pending:
                expected += (await payroll_breakdown_for(company_id, e, year, month, rates))["total_employer_cost"]
    return {"recorded": round(recorded, 2), "expected": round(expected, 2)}


async def expected_payroll_by_month(
    company_id: Optional[str], scope: dict, period: Period, today: date,
) -> Dict[Tuple[int, int], float]:
    """The whole month's payroll not entered yet, for each month of the
    period that can still expect one: this month and the month before -
    whose payroll is made after it ends. An older month is as it was
    entered."""
    pending = {(today.year, today.month), _add_months(today.year, today.month, -1)}
    expected: Dict[Tuple[int, int], float] = {}
    for year, month in period.months():
        if (year, month) in pending and period.month_share(year, month):
            expected[(year, month)] = (await month_payroll(company_id, scope, year, month, expect=True))["expected"]
    return expected


async def expected_payroll(company_id: Optional[str], scope: dict, period: Period, today: date) -> float:
    """The payroll not entered yet, by the salaries in Екип (each employee
    without an entry for the month, month_payroll), by the period's share
    of each month that can still expect it. The one profit
    (period_profit) counts it - the margins, Home and the notebook."""
    by_month = await expected_payroll_by_month(company_id, scope, period, today)
    return sum(amount * period.month_share(year, month) for (year, month), amount in by_month.items())


# The usual margin is read off this many full months before the current one.
BREAK_EVEN_MONTHS = 3


async def break_even_for(company_id: Optional[str], scope: dict, current_user: User) -> dict:
    """What has to be sold this month for it to end at zero, and what that
    asks of today (services/break_even): the month's fixed costs - payroll,
    recurring expenses, depreciation - over the usual margin of the last
    full months. The same income and expenses as the profit on Home."""
    visibility = get_financial_visibility(current_user)
    today = today_local()
    month = Period.month_of(today)
    month_key = today.strftime("%Y-%m")
    company = await db.companies.find_one({"id": company_id}, PROFIT_COMPANY_FIELDS) if company_id else None
    modules = company_modules(company)
    off_book_visible = bool(visibility["off_book_expenses"])
    # The one profit's rule (period_profit): for a business registered for
    # VAT the VAT is no profit - the target stays in takings as rung up
    # (with VAT), so the VAT of the sales is a cost that follows them and
    # the purchases and recurring costs count without their VAT.
    vat_registered = company_vat_registered(company)

    async def month_figures(period: Period, through: date) -> dict:
        totals = await period_totals(company_id, scope, current_user.user_id, period)
        income, _ = period_income_expense(totals, visibility)
        recurring = await recurring_service.month_projection(
            db, company_id, scope, period.start.year, period.start.month, through, off_book_visible, vat_registered,
        )
        # What follows the sales: every invoice and expense that is not a
        # recurring one (payroll and depreciation are counted apart) - and,
        # registered for VAT, the VAT the sales carry.
        purchases = (
            totals["invoice_net"] + totals["fiscal_vat"] + totals.get("issued_invoice_vat", 0.0)
            if vat_registered else totals["invoice_total"]
        )
        variable = purchases + (totals["off_book_expenses"] if off_book_visible else 0) - recurring["paid_so_far"]
        return {
            "month": period.start.strftime("%Y-%m"), "income": income, "variable": max(variable, 0.0),
            "revenue_days": len(totals["revenue_days"]), "issued": float(totals.get("issued_invoice_total") or 0),
        }

    def says_enough(months: List[dict]) -> bool:
        income = sum(m["income"] for m in months)
        if income <= 0:
            return False
        mostly_invoices = sum(m["issued"] for m in months) > 0.5 * income
        return mostly_invoices or sum(m["revenue_days"] for m in months) >= break_even_service.MIN_REVENUE_DAYS

    past: List[dict] = []
    first = month.start
    for _ in range(BREAK_EVEN_MONTHS):
        first = (first - timedelta(days=1)).replace(day=1)
        period = Period.month_of(first)
        past.append(await month_figures(period, period.end))
    used = [m for m in past if m["income"] > 0]
    basis = "last_months"
    if not says_enough(used):
        # A business in its first months: the month so far, once it says enough.
        so_far = month.through(today) or month
        used = [await month_figures(so_far, today)]
        basis = "this_month"
    margin = break_even_service.usual_margin(used) if says_enough(used) else None
    if margin is None:
        return {
            "available": False, "reason": "not_enough_data", "month": month_key,
            "message": "Още няма достатъчно въведени приходи и разходи, за да се види обичайният марж.",
        }
    if margin <= 0.01:
        return {
            "available": False, "reason": "no_margin", "month": month_key,
            "message": "За последните месеци разходите за стока и материали са колкото приходите или повече - "
                       "при този марж няма точка на рентабилност.",
        }

    # The payroll for whoever keeps it - out of anyone else's fixed costs,
    # as out of their totals.
    show_payroll = bool(visibility.get("payroll", True))
    payroll = (
        await month_payroll(company_id, scope, today.year, today.month, expect=modules["payroll"])
        if show_payroll else {"recorded": 0.0, "expected": 0.0}
    )
    wages = await schedule_wages_for_period(company_id, current_user.user_id, month.through(today) or month) if show_payroll else 0.0
    depreciation = await get_depreciation_cost_for_period(company_id, current_user.user_id, month.start, month.end)
    recurring_now = await recurring_service.month_projection(
        db, company_id, scope, today.year, today.month, today, off_book_visible, vat_registered,
    )
    fixed = {
        "payroll": round(payroll["recorded"] + payroll["expected"] + wages, 2),
        "recurring": round(recurring_now["month_total"], 2),
        "depreciation": round(depreciation, 2),
    }
    fixed["total"] = round(sum(fixed.values()), 2)
    if fixed["total"] <= 0:
        return {
            "available": False, "reason": "no_fixed_costs", "month": month_key,
            "message": "Няма въведени постоянни разходи за месеца - добавете заплатите и периодичните разходи (наем, абонаменти).",
        }

    before_today = month.through(today - timedelta(days=1))
    income_before = 0.0
    if before_today:
        income_before, _ = period_income_expense(await period_totals(company_id, scope, current_user.user_id, before_today), visibility)
    income_today, _ = period_income_expense(
        await period_totals(company_id, scope, current_user.user_id, Period.day(today)), visibility,
    )
    closed_weekdays, exceptions_map = await get_closed_days_lookup(company_id)
    open_days = [
        day for day in (today + timedelta(days=n) for n in range((month.end - today).days + 1))
        if not is_date_closed(day.isoformat(), closed_weekdays, exceptions_map)
    ]
    return {
        "available": True, "month": month_key,
        "fixed_costs": fixed,
        # The salaries are hidden from this viewer: the fixed costs are without them.
        "payroll_left_out": not show_payroll and modules["payroll"],
        "margin_percent": round(margin * 100, 1),
        "margin_basis": {"kind": basis, "months": [m["month"] for m in used]},
        **break_even_service.work_out(fixed["total"], margin, income_before, income_today, len(open_days), today in open_days),
    }


# The till revenue a usual weekday brings: the last 8 weeks of it.
CASH_FLOW_REVENUE_WEEKS = 8
CASH_FLOW_MAX_DAYS = 90


def sees_cash_flow(current_user: User) -> bool:
    """The money ahead puts everything together (payroll, VAT, profit-level
    totals): for whoever sees the statistics and the profit."""
    visibility = get_financial_visibility(current_user)
    return bool(visibility.get("statistics") and visibility.get("profit"))


async def latest_cash_position(company_id: Optional[str]) -> Optional[dict]:
    if not company_id:
        return None
    rows = await db.cash_positions.find({"company_id": company_id}, {"_id": 0}).sort(
        [("date", -1), ("created_at", -1)]
    ).limit(1).to_list(1)
    return rows[0] if rows else None


async def _cash_flow_pay_day(company: Optional[dict], scope: dict) -> int:
    """The day salaries are paid: as the owner set it, else the usual day
    payroll was recorded on in the last half year, else the month's end."""
    chosen = ((company or {}).get("cash_flow") or {}).get("pay_day")
    if isinstance(chosen, int) and 1 <= chosen <= 31:
        return chosen
    since = datetime.now(timezone.utc) - timedelta(days=183)
    recorded = await db.payroll_entries.find({**scope, "created_at": {"$gte": since}}, {"_id": 0, "created_at": 1}).to_list(ALL_ROWS)
    days_of_month = [day.day for row in recorded if (day := business_day(row.get("created_at"))) is not None]
    return cash_flow_service.usual_pay_day(days_of_month) or 31


async def dated_money(
    company_id: Optional[str], scope: dict, current_user: User, company: Optional[dict],
    today: date, end: date, kinds: set, pay_day: Optional[int] = None, from_day: Optional[date] = None,
) -> List["cash_flow_service.DatedMoney"]:
    """What money is due when, each thing once - the one count the cash flow
    projects and the calendar shows, of the kinds asked for (the caller
    decides what its viewer may see): every debt of a customer and every
    supplier invoice still unpaid, with its due date or none; from today to
    `end` the invoices that repeat, not issued yet, the recurring expenses
    still to pay, the month's payroll on its pay day, the personal
    notebook's coming payments and the VAT by the 14th - from `from_day`
    on, when the days before it are not wanted (a month far ahead)."""
    Money = cash_flow_service.DatedMoney
    found: List[cash_flow_service.DatedMoney] = []
    visibility = get_financial_visibility(current_user)
    since = max(today, from_day) if from_day else today
    months = sorted({((since + timedelta(days=i)).year, (since + timedelta(days=i)).month) for i in range((end - since).days + 1)})

    if cash_flow_service.RECEIVABLE in kinds:
        receivables = await db.receivables.find(
            {**scope, "is_paid": False}, {**RECEIVABLE_BALANCE_FIELDS, "id": 1, "customer_name": 1},
        ).to_list(ALL_ROWS)
        for receivable in receivables:
            left = receivable_left(receivable)
            if left > 0:
                found.append(Money(cash_flow_service.RECEIVABLE, business_day(receivable.get("due_date")), left,
                                   receivable.get("customer_name") or "Клиент", receivable.get("id")))

    # Invoices that repeat, not issued yet for their month: their money by
    # the due date they will have. One issued is a debt above - never both.
    if cash_flow_service.SUBSCRIPTION in kinds:
        from routers.recurring_invoices import expected_receipts
        for day, amount, label in await expected_receipts(company_id, scope, today, end):
            found.append(Money(cash_flow_service.SUBSCRIPTION, day, amount, label))

    if cash_flow_service.INVOICE in kinds:
        unpaid, _, _ = await split_overdue_invoices(scope)
        for invoice in unpaid:
            left = invoice_left(invoice)
            if left > 0:
                due = business_day(invoice["payment_due_date"]) if isinstance(invoice.get("payment_due_date"), datetime) else None
                found.append(Money(cash_flow_service.INVOICE, due, -left, invoice.get("supplier") or "Доставчик", invoice.get("id")))

    # Recurring expenses still to pay in the months ahead (an invoice that
    # already came for one is the invoice above, not this).
    items = await recurring_service.active_items(db, company_id) if cash_flow_service.RECURRING in kinds else []
    for year, month in months if items else []:
        records = await recurring_service.load_month_records(db, scope, [item["id"] for item in items], year, month)
        occurrences = recurring_service.resolve_month(items, year, month, records)
        for item in items:
            occurrence = occurrences.get(item["id"])
            if not occurrence or occurrence["state"] not in recurring_service.UNPAID_STATES:
                continue
            if recurring_service.item_kind(item) != recurring_service.INVOICE and not visibility.get("off_book_expenses"):
                continue
            due = business_day(occurrence["due_date"])
            if due is not None:
                found.append(Money(cash_flow_service.RECURRING, due, -float(occurrence["expected_amount"]),
                                   str(item.get("description") or "Периодичен разход").strip(), item.get("id")))

    # The month's payroll on its pay day, for a month with none recorded yet
    # (a recorded one is not expected again).
    if cash_flow_service.PAYROLL in kinds:
        day_of_pay = pay_day or await _cash_flow_pay_day(company, scope)
        for year, month in months:
            day = date(year, month, min(day_of_pay, days_in_month(year, month)))
            if not (today <= day <= end):
                continue
            still_expected = (await month_payroll(company_id, scope, year, month))["expected"]
            if still_expected > 0:
                found.append(Money(cash_flow_service.PAYROLL, day, -still_expected, "Заплати и осигуровки"))

    # Company money spent personally, coming due (the personal notebook).
    if cash_flow_service.PERSONAL in kinds and company_id:
        coming = await db.personal_wallet_entries.find(
            {
                "company_id": company_id, "is_recurring": True,
                "next_due_date": {"$gte": today.isoformat(), "$lte": end.isoformat()},
                "$or": [{"recurring_until": None}, {"recurring_until": {"$gte": today.isoformat()}}],
            },
            {"_id": 0, "id": 1, "description": 1, "amount": 1, "next_due_date": 1},
        ).to_list(ALL_ROWS)
        for entry in coming:
            due = business_day(entry.get("next_due_date"))
            if due is not None and float(entry.get("amount") or 0) > 0:
                found.append(Money(cash_flow_service.PERSONAL, due, -float(entry["amount"]),
                                   str(entry.get("description") or "Лично плащане").strip(), entry.get("id")))

    # VAT for a month is paid by the 14th of the next one.
    if cash_flow_service.VAT in kinds and company_vat_registered(company):
        for year, month in months:
            day = date(year, month, 14)
            if not (today <= day <= end):
                continue
            prev_year, prev_month = (year, month - 1) if month > 1 else (year - 1, 12)
            totals = await period_totals(company_id, scope, current_user.user_id, counted_period(Period.month(prev_year, prev_month)))
            vat = round(vat_due_of(totals), 2)
            if vat > 0:
                so_far = " (досега)" if Period.month(prev_year, prev_month).contains(today) else ""
                found.append(Money(cash_flow_service.VAT, day, -vat, f"ДДС за {_MONTHS_BG_GENITIVE[prev_month - 1]}{so_far}"))
    return found


async def cash_flow_projection(company_id: Optional[str], scope: dict, current_user: User, days: int = 30) -> dict:
    """Will the money last? The days ahead from the money the business has
    now (services/cash_flow), each thing counted once: what customers owe by
    its due date and the usual till revenue; the supplier invoices by their
    due date (an overdue one today), the recurring expenses still to pay,
    the month's payroll on its pay day and the VAT by the 14th."""
    days = max(7, min(int(days or 30), CASH_FLOW_MAX_DAYS))
    today = today_local()
    end = today + timedelta(days=days - 1)
    visibility = get_financial_visibility(current_user)
    company = await db.companies.find_one({"id": company_id}, {"_id": 0}) if company_id else None
    modules = company_modules(company)
    events: List[cash_flow_service.CashEvent] = []
    notes: List[str] = []

    # What is due when (dated_money - the calendar shows the same): what
    # customers owe by its due date, an overdue debt being money that may
    # come - shown apart, never counted as coming; the supplier invoices by
    # their due date, an overdue one (or one without a date) to pay now; the
    # invoices that repeat, the recurring expenses, the month's payroll on its
    # pay day, the personal notebook's coming payments and the VAT by the 14th.
    overdue_receivables = 0.0
    no_due_receivables = 0.0
    kinds = {cash_flow_service.RECEIVABLE, cash_flow_service.INVOICE, cash_flow_service.RECURRING, cash_flow_service.VAT}
    if modules["billing"]:
        kinds.add(cash_flow_service.SUBSCRIPTION)
    # Only for whoever keeps the payroll: the salaries are theirs to see.
    pay_day = await _cash_flow_pay_day(company, scope)
    if modules["payroll"] and not visibility.get("payroll", True):
        notes.append("Без заплатите - скрити са за вашия достъп.")
    if modules["payroll"] and visibility.get("payroll", True):
        kinds.add(cash_flow_service.PAYROLL)
    # Company money spent personally leaves the business's money all the
    # same - for its viewers only.
    if visibility.get("personal_wallet") and company_id:
        kinds.add(cash_flow_service.PERSONAL)
    for money in await dated_money(company_id, scope, current_user, company, today, end, kinds, pay_day):
        if money.kind == cash_flow_service.RECEIVABLE:
            if money.due is None:
                no_due_receivables += money.amount
            elif money.due < today:
                overdue_receivables += money.amount
            else:
                events.append(cash_flow_service.CashEvent(money.due, money.amount, money.kind, money.label))
        elif money.kind == cash_flow_service.INVOICE:
            events.append(cash_flow_service.CashEvent(
                money.due or today, money.amount, money.kind, money.label, overdue=money.due is not None and money.due < today,
            ))
        elif money.due is not None:
            events.append(cash_flow_service.CashEvent(
                money.due, money.amount, money.kind, money.label,
                overdue=money.kind == cash_flow_service.RECURRING and money.due < today,
            ))

    # The usual till revenue of each weekday, on the days the business works.
    weekday_revenue: Dict[int, float] = {}
    revenue_from = today
    if modules["till"]:
        since = (today - timedelta(weeks=CASH_FLOW_REVENUE_WEEKS)).isoformat()
        rows = await db.daily_revenue.find(
            {**scope, "date": {"$gte": since, "$lt": today.isoformat()}}, {"_id": 0, "date": 1, "fiscal_revenue": 1},
        ).to_list(ALL_ROWS)
        weekday_revenue = cash_flow_service.weekday_averages(rows)
        if not weekday_revenue and rows:
            notes.append("Още няма достатъчно дни с оборот за обичайния оборот - въведете още няколко.")
    closed_weekdays, exceptions_map = await get_closed_days_lookup(company_id)

    position = await latest_cash_position(company_id)
    start_balance = float(position["cash"] or 0) + float(position["bank"] or 0) if position else 0.0
    if position:
        position_day = business_day(position.get("date")) or today
        # Entered today: today's money so far is in it - the usual revenue starts tomorrow.
        if position_day >= today or await db.daily_revenue.find_one({**scope, "date": today.isoformat()}, {"_id": 1}):
            revenue_from = today + timedelta(days=1)
        age = (today - position_day).days
        if age > 7:
            notes.append(f"Наличността е от {position_day.strftime('%d.%m')} - обновете я за по-точна прогноза.")
    else:
        notes.append("Въведете колко пари имате сега (в брой и в банка) - прогнозата тръгва от тях.")
    if modules["billing"]:
        notes.append("Бъдещи фактури към клиенти не са в прогнозата (освен повтарящите се) - само вземанията, които вече са записани.")

    result = cash_flow_service.project(
        start_balance, today, days, events, weekday_revenue,
        lambda day: is_date_closed(day.isoformat(), closed_weekdays, exceptions_map), revenue_from,
    )
    result.update({
        "position": {
            "cash": round(float(position["cash"] or 0), 2), "bank": round(float(position["bank"] or 0), 2),
            "date": position.get("date"), "age_days": (today - (business_day(position.get("date")) or today)).days,
        } if position else None,
        "overdue_receivables": round(overdue_receivables, 2),
        "receivables_without_due_date": round(no_due_receivables, 2),
        "usual_revenue_by_weekday": {str(k): round(v, 2) for k, v in sorted(weekday_revenue.items())},
        "pay_day": pay_day,
        "notes": notes,
    })
    return result


# The names the cash flow gives a payment with none of its own, in English.
_CASH_LABELS_EN = {
    "Доставчик": "Supplier", "Клиент": "Customer", "Периодичен разход": "Recurring expense",
    "Лично плащане": "Personal payment", "Заплати и осигуровки": "Salaries and insurance",
}


def _cash_event_label(event: dict) -> str:
    """A payment's name in a signal: its own (a supplier, a description), or
    the cash flow's word for it in the viewer's language."""
    label = str(event.get("label") or "")
    if not signals_in_english():
        return label
    if event.get("kind") == cash_flow_service.VAT:
        return "VAT"
    return _CASH_LABELS_EN.get(label, label)


async def _signal_cash_flow(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Will the money last the next 30 days? Weeks before it runs short:
    the day it goes below zero, how low, and the biggest payments before it.
    Only once the owner said how much money there is."""
    if not sees_cash_flow(current_user) or not await latest_cash_position(company_id):
        return None
    flow = await cash_flow_projection(company_id, scope, current_user, 30)
    if not flow["first_negative"]:
        return None
    first = date.fromisoformat(flow["first_negative"])
    lowest = flow["lowest"]
    biggest = sorted(
        (e for e in flow["events"] if e["amount"] < 0 and e["date"] <= flow["lowest"]["date"]), key=lambda e: e["amount"],
    )[:2]
    before = ", ".join(f"{_cash_event_label(e)} {tr_eur(abs(e['amount']))}" for e in biggest)
    days_left = (first - today_local()).days
    lowest_day = date.fromisoformat(lowest['date']).strftime('%d.%m')
    detail = tr(
        f"Около {first.strftime('%d.%m')} парите може да не стигнат: най-ниско {tr_eur(lowest['balance'])} на {lowest_day}."
        + (f" Най-големите плащания дотогава: {before}." if before else ""),
        f"Around {first.strftime('%d.%m')} the money may run short: lowest {tr_eur(lowest['balance'])} on {lowest_day}."
        + (f" The biggest payments before then: {before}." if before else ""),
    )
    return {
        "key": "cash_flow", "severity": "critical" if days_left <= 7 else "warning",
        "priority": 88 if days_left <= 7 else 70, "title": tr("Паричен поток", "Cash flow"), "detail": detail,
        "route": "/cash-flow", "fingerprint": f"cash_flow|{flow['first_negative']}",
    }


async def _signal_accountant_pack(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Last month's documents for the accountant (routers/accountant_pack)."""
    from routers.accountant_pack import accountant_pack_signal
    return await accountant_pack_signal(company_id, scope, current_user)


async def _signal_payment_reminders(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Reminders to customers due now (routers/payment_reminders)."""
    from routers.payment_reminders import payment_reminders_signal
    return await payment_reminders_signal(company_id, scope, current_user)


async def _signal_financial_health(company_id, scope, current_user, visibility) -> Optional[dict]:
    """The books' health checks with something to fix (routers/financial_health)."""
    from routers.financial_health import financial_health_signal
    return await financial_health_signal(company_id, scope, current_user, visibility)


async def _signal_deadlines(company_id, scope, current_user, visibility) -> Optional[dict]:
    """The owner's own deadlines, past or near (routers/deadlines)."""
    from routers.deadlines import deadlines_signal
    return await deadlines_signal(company_id, scope, current_user)


async def _signal_margins(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Selling prices whose margin fell as purchases got dearer (routers/price_list)."""
    from routers.price_list import margins_signal
    return await margins_signal(company_id, scope, current_user)


async def _signal_recurring_invoices(company_id, scope, current_user, visibility) -> Optional[dict]:
    """This month's repeating invoices ready to issue (routers/recurring_invoices)."""
    from routers.recurring_invoices import recurring_invoices_signal
    return await recurring_invoices_signal(company_id, scope, current_user)


async def _signal_scan_credits(company_id, scope, current_user, visibility) -> Optional[dict]:
    if "manage_invoices" not in set(current_user.permissions or []):
        return None
    forecast = await scan_credit_service.get_depletion_forecast(current_user.company_id, current_user.user_id)
    if forecast["insufficient_data"] or forecast["days_remaining"] is None:
        return None
    days = forecast["days_remaining"]
    if days > 7:
        return None
    severity = "critical" if days <= 1 else "warning"
    priority = 92 if days <= 1 else (75 if days <= 3 else 55)
    body = (
        tr("Кредитите ви за сканиране вече са на привършване.", "Your scan credits are about to run out.") if days <= 0 else
        tr(f"При текущия темп кредитите ви за сканиране ще свършат за около {days} {'ден' if days == 1 else 'дни'}.",
           f"At the current pace your scan credits run out in about {days} {'day' if days == 1 else 'days'}.")
    )
    return {"key": "scan_credits", "severity": severity, "priority": priority,
            "title": tr("Кредитите за сканиране свършват", "Scan credits are running out"), "detail": body, "route": "/scan-credits"}

async def _signal_budget(company_id, scope, current_user, visibility) -> Optional[dict]:
    if not company_id or "manage_budget" not in set(current_user.permissions or []):
        return None
    status = await compute_budget_status(company_id, today_local().strftime("%Y-%m"), visibility)
    if not status:
        return None
    if status["is_exceeded"]:
        return {
            "key": "budget", "severity": "critical", "priority": 88,
            "title": tr("Бюджетът е надхвърлен", "Budget exceeded"),
            "detail": tr(f"Разходите вече са {tr_eur(status['total_spent'])} при лимит {tr_eur(status['expense_limit'])}.",
                         f"Expenses are already {tr_eur(status['total_spent'])} against a limit of {tr_eur(status['expense_limit'])}."),
            "route": "/budget",
        }
    if status["is_alert"]:
        return {
            "key": "budget", "severity": "warning", "priority": 65,
            "title": tr("Приближавате бюджетния лимит", "Nearing the budget limit"),
            "detail": tr(f"Разходите са на {status['percent_used']:.0f}% от лимита от {tr_eur(status['expense_limit'])}.",
                         f"Expenses are at {status['percent_used']:.0f}% of the {tr_eur(status['expense_limit'])} limit."),
            "route": "/budget",
        }
    return None

def _eur(value: float) -> str:
    return fmt_amount(value)


async def _signal_price_alerts(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Unread price alerts, weighed by money: the total monthly cost of the
    price rises (change x usual monthly quantity), not how many alerts
    there are - a 280 EUR/month rise on pitas must outrank a 2 EUR/month
    one on detergent, which the old per-alert count ranked equally.
    Suspected pack misreads are questions about the data and are named
    separately, never counted as price rises."""
    if "view_statistics" not in set(current_user.permissions or []):
        return None
    unread = await db.price_alerts.find(
        {**scope, "status": "unread"},
        {"_id": 0, "id": 1, "item_name": 1, "supplier": 1, "kind": 1, "monthly_impact": 1, "change_percent": 1,
         "old_price": 1, "new_price": 1, "pack_multiple": 1, "invoice_number": 1},
    ).to_list(500)
    if not unread:
        return None
    # Done = these alerts seen; a new one brings the signal back.
    fingerprint = ",".join(sorted(str(a.get("id")) for a in unread))
    packs = [a for a in unread if a.get("kind") == "pack_suspect"]
    changes = [a for a in unread if a.get("kind") != "pack_suspect"]
    rises = sorted(
        (a for a in changes if (a.get("monthly_impact") or 0) > 0),
        key=lambda a: a["monthly_impact"], reverse=True,
    )
    monthly_total = sum(a["monthly_impact"] for a in rises)

    pack_note = ""
    if packs:
        p = packs[0]
        pack_note = tr(
            f"\"{p['item_name']}\" във фактура {p.get('invoice_number', '')}: цената е точно "
            f"{p.get('pack_multiple')}× обичайната - стек ли е?",
            f"\"{p['item_name']}\" on invoice {p.get('invoice_number', '')}: the price is exactly "
            f"{p.get('pack_multiple')}× the usual - is it a pack?",
        )
        if len(packs) > 1:
            pack_note += tr(f" (+{len(packs) - 1} още за проверка)", f" (+{len(packs) - 1} more to check)")

    if rises:
        top = rises[0]
        others = len(changes) - 1
        change = f"{tr_amount(top['old_price'])} → {tr_eur(top['new_price'])} ({top['change_percent']:+.0f}%)"
        detail = tr(
            f"\"{top['item_name']}\" при {top['supplier']}: {change}, ≈ {tr_amount(top['monthly_impact'])} € на месец.",
            f"\"{top['item_name']}\" from {top['supplier']}: {change}, ≈ {tr_amount(top['monthly_impact'])} € a month.",
        )
        if others > 0:
            detail += tr(f" Още {others} промени.", f" {others} more {'change' if others == 1 else 'changes'}.")
        if pack_note:
            detail += tr(f" Проверете и: {pack_note}", f" Also check: {pack_note}")
        return {
            "key": "price_alerts", "severity": "warning" if monthly_total >= 100 else "info",
            "priority": min(75, round(45 + min(30, monthly_total / 20))),
            "title": tr(f"Доставките поскъпват с ≈ {tr_amount(monthly_total)} € на месец",
                        f"Supplies cost ≈ {tr_amount(monthly_total)} € a month more"),
            "detail": detail,
            "route": STATS_ITEMS_ROUTE,
            "fingerprint": fingerprint,
        }
    if packs:
        return {
            "key": "price_alerts", "severity": "info", "priority": 48,
            "title": tr("Провери опаковка във фактура", "Check a pack on an invoice"),
            "detail": pack_note[0].upper() + pack_note[1:] if pack_note else "",
            "route": STATS_ITEMS_ROUTE,
            "fingerprint": fingerprint,
        }
    # Only falls or alerts from before money impact was measured
    return {
        "key": "price_alerts", "severity": "info", "priority": 40,
        "title": tr("Промени в цените на доставчици", "Supplier price changes"),
        "detail": tr(f"{len(changes)} непрочетени известия за промяна в цените.",
                     f"{tr_count(len(changes), '', '', 'unread price change alert', 'unread price change alerts')}."),
        "route": STATS_ITEMS_ROUTE,
        "fingerprint": fingerprint,
    }

async def _signal_reorder(company_id, scope, current_user, visibility) -> List[dict]:
    """Up to two signals from one cadence computation: "time to reorder"
    for the most significant overdue item, and - for an item not bought
    for more than 4 of its own cycles - the question "do you still buy
    it?", whose answer either stops reminders for it until it is bought
    again or keeps quiet until the next purchase."""
    if not company_id or "view_statistics" not in set(current_user.permissions or []):
        return []
    nudges, stale = await reorder_overview(company_id)
    signals = []
    if stale:
        item = stale[0]
        signals.append({
            "key": "reorder_stale", "severity": "info", "priority": 30,
            "title": tr(f"Още ли купувате \"{item['item_name']}\"?", f"Do you still buy \"{item['item_name']}\"?"),
            "detail": tr(
                f"Поръчваше го на всеки {item['median_days_between']} дни, а последната покупка беше "
                f"преди {item['days_since_last']} дни. Ако вече не го купувате, спирам напомнянията за него.",
                f"You ordered it every {item['median_days_between']} days, and the last purchase was "
                f"{item['days_since_last']} days ago. If you no longer buy it, I'll stop the reminders for it.",
            ),
            "route": STATS_ITEMS_ROUTE,
            "fingerprint": f"{item['item_key']}|{item['last_purchase_date']}",
            "actions": ["still_buying", "discontinue"],
            "item_key": item["item_key"],
        })
    if not nudges:
        return signals
    # reorder_overview already ranks by business impact (how overdue
    # relative to its own cadence, weighted by what reordering it is
    # usually worth) - nudges[0] is the single most worth surfacing, not
    # just whichever item happens to have the largest raw day gap.
    top = nudges[0]
    overdue_ratio = top["days_since_last"] / top["median_days_between"] if top["median_days_between"] else 1.5
    # Kept well below every financial-risk signal's priority range
    # (scan_credits/budget/unpaid go up to 90+) - this is a soft,
    # pattern-based suggestion, never urgent enough to rank above an
    # actual money problem, however overdue the pattern looks.
    priority = min(50, round(30 + (overdue_ratio - 1.5) * 10))
    value_note = (tr(f" (обичайно за ~{tr_eur(top['avg_order_value'])})", f" (usually ~{tr_eur(top['avg_order_value'])})")
                  if top.get("avg_order_value") else "")
    # Recommended quantity turns this from a bare "it's been a while" nudge
    # into something actionable - get_reorder_recommendations' same
    # trend-adjusted suggestion (see _compute_recurring_item_cadences),
    # just for the single most-worth-surfacing item here.
    quantity_note = (
        tr(f" Препоръчано количество: ~{top['recommended_quantity']} {top['unit'].rstrip('.')}.",
           f" Suggested quantity: ~{top['recommended_quantity']} {top['unit'].rstrip('.')}.")
        if top.get("recommended_quantity") else ""
    )
    signals.append({
        "key": "reorder", "severity": "info", "priority": priority,
        "title": tr("Време е за нова поръчка", "Time to reorder"),
        "detail": tr(
            f"\"{top['item_name']}\" обикновено се поръчва на всеки {top['median_days_between']} дни{value_note} - вече мина {top['days_since_last']}.{quantity_note}",
            f"\"{top['item_name']}\" is usually ordered every {top['median_days_between']} days{value_note} - it has been {top['days_since_last']}.{quantity_note}",
        ),
        "route": STATS_ITEMS_ROUTE,
        # Done = until it is bought again (the day count in the text
        # changes daily, so the text itself can't identify it)
        "fingerprint": f"{top['item_key']}|{top['last_purchase_date']}",
    })
    return signals

# A heads-up before a month that last year was far from the company's
# usual month, shown from this day of the month before - only when the
# company's own history shows its months follow last year's (see
# forecast_service._year_back_analysis), never from assumptions about a
# trade or a season.
YEAR_BACK_NOTICE_FROM_DAY = 15
YEAR_BACK_NOTICE_MIN_DEVIATION = 0.25
# Below / above last year's same months by this much is worth a warning
# (the yearly-rhythm counterpart of the trend warning).
YEAR_BACK_WARNING_PERCENT = 15


def _forecast_trend_signal(revenue_forecast: dict, expense_forecast: dict) -> Optional[dict]:
    """Revenue falling or expenses rising. For a company whose months
    follow last year's, measured against the same months last year - a
    turn its yearly rhythm explains is not a fall or a rise."""
    month = f"{now_local():%Y-%m}"
    if revenue_forecast.get("method") == "year_back":
        vs_last_year = revenue_forecast.get("vs_last_year_percent")
        if vs_last_year is not None and vs_last_year <= -YEAR_BACK_WARNING_PERCENT:
            return {
                "key": "forecast_revenue", "severity": "warning", "priority": 60,
                "title": tr("Оборотът е под миналогодишния", "Revenue is below last year's"),
                "detail": tr(f"През последните месеци оборотът ви е с около {abs(vs_last_year):.0f}% по-нисък от същите месеци миналата година.",
                             f"In recent months your revenue has been about {abs(vs_last_year):.0f}% lower than in the same months last year."),
                "route": STATS_OVERVIEW_ROUTE,
                "fingerprint": f"below_last_year|{month}",
            }
    elif (
        revenue_forecast["trend"] == "decreasing"
        and revenue_forecast["confidence"] >= 0.5
        and abs(revenue_forecast["trend_percent"]) >= 15
    ):
        return {
            "key": "forecast_revenue", "severity": "warning", "priority": 60,
            "title": tr("Оборотът показва низходяща тенденция", "Revenue is trending down"),
            "detail": tr(f"Оборотът ви намалява с около {abs(revenue_forecast['trend_percent']):.0f}% спрямо предходния период.",
                         f"Your revenue is down about {abs(revenue_forecast['trend_percent']):.0f}% on the previous period."),
            "route": STATS_OVERVIEW_ROUTE,
            "fingerprint": f"decreasing|{month}",
        }
    if expense_forecast.get("method") == "year_back":
        vs_last_year = expense_forecast.get("vs_last_year_percent")
        if vs_last_year is not None and vs_last_year >= YEAR_BACK_WARNING_PERCENT:
            return {
                "key": "forecast_expense", "severity": "warning", "priority": 58,
                "title": tr("Разходите са над миналогодишните", "Expenses are above last year's"),
                "detail": tr(f"През последните месеци разходите ви са с около {vs_last_year:.0f}% по-високи от същите месеци миналата година.",
                             f"In recent months your expenses have been about {vs_last_year:.0f}% higher than in the same months last year."),
                "route": STATS_OVERVIEW_ROUTE,
                "fingerprint": f"above_last_year|{month}",
            }
    elif (
        expense_forecast["trend"] == "increasing"
        and expense_forecast["confidence"] >= 0.5
        and abs(expense_forecast["trend_percent"]) >= 15
    ):
        return {
            "key": "forecast_expense", "severity": "warning", "priority": 58,
            "title": tr("Разходите показват възходяща тенденция", "Expenses are trending up"),
            "detail": tr(f"Разходите ви нарастват с около {abs(expense_forecast['trend_percent']):.0f}% спрямо предходния период.",
                         f"Your expenses are up about {abs(expense_forecast['trend_percent']):.0f}% on the previous period."),
            "route": STATS_OVERVIEW_ROUTE,
            "fingerprint": f"increasing|{month}",
        }
    return None


def _year_back_notice(kind: str, forecast: dict) -> Optional[dict]:
    """Next month, read from last year: a heads-up when last year's same
    month was far above (or, for revenue, below) the company's average
    month - with the forecast for it, so it can be planned for."""
    next_month = (forecast.get("forecast") or [None])[0]
    year_back = forecast.get("year_back") or {}
    if not next_month or next_month.get("basis") != "year_back":
        return None
    last_year, average = next_month.get("same_month_last_year"), year_back.get("last_12_months_average")
    if last_year is None or not average:
        return None
    deviation = last_year / average - 1
    if abs(deviation) < YEAR_BACK_NOTICE_MIN_DEVIATION or (kind == "expense" and deviation < 0):
        return None
    month_index = int(next_month["month"][5:7]) - 1
    month_name = tr(_MONTHS_BG_GENITIVE[month_index], _MONTHS_EN[month_index])
    percent = round(abs(deviation) * 100)
    forecast_text = tr(f"Прогнозата за {month_name}: около {tr_amount(next_month['predicted_amount'])} €.",
                       f"The forecast for {month_name}: about {tr_amount(next_month['predicted_amount'])} €.")
    if kind == "revenue" and deviation > 0:
        title = tr("Предстои по-силен месец", "A stronger month is coming")
        detail = tr(f"Миналата година през {month_name} оборотът беше с {percent}% над средния ви месец. "
                    f"{forecast_text} Планирайте навреме покупките и работата.",
                    f"Last year in {month_name} revenue was {percent}% above your average month. "
                    f"{forecast_text} Plan purchases and work in time.")
    elif kind == "revenue":
        title = tr("Предстои по-слаб месец", "A weaker month is coming")
        detail = tr(f"Миналата година през {month_name} оборотът беше с {percent}% под средния ви месец. "
                    f"{forecast_text} Планирайте навреме плащанията и паричния поток.",
                    f"Last year in {month_name} revenue was {percent}% below your average month. "
                    f"{forecast_text} Plan payments and cash flow in time.")
    else:
        title = tr("Предстои месец с повече разходи", "A month with more expenses is coming")
        detail = tr(f"Миналата година през {month_name} разходите бяха с {percent}% над средния ви месец. "
                    f"{forecast_text} Проверете навреме какво предстои за плащане.",
                    f"Last year in {month_name} expenses were {percent}% above your average month. "
                    f"{forecast_text} Check in time what is coming up to pay.")
    return {
        "key": f"year_back_{kind}", "severity": "info", "priority": 42 if kind == "revenue" else 40,
        "title": title, "detail": detail, "route": STATS_OVERVIEW_ROUTE,
        "fingerprint": next_month["month"],
    }


async def _signal_forecast(company_id, scope, current_user, visibility) -> List[dict]:
    if not company_id or "view_statistics" not in set(current_user.permissions or []):
        return []
    # Each viewer's forecast leaves out what they may not see, the same as
    # the forecast card's own endpoints.
    revenue_forecast = await forecast_service.get_revenue_forecast(
        company_id, months_ahead=1, include_pocket_money=visibility["pocket_money"]
    )
    expense_forecast = await forecast_service.get_expense_forecast(
        company_id, months_ahead=1, include_off_book_expenses=visibility["off_book_expenses"],
        include_payroll=visibility.get("payroll", True),
    )
    signals: List[dict] = []
    trend_signal = _forecast_trend_signal(revenue_forecast, expense_forecast)
    if trend_signal:
        signals.append(trend_signal)
    if today_local().day >= YEAR_BACK_NOTICE_FROM_DAY:
        for kind, forecast in (("revenue", revenue_forecast), ("expense", expense_forecast)):
            notice = _year_back_notice(kind, forecast)
            if notice:
                signals.append(notice)
    return signals

async def _signal_schedule_unpaid(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Work Schedule's hours*rate estimate for this month, minus whatever's
    already been marked paid via schedule payments - the schedule-side
    mirror of _signal_unpaid_invoices, so a mounting pile of unpaid hourly
    pay shows up here the same way an unpaid supplier invoice does, instead
    of only being visible to someone who happens to open Pay-run."""
    if not company_id or "manage_payroll" not in set(current_user.permissions or []):
        return None
    # Deferred import: routers/schedule.py itself does `from server import
    # *`, so importing it at server.py's own module level would cycle -
    # safe here because every router is already fully loaded by the time
    # any request (and so this function) actually runs.
    from routers.schedule import _resolve_occurrences, payable_totals
    month_start, month_end = _month_bounds(now_local())
    shifts = await db.work_shifts.find({"company_id": company_id}, {"_id": 0}).to_list(5000)
    if not shifts:
        return None
    occurrences = await _resolve_occurrences(shifts, company_id, month_start, month_end)
    _, total_pay, _ = payable_totals(occurrences)
    if total_pay <= 0:
        return None
    payments = await db.schedule_payments.find(
        {"company_id": company_id, "period_start": {"$lte": month_end}, "period_end": {"$gte": month_start}},
        {"_id": 0, "amount": 1},
    ).to_list(1000)
    unpaid = round(total_pay - sum(p.get("amount", 0) for p in payments), 2)
    if unpaid <= 0:
        return None
    return {
        "key": "schedule_unpaid", "severity": "info", "priority": 38,
        "title": tr("Неплатени часове по график", "Unpaid scheduled hours"),
        "detail": tr(f"Екипът е отработил часове на стойност {tr_eur(unpaid)} този месец, които още не са маркирани като платени.",
                     f"The team has worked hours worth {tr_eur(unpaid)} this month that are not marked as paid yet."),
        "route": "/pay-run",
    }

async def _signal_schedule_changes(company_id, scope, current_user, visibility) -> Optional[dict]:
    """A change to one's own shifts not seen yet - for the person whose
    shifts they are, whatever their rights: the newest change, how many
    more, and the schedule on its week (routers/schedule _tell_person)."""
    if not company_id:
        return None
    from services import schedule_notices
    unseen = await db.schedule_notices.find(
        {"company_id": company_id, "user_id": current_user.user_id, "seen_at": None}, {"_id": 0},
    ).sort("created_at", -1).to_list(50)
    if not unseen:
        return None
    latest = unseen[0]
    detail = schedule_notices.text(latest, signals_in_english(), current_user.time_format == "12h")
    more = len(unseen) - 1
    if more:
        # Shift changes are "промени"; with one's pay among them, "съобщения".
        if any(schedule_notices.about_pay(n) for n in unseen[1:]):
            detail += tr(f" И още {more} {'съобщение' if more == 1 else 'съобщения'}.", f" And {more} more.")
        else:
            detail += tr(f" И още {more} {'промяна' if more == 1 else 'промени'}.", f" And {more} more.")
    if all(schedule_notices.about_pay(n) for n in unseen):
        title = tr("Заплащане", "Pay")
    elif any(schedule_notices.about_pay(n) for n in unseen):
        title = tr("Ново в графика Ви", "New in your schedule")
    else:
        title = tr("Графикът Ви е променен", "Your schedule has changed")
    return {
        "key": "schedule_changes", "severity": "warning", "priority": 75,
        "title": title,
        "detail": detail,
        "route": schedule_notices.route(latest),
        # Hidden once done with, until another change comes.
        "fingerprint": ",".join(sorted(n["id"] for n in unseen)),
    }

async def _signal_team_on_leave(company_id, scope, current_user, visibility) -> Optional[dict]:
    """A quiet, low-priority reminder of who's away today - cheap context
    for a manager about to plan shifts or wonder why someone's not around,
    not an alert about anything going wrong."""
    if not company_id or "manage_budget" not in set(current_user.permissions or []):
        return None
    today = today_local().isoformat()
    entries = await db.employee_leave.find(
        {"company_id": company_id, "start_date": {"$lte": today}, "end_date": {"$gte": today}},
        {"_id": 0, "employee_name": 1, "leave_type": 1},
    ).to_list(100)
    if not entries:
        return None
    sick = [e.get("leave_type") == LeaveType.SICK.value for e in entries]
    names = ", ".join(e["employee_name"] for e in entries[:3])
    more = tr_and_more(len(entries) - 3)
    one = len(entries) == 1
    if all(sick):
        verb = tr("е в болничен", "is on sick leave") if one else tr("са в болничен", "are on sick leave")
    elif any(sick):
        # Some on leave, some on sick leave: each sick one is marked.
        sick_mark = tr(" (болничен)", " (sick leave)")
        names = ", ".join(f"{e['employee_name']}{sick_mark}" if is_sick else e["employee_name"] for e, is_sick in zip(entries[:3], sick))
        verb = tr("отсъстват", "are away")
    else:
        verb = tr("е в отпуск", "is on leave") if one else tr("са в отпуск", "are on leave")
    return {
        "key": "team_on_leave", "severity": "info", "priority": 25,
        "title": tr("Екипът днес", "The team today"),
        "detail": tr(f"{names}{more} {verb} днес.", f"{names}{more} {verb} today."),
        "route": "/work-schedule",
    }

async def _signal_personal_wallet(company_id, scope, current_user, visibility) -> Optional[dict]:
    """personal-wallet spending already computes its own status/advice
    (generate_wallet_advice above) for the dashboard teaser, but that
    never reached this ranked list - a "danger" personal-spending status
    was invisible everywhere _signal_budget's business-side equivalent is
    visible. Reuses get_personal_wallet_summary's own computation rather
    than re-deriving it."""
    if not company_id or "view_personal_wallet" not in set(current_user.permissions or []):
        return None
    # Deferred import - see _signal_schedule_unpaid's comment above.
    from routers.roi_wallet import get_personal_wallet_summary
    summary = await get_personal_wallet_summary(current_user=current_user)
    if summary["status"] == "ok" or not summary.get("advice"):
        return None
    severity = "critical" if summary["status"] == "danger" else "warning"
    return {
        "key": "personal_wallet", "severity": severity, "priority": 80 if severity == "critical" else 55,
        "title": (tr("Личните тегления надхвърлят безопасния лимит", "Personal withdrawals are over the safe limit")
                  if severity == "critical" else
                  tr("Личните тегления се доближават до лимита", "Personal withdrawals are nearing the limit")),
        "detail": summary["advice"][0] if not signals_in_english() else _wallet_detail_en(summary, severity),
        "route": "/personal-expenses",
        "fingerprint": f"{summary['status']}|{now_local():%Y-%m}",
    }

def _wallet_detail_en(summary: dict, severity: str) -> str:
    """The personal notebook's warning in English (its own advice is written in Bulgarian)."""
    spent = summary.get("spent_percent_of_profit")
    limit = summary.get("threshold_percent")
    if spent is None:
        return "Look at the personal notebook: this month's withdrawals need attention."
    if severity == "critical":
        return (f"Personal withdrawals are already {spent:.0f}% of the month's profit"
                + (f" (limit {limit:.0f}%)" if limit is not None else "") + " - the business risks overspending.")
    return f"Personal withdrawals have reached {spent:.0f}% of the profit - watch them closely until the end of the month."


# Bulgarian weekday names, index 0=Monday matching Python's own
# datetime.weekday() - shared by both weekday-pattern signals below.
_WEEKDAY_NAMES_BG = ["понеделник", "вторник", "сряда", "четвъртък", "петък", "събота", "неделя"]


def _weekday_name(weekday: int) -> str:
    """"петък" - "Fridays" (as in "on Fridays")."""
    return tr(_WEEKDAY_NAMES_BG[weekday], f"{_WEEKDAY_NAMES_EN[weekday]}s")

async def _signal_weak_weekday(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Module: cross-data-source insight #2 - a weekday open every week
    that consistently earns far less than the rest of the week, found by
    bucketing daily revenue by weekday over the trailing 8 weeks (see
    routers/statistics.py's _weak_day_suggestion for the full maths).
    Generic: works from data every business already logs (daily revenue),
    nothing item- or trade-specific."""
    if not company_id or "view_statistics" not in set(current_user.permissions or []):
        return None
    from routers.statistics import _weak_day_suggestion
    suggestion = await _weak_day_suggestion(company_id)
    if not suggestion:
        return None
    day_name = _weekday_name(suggestion["weekday"])
    return {
        "key": "weak_weekday", "severity": "info", "priority": 35,
        "fingerprint": str(suggestion["weekday"]),
        "title": tr("Един ден от седмицата изостава", "One weekday lags behind"),
        "detail": tr(
            f"Оборотът ви в {day_name} е средно {tr_eur(suggestion['avg_revenue'])} - "
            f"с {suggestion['percent_below_average']}% под обичайния ви ден "
            f"({tr_eur(suggestion['overall_avg_revenue'])}). Струва ли си пълен работен ден?",
            f"Your revenue on {day_name} averages {tr_eur(suggestion['avg_revenue'])} - "
            f"{suggestion['percent_below_average']}% below your usual day "
            f"({tr_eur(suggestion['overall_avg_revenue'])}). Is a full working day worth it?",
        ),
        "route": STATS_ITEMS_ROUTE,
    }

async def _signal_staffing_mismatch(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Module: cross-data-source insight #1 - a weekday that's fully
    staffed but earns far less per scheduled labor-hour than another
    equally-staffed weekday, found by dividing the same revenue-by-
    weekday pattern by Work Schedule's own scheduled hours (see
    routers/statistics.py's _staffing_rebalance_suggestion). Needs both
    view_statistics (revenue) and manage_budget (schedule/payroll) - same
    gate _signal_schedule_unpaid already uses for schedule-derived data."""
    if not company_id or not {"view_statistics", "manage_budget"} <= set(current_user.permissions or []):
        return None
    from routers.statistics import _staffing_rebalance_suggestion
    suggestion = await _staffing_rebalance_suggestion(company_id)
    if not suggestion:
        return None
    over_name = _weekday_name(suggestion["overstaffed_weekday"])
    under_name = _weekday_name(suggestion["understaffed_weekday"])
    return {
        "key": "staffing_mismatch", "severity": "info", "priority": 36,
        "fingerprint": f"{suggestion['overstaffed_weekday']}|{suggestion['understaffed_weekday']}",
        "title": tr("Графикът не пасва на оборота", "The schedule doesn't fit the revenue"),
        "detail": tr(
            f"В {over_name} имате пълен екип, но оборотът на отработен час е само "
            f"{suggestion['overstaffed_percent_of_average']}% от средното; в {under_name} "
            f"същият екип изкарва {suggestion['understaffed_percent_of_average']}%. "
            f"Обмислете да преместите ~{suggestion['suggested_hours_to_move']} часа от "
            f"{over_name} към {under_name}.",
            f"On {over_name} you have a full team, but revenue per worked hour is only "
            f"{suggestion['overstaffed_percent_of_average']}% of the average; on {under_name} "
            f"the same team makes {suggestion['understaffed_percent_of_average']}%. "
            f"Consider moving ~{suggestion['suggested_hours_to_move']} hours from "
            f"{over_name} to {under_name}.",
        ),
        "route": STATS_ITEMS_ROUTE,
    }

# The month names: services/month_names (imported above as _MONTHS_BG_GENITIVE).

def _bg_day_list(dates: List[str]) -> str:
    """'2026-11-02', '2026-11-05', '2026-11-09' -> '2, 5 и 9 ноември'
    ('2, 5 and 9 November' in English signals)."""
    months = _MONTHS_EN if signals_in_english() else _MONTHS_BG_GENITIVE
    parsed = [datetime.strptime(d, "%Y-%m-%d") for d in dates]
    if len({(p.year, p.month) for p in parsed}) == 1:
        parts = [str(p.day) for p in parsed]
        suffix = f" {months[parsed[0].month - 1]}"
    else:
        parts = [f"{p.day} {months[p.month - 1]}" for p in parsed]
        suffix = ""
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + tr(" и ", " and ") + parts[-1]
    return joined + suffix

async def _signal_vat_registration(company_id, scope, current_user, visibility) -> Optional[dict]:
    """One question for whoever runs the company profile: is the business
    registered for VAT? The VAT cards and the VAT on its invoices follow
    the answer - asked, never guessed from an empty VAT number field."""
    if not company_id or "manage_company" not in set(current_user.permissions or []):
        return None
    company = await db.companies.find_one({"id": company_id}, {"_id": 0, "id": 1, "vat_registered": 1, "vat_number": 1})
    if not vat_registration_unanswered(company):
        return None
    return {
        "key": "vat_registration", "severity": "info", "priority": 30,
        "title": tr("Регистрирана ли е фирмата по ЗДДС?", "Is the business registered for VAT?"),
        "detail": tr(
            "От отговора зависи дали програмата показва ДДС за плащане и дали издадените фактури са с ДДС. "
            "Отбележете го в настройките на фирмата - прагът и регистрацията остават работа на счетоводителя.",
            "The answer decides whether the app shows VAT to pay and whether your issued invoices carry VAT. "
            "Set it in the company settings - the threshold and the registration stay with your accountant.",
        ),
        "route": "/company-settings",
    }

async def _signal_missing_revenue(company_id, scope, current_user, visibility) -> Optional[dict]:
    """Open days of the last two weeks with no revenue entered, for a
    company that otherwise logs its days. Those days are now left out of
    weekday patterns and trends instead of counting as zero revenue - this
    asks for the missing numbers, and opens the entry form on the most
    recent missing day."""
    if not company_id or "add_revenue" not in set(current_user.permissions or []):
        return None
    from routers.statistics import _missing_revenue_days
    missing = await _missing_revenue_days(company_id)
    if not missing:
        return None
    shown = missing[-5:]
    days_text = _bg_day_list(shown)
    if len(missing) > len(shown):
        days_text = tr(f"{days_text} (и още {len(missing) - len(shown)})", f"{days_text} (and {len(missing) - len(shown)} more)")
    many = len(missing) >= 3
    return {
        "key": "missing_revenue", "severity": "warning" if many else "info",
        "priority": 55 if many else 40,
        "title": (tr(f"Липсва оборот за {_bg_day_list([missing[-1]])}", f"Revenue missing for {_bg_day_list([missing[-1]])}")
                  if len(missing) == 1 else tr(f"Липсва оборот за {len(missing)} дни", f"Revenue missing for {len(missing)} days")),
        "detail": tr(
            f"Няма въведен оборот за {days_text}. Без тях седмичните изводи "
            "и прогнозите не са точни - въведете ги или отбележете деня като почивен.",
            f"No revenue entered for {days_text}. Without it the weekly insights "
            "and forecasts are off - enter it or mark the day as closed.",
        ),
        "route": f"/(tabs)?revenueDate={missing[-1]}",
        "fingerprint": missing[-1],
    }

async def _signal_payroll_rates_year(company_id, scope, current_user, visibility) -> Optional[dict]:
    """A new year: the minimum and maximum insurance income usually change
    on 1 January. Asked in the first quarter of whoever keeps payroll, for a
    business that does payroll, until rates dated this year are saved."""
    if not company_id or "manage_payroll" not in set(current_user.permissions or []):
        return None
    today = today_local()
    if today.month > 3:
        return None
    if not await db.employees.find_one({"company_id": company_id}, {"_id": 1}):
        return None
    stored = await db.payroll_rates.find_one({"company_id": company_id}, {"_id": 0})
    if any(version["effective_from"] >= f"{today.year}-01" for version in payroll_rate_versions(stored)):
        return None
    return {
        "key": "payroll_rates_year", "severity": "info", "priority": 34, "route": "/payroll",
        "fingerprint": f"payroll_rates_{today.year}",
        "title": tr(f"Осигурителните ставки за {today.year}", f"Insurance rates for {today.year}"),
        "detail": tr(
            "В началото на годината обикновено се променят минималният и максималният осигурителен доход. "
            "Проверете ставките и ги запишете „в сила от“ януари - ведомостите от миналата година остават със своите.",
            "The minimum and maximum insurable income usually change at the start of the year. "
            "Check the rates and save them as effective from January - last year's payrolls keep theirs.",
        ),
    }

async def _signal_recurring_expenses(company_id, scope, current_user, visibility) -> List[dict]:
    """Questions about the recurring expenses - see routers/recurring.py
    (imported at the bottom of this module, resolved at call time)."""
    return await recurring_expense_signals(company_id, current_user)

_PROACTIVE_SIGNAL_BUILDERS = [
    _signal_unpaid_invoices, _signal_receivables, _signal_scan_credits,
    _signal_budget, _signal_price_alerts, _signal_reorder, _signal_forecast,
    _signal_schedule_unpaid, _signal_schedule_changes, _signal_team_on_leave, _signal_personal_wallet,
    _signal_weak_weekday, _signal_staffing_mismatch, _signal_missing_revenue,
    _signal_vat_registration, _signal_recurring_expenses, _signal_payroll_rates_year,
    _signal_payments_this_week, _signal_backup, _signal_two_factor, _signal_cash_flow,
    _signal_accountant_pack, _signal_payment_reminders, _signal_recurring_invoices, _signal_margins,
    _signal_deadlines, _signal_invoice_sums, _signal_financial_health,
]

# Signals about money at risk can only be put off for a few days, never
# dismissed - a dismissed overdue-invoice warning is exactly how an overdue
# invoice gets forgotten. Every other signal is an insight or a nudge and
# can also be marked done/hidden: it then stays hidden until its situation
# changes (a different fingerprint), not for ever.
# The modules a signal speaks for: while the business leaves one of them
# out, the signal stays quiet (a business without a till is never told of
# days without till revenue).
SIGNAL_MODULES: Dict[str, Tuple[str, ...]] = {
    "missing_revenue": ("till",),
    "weak_weekday": ("till",),
    "staffing_mismatch": ("team", "till"),
    "schedule_unpaid": ("team",),
    "schedule_changes": ("team",),
    "team_on_leave": ("payroll",),
    "payroll_rates_year": ("payroll",),
    "personal_wallet": ("wallet",),
    "receivables": ("billing",),
    "payment_reminders": ("billing",),
    "recurring_invoices": ("billing",),
}

# A deadline the owner set is put off, never dismissed for good.
SNOOZE_ONLY_SIGNALS = {"unpaid_invoices", "receivables", "scan_credits", "budget", "schedule_unpaid", "deadlines", "financial_health"}
SIGNAL_SNOOZE_DAYS = 3
# A dismissed insight is looked at afresh after this long even if unchanged.
SIGNAL_DISMISS_DAYS = 90

def signal_fingerprint(signal: dict) -> str:
    """What a "done" on this signal refers to. A builder gives its own
    when its text changes daily for the same situation (days counters);
    otherwise the text itself identifies the situation - its Bulgarian
    text, whichever language shows it, so a "done" holds in both."""
    raw = signal.get("fingerprint") or signal.get("_text_fingerprint") or f"{signal['title']}|{signal['detail']}"
    return hashlib.sha1(f"{signal['key']}|{raw}".encode()).hexdigest()[:16]


async def _run_signal_builder(builder, company_id, scope, current_user: User, visibility: dict) -> List[dict]:
    """One builder's signals as a list - none when it failed (logged)."""
    try:
        produced = await builder(company_id, scope, current_user, visibility)
    except Exception:
        logger.exception(f"Proactive engine: {builder.__name__} failed")
        return []
    if isinstance(produced, list):
        return [s for s in produced if s]
    return [produced] if produced else []

async def get_proactive_signals(current_user: User, english: bool = False) -> List[dict]:
    """Computes and ranks every signal this viewer is allowed to see - shared
    by GET /proactive/signals (the Home card) and the daily digest push
    tick below. Each builder softly skips itself (returns None) when the
    viewer lacks the relevant permission or the underlying endpoint it
    reuses has nothing to report - a missing permission for one signal
    never fails the whole list, and a crash in one builder (logged, never
    raised) never hides every other signal. A builder may also return a
    list of signals.

    Remembers what this viewer said about each signal (signal_states): a
    snoozed signal stays away for SIGNAL_SNOOZE_DAYS, a dismissed one until
    its fingerprint changes - before this, every signal came back every
    day however many times it had been seen and dealt with.

    Written in English for an app in English (english), in Bulgarian
    otherwise - the keys, routes and fingerprints are the same in both."""
    company_id, scope = await get_company_scope(current_user)
    visibility = get_financial_visibility(current_user)
    signals: List[dict] = []
    language = _SIGNALS_ENGLISH.set(english)
    try:
        for builder in _PROACTIVE_SIGNAL_BUILDERS:
            produced = await _run_signal_builder(builder, company_id, scope, current_user, visibility)
            if english and any(not s.get("fingerprint") for s in produced):
                # A signal told apart by its text is told apart by the
                # Bulgarian one: the builder once more in Bulgarian.
                in_bulgarian = _SIGNALS_ENGLISH.set(False)
                try:
                    twins = {s["key"]: s for s in await _run_signal_builder(builder, company_id, scope, current_user, visibility)}
                finally:
                    _SIGNALS_ENGLISH.reset(in_bulgarian)
                for s in produced:
                    twin = twins.get(s["key"])
                    if not s.get("fingerprint") and twin:
                        s["_text_fingerprint"] = f"{twin['title']}|{twin['detail']}"
            signals.extend(produced)
    finally:
        _SIGNALS_ENGLISH.reset(language)

    for s in signals:
        explicit = bool(s.get("fingerprint"))
        s["fingerprint"] = signal_fingerprint(s)
        s.pop("_text_fingerprint", None)
        s.setdefault("actions", ["snooze"] if s["key"] in SNOOZE_ONLY_SIGNALS else ["snooze", "dismiss"])
        # What "new" is judged on (see routers/ai_insights.mark_new_signals):
        # the builder's own fingerprint names a situation (a new price
        # alert, another missing day, another overdue invoice); a text-only
        # one changes with daily counters, so there the signal and its
        # severity are the situation (a budget going from 80% to over).
        s["situation"] = s["fingerprint"] if explicit else f"{s['key']}|{s['severity']}"

    states = await db.signal_states.find(
        {"user_id": current_user.user_id, "until": {"$gt": datetime.now(timezone.utc)}},
        {"_id": 0, "key": 1, "fingerprint": 1, "action": 1},
    ).to_list(1000)
    snoozed = {st["key"] for st in states if st.get("action") == "snooze"}
    dismissed = {(st["key"], st.get("fingerprint")) for st in states if st.get("action") == "dismiss"}
    modules = await modules_for_company(company_id)
    signals = [
        s for s in signals
        if s["key"] not in snoozed and (s["key"], s["fingerprint"]) not in dismissed
        and all(modules.get(module, True) for module in SIGNAL_MODULES.get(s["key"], ()))
    ]
    signals.sort(key=lambda s: s["priority"], reverse=True)
    return signals


def _push_hour(prefs: dict) -> int:
    hour = prefs.get("daily_push_hour")
    if isinstance(hour, int) and DAILY_PUSH_EARLIEST_HOUR <= hour <= DAILY_PUSH_LATEST_HOUR:
        return hour
    return DAILY_PUSH_DEFAULT_HOUR

def periodic_day_is_today(days: List[int], today: date) -> bool:
    """Whether a reminder on these days of the month falls on today. A day
    past this month's end (31 in April, 29-31 in February) falls on the
    month's last day - before, such a reminder silently skipped the month."""
    last = days_in_month(today.year, today.month)
    return any(min(d, last) == today.day for d in days if isinstance(d, int) and d >= 1)

def review_summary_text(signals: List[dict], english: bool = False) -> str:
    """The daily review in one line: what waits (top three), or that nothing does."""
    if not signals:
        return ("All good – nothing in the Daily briefing waits for you." if english
                else "Всичко е наред – в Дневния преглед няма нищо, което чака действие.")
    top = [s["title"] for s in signals[:3]]
    body = ("Waiting for you: " if english else "Чака те: ") + "; ".join(top) + "."
    if len(signals) > len(top):
        more = len(signals) - len(top)
        body += f" And {more} more in the Daily briefing." if english else f" И още {more} в Дневния преглед."
    return body


def app_in_english(user_doc: Optional[dict]) -> bool:
    """The language the person's app last said it shows (users.language)."""
    return bool(user_doc) and (user_doc or {}).get("language") == "en"


async def remember_app_language(user_id: str, language: Optional[str]) -> None:
    """Keeps the language the person's app shows, for what the program
    writes to them on its own (the morning push). Written only when it
    changes."""
    if language not in ("bg", "en"):
        return
    await db.users.update_one({"user_id": user_id, "language": {"$ne": language}}, {"$set": {"language": language}})

async def _morning_push_tick(now: Optional[datetime] = None):
    """The morning push: once per person per day, at the hour they chose on
    the business's own calendar (DAILY_PUSH_DEFAULT_HOUR unless changed),
    never from DAILY_PUSH_QUIET_FROM on.

    Each person gets THEIR OWN daily review: the signals are computed with
    that person's own permissions (get_proactive_signals), so a manager is
    never sent the owner's personal-wallet warning and someone who may not
    see invoice amounts never finds them on a lock screen. Before, the
    owner's view was computed once per company and the same text went to
    everyone with view_statistics, ~20 hours after the previous one - so it
    drifted through the day and into the night.

    The review is pushed only when its top signal clears
    PROACTIVE_PUSH_WORTHY_PRIORITY. On a day the person picked for a
    periodic reminder, that reminder (the top three, or that nothing waits)
    is the morning push instead of a second one. Only people with a device
    registered for pushes are looked at - there is no one else to tell."""
    now = now or datetime.now(timezone.utc)
    local_now = now.astimezone(BUSINESS_TZ)
    if local_now.hour >= DAILY_PUSH_QUIET_FROM:
        return
    today = local_now.date()
    today_str = today.isoformat()

    user_ids = sorted(set(await db.push_subscriptions.distinct("user_id")))
    if not user_ids:
        return
    prefs_by_user = {
        doc["user_id"]: doc for doc in await db.notification_settings.find(
            {"user_id": {"$in": user_ids}}, {"_id": 0}
        ).to_list(ALL_ROWS)
    }
    state_by_user = {
        doc["user_id"]: doc for doc in await db.daily_push_state.find(
            {"user_id": {"$in": user_ids}}, {"_id": 0}
        ).to_list(ALL_ROWS)
    }

    for user_id in user_ids:
        prefs = prefs_by_user.get(user_id) or {}
        if local_now.hour < _push_hour(prefs):
            continue
        periodic_due = bool(
            prefs.get("periodic_enabled")
            and periodic_day_is_today(prefs.get("periodic_dates") or [], today)
            and prefs.get("periodic_last_sent_date") != today_str
        )
        review_due = (
            prefs.get("daily_push_enabled", True) is not False
            and (state_by_user.get(user_id) or {}).get("last_day") != today_str
        )
        if not (periodic_due or review_due):
            continue

        user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
        if not user_doc:
            continue
        english = app_in_english(user_doc)
        try:
            signals = await get_proactive_signals(User(**sanitize_user(dict(user_doc))), english)
        except Exception:
            logger.exception(f"Morning push: signals failed for {user_id}")
            continue

        sent_key = None
        if periodic_due:
            await push_service.send_to_user(
                db, user_id, title="Reminder" if english else "Периодично напомняне",
                body=review_summary_text(signals, english),
                data={"type": "periodic_reminder", "route": "/(tabs)"},
            )
            await db.notification_settings.update_one(
                {"user_id": user_id}, {"$set": {"periodic_last_sent_date": today_str}},
            )
            sent_key = "periodic_reminder"
        elif signals and signals[0]["priority"] >= PROACTIVE_PUSH_WORTHY_PRIORITY:
            top = signals[0]
            others = len(signals) - 1
            if others <= 0:
                body = top["detail"]
            elif english:
                body = f"{top['detail']} (+{others} more to look at)"
            else:
                body = f"{top['detail']} (+{others} друго изискващо внимание)"
            await push_service.send_to_user(
                db, user_id, title=f"{'Daily briefing' if english else 'Днешен преглед'}: {top['title']}", body=body,
                data={"type": "proactive_digest", "signal_key": top["key"], "route": top.get("route") or "/(tabs)"},
            )
            sent_key = top["key"]
        # Looked at once a day either way: a quiet morning is not
        # recomputed every hour until something becomes push-worthy.
        await db.daily_push_state.update_one(
            {"user_id": user_id},
            {"$set": {"user_id": user_id, "last_day": today_str, "checked_at": now, "sent": sent_key}},
            upsert=True,
        )

async def _morning_push_loop():
    # Every 10 minutes: a push is due within minutes of the chosen hour,
    # and a person already looked at today costs one lookup.
    await error_log.run_job(db, "morning_push", _morning_push_tick, JOB_INTERVALS["morning_push"])

async def start_morning_push_loop():
    asyncio.create_task(_morning_push_loop())






# ===================== EXPORT ENDPOINTS =====================
# (Simple whole-list Excel/PDF export lives at /export/invoices/excel and
# /export/invoices/pdf further below, via ExportService - correctly
# company-scoped and Cyrillic-safe. An older, buggier, ASCII-only inline
# duplicate of both used to live here and has been removed.)




# ===================== BACKUP ENDPOINTS =====================

class BackupData(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    company_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    invoices: List[dict] = []
    daily_revenues: List[dict] = []
    expenses: List[dict] = []
    company: Optional[dict] = None

class BackupMetadata(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    file_name: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    size_bytes: int
    invoice_count: int
    revenue_count: int
    expense_count: int






# ===================== ITEM PRICE TRACKING =====================






class PriceAlertMuteCreate(BaseModel):
    item_name: str
    supplier: str








# ===================== AI ITEM MERGING =====================

class ItemMergeGroup(BaseModel):
    canonical_name: str = Field(description="Каноничното (най-ясно четимото) име на продукта/суровината")
    variants: List[str] = Field(description="Всички изписвания от списъка, които обозначават същия продукт")

class ItemMergeResult(BaseModel):
    groups: List[ItemMergeGroup] = Field(default_factory=list, description="Групи от сходни продукти; празен списък, ако няма такива")

async def run_ai_item_merge(company_id: str) -> dict:
    """
    AI модул за автоматично сливане на сходни продукти (като суровина),
    отвъд простото fuzzy съпоставяне при запис - разпознава и варианти,
    които разчитат на контекст/смисъл (съкращения, синоними, правописни
    грешки), не само на близост в изписването. Извиква се както директно
    от /items/ai-merge, така и автоматично на заден план след запис на
    фактура (виж maybe_schedule_ai_item_merge).
    """
    if not AI_FEATURES_ENABLED:
        return {"merged_groups": [], "total_merged": 0, "message": "AI функцията временно не е налична"}
    if await ai_pause.paused_for(db, company_id):
        return {"merged_groups": [], "total_merged": 0, "message": ai_pause.AI_PAUSED}
    if await plans_service.read_only_for(db, company_id):
        return {"merged_groups": [], "total_merged": 0, "message": plans_service.READ_ONLY}

    # Get all unique item names
    history = await db.item_price_history.find(
        {"company_id": company_id},
        {"_id": 0, "item_name": 1}
    ).to_list(10000)

    unique_items = list(set(h["item_name"] for h in history))

    if len(unique_items) < 2:
        return {"merged_groups": [], "total_merged": 0, "message": "Недостатъчно артикули за анализ"}

    try:
        items_text = "\n".join(unique_items[:200])

        prompt = f"""Анализирай следния списък с имена на продукти/суровини и групирай сходните продукти.
Търси продукти, които са едни и същи, но са записани по различен начин: различен регистър на буквите, пунктуация, съкращения, правописни грешки, синоними или различен словоред.

Списък с продукти:
{items_text}

Не групирай продукти, които са наистина различни (например "Олио" и "Оцет" са РАЗЛИЧНИ продукти).
НИКОГА не групирай различни размери или разфасовки на един продукт (например "Доматен сос 1кг" и "Доматен сос 5кг", или "Кола 0.5л" и "Кола 0.5л x 6") - те имат различна цена и количество и трябва да останат отделни.
Групирай САМО ако очевидно става дума за същия продукт/суровина с различно изписване.
Върни само групи с 2 или повече варианта - пропусни продукти без дубликат."""

        response = await anthropic_client.messages.parse(  # type: ignore[union-attr]  # guarded by the AI_FEATURES_ENABLED check above; anthropic_client is non-None whenever that is true
            model="claude-opus-5-5",
            max_tokens=8000,
            system="Ти си експертен асистент за анализ и групиране на продукти/суровини за малък бизнес в България.",
            messages=[{"role": "user", "content": prompt}],
            output_format=ItemMergeResult,
        )
        await log_ai_usage(company_id, "item_merge", response)

        parsed = response.parsed_output
        groups = parsed.groups if parsed else []
        distinct_pairs = {
            (d["a"], d["b"]) for d in await db.item_distinctions.find(
                {"company_id": company_id}, {"_id": 0, "a": 1, "b": 1}
            ).to_list(5000)
        }
        # The prompt forbids joining different sizes, but this is enforced
        # here too: a size-mismatched variant is dropped, and a group left
        # with nothing to merge is dropped with it.
        merged_groups: List[Dict[str, Any]] = []
        for g in groups:
            if not g.canonical_name:
                continue
            signature = item_size_signature(g.canonical_name)
            canonical_key = g.canonical_name.lower()
            same_size = [
                v for v in g.variants
                if item_size_signature(v) == signature
                and tuple(sorted((canonical_key, v.lower()))) not in distinct_pairs
            ]
            if any(v.lower() != g.canonical_name.lower() for v in same_size):
                merged_groups.append({"canonical_name": g.canonical_name, "variants": same_size})

        # Save merge mappings to database
        for group in merged_groups:
            canonical = group["canonical_name"]
            variants = group["variants"]
            variant_keys = sorted({v.lower() for v in variants} | {canonical.lower()})

            await db.item_merge_mappings.update_one(
                {"company_id": company_id, "canonical_name": canonical.lower()},
                {
                    "$set": {
                        "canonical_name": canonical.lower(),
                        "display_name": canonical,
                        "variants": variant_keys,
                        "company_id": company_id,
                        "updated_at": datetime.now(timezone.utc)
                    }
                },
                upsert=True
            )

        total_merged = sum(len(g["variants"]) for g in merged_groups)

        return {
            "merged_groups": merged_groups,
            "total_merged": total_merged,
            "message": f"Намерени {len(merged_groups)} групи сходни продукти"
        }

    except Exception as e:
        logger.error(f"AI merge error: {str(e)}")
        # Unlike generate_roi_insights (where the AI call is an optional
        # bonus on top of already-useful non-AI results), this IS the whole
        # feature - swallowing the error here would make a real AI outage
        # look identical to "no similar items found". Re-raise so the
        # direct-call endpoint can surface a proper error; the background
        # auto-merge path already wraps this call in its own try/except.
        raise

# Ready-run-immediately gate for the background auto-merge: at most once
# per company per cooldown window, so an active user saving many invoices
# in a row doesn't trigger a paid AI call on every single one.
AI_ITEM_MERGE_COOLDOWN = timedelta(hours=6)

async def maybe_schedule_ai_item_merge(company_id: Optional[str]):
    """Fire-and-forget background task: runs the AI item merge for a company
    if it hasn't run recently, so raw-material grouping stays up to date
    automatically as invoices come in, without the user having to ask for it."""
    if not company_id or not AI_FEATURES_ENABLED:
        return
    try:
        run_doc = await db.item_merge_runs.find_one({"company_id": company_id}, {"_id": 0, "last_run_at": 1})
        now = datetime.now(timezone.utc)
        if run_doc and run_doc.get("last_run_at"):
            last_run_at = run_doc["last_run_at"]
            if last_run_at.tzinfo is None:
                last_run_at = last_run_at.replace(tzinfo=timezone.utc)
            if now - last_run_at < AI_ITEM_MERGE_COOLDOWN:
                return
        await db.item_merge_runs.update_one(
            {"company_id": company_id},
            {"$set": {"company_id": company_id, "last_run_at": now}},
            upsert=True
        )
        await run_ai_item_merge(company_id)
    except Exception as e:
        logger.error(f"Background AI item merge error: {str(e)}")





# ===================== EXPORT ENDPOINTS =====================

from services.export_service import ExportService
from services.audit_service import AuditService
from services.forecast_service import ForecastService
from services import recurring_service
from services import cash_flow as cash_flow_service
from services import break_even as break_even_service
from services import import_service
from services import push_service

# Initialize services
audit_service = AuditService(db)
forecast_service = ForecastService(db)
scan_credit_service = ScanCreditService(db)

NO_AI_CREDITS = "Нямате оставащи AI кредити. Всяко AI действие струва 1 кредит."


async def take_ai_credit(company_id: Optional[str], user: "User", action: str) -> Optional[CreditHold]:
    """One credit for an AI action the person starts - a scan, a question to
    the assistant, a payroll file, advice - taken before the AI is asked;
    402 when none is left. What the program does by itself never comes here.
    Nothing is taken while the credits are paused (SCAN_CREDITS_ENFORCED).
    A trial company whose AI is paused (services/ai_pause) is turned away
    first, with nothing taken."""
    if await ai_pause.paused_for(db, company_id):
        raise HTTPException(status_code=503, detail=ai_pause.AI_PAUSED)
    if await plans_service.read_only_for(db, company_id):
        raise HTTPException(status_code=423, detail={"code": "read_only", "message": plans_service.READ_ONLY})
    if not SCAN_CREDITS_ENFORCED:
        return None
    hold = await scan_credit_service.hold(company_id, user.user_id, user.name, action)
    if hold is None:
        raise HTTPException(status_code=402, detail=NO_AI_CREDITS)
    return hold


async def give_ai_credit_back(hold: Optional[CreditHold]) -> None:
    """The credit back when the AI gave nothing."""
    if hold is not None:
        await scan_credit_service.give_back(hold)

async def send_price_alert_pushes(company_id: str, alerts: List["PriceAlert"]):
    """Fire-and-forget background task: pushes a real phone notification for
    price alerts raised by the invoice just scanned, mirroring
    _budget_alert_tick's push pattern below. Alerts reaching this point are
    already filtered by price_alert_settings/price_alert_mutes (see
    create_invoice), so every alert here is one the push should fire for -
    no further muting check is needed."""
    if not alerts:
        return
    recipient_ids = [u["user_id"] for u in await company_members_with(company_id, "manage_invoices")]
    if not recipient_ids:
        return

    if len(alerts) == 1:
        a = alerts[0]
        title = "Промяна в цена"
        body = f"{a.item_name} при {a.supplier}: {fmt_amount(a.old_price)} → {fmt_eur(a.new_price)} ({a.change_percent:+.1f}%)"
        if a.monthly_impact:
            body += f", ≈ {_eur(a.monthly_impact)} € на месец"
    else:
        title = "Промени в цени"
        body = f"{len(alerts)} артикула с променена цена в последната сканирана фактура."
        total = sum(a.monthly_impact or 0 for a in alerts)
        if total:
            body += f" Общо ≈ {_eur(total)} € на месец."

    await push_service.send_to_users(
        db, recipient_ids, title=title, body=body,
        data={"type": "price_alert"},
    )



# ===================== BUDGET ENDPOINTS =====================

class BudgetCreate(BaseModel):
    month: str  # YYYY-MM
    expense_limit: float
    alert_threshold: float = 80.0



async def compute_budget_status(company_id: str, month: str, visibility: Optional[dict] = None) -> Optional[dict]:
    """Shared by the live /budget/status endpoint and the background
    threshold-alert tick below, so both agree exactly on what "percent
    used" means (invoices + off-book expenses + payroll + depreciation).
    With a viewer's visibility, what they may not see (off-book expenses,
    the payroll) is out of their figures, as out of their totals; without
    one, the whole company's. Returns None if the company has no budget set
    for that month."""
    budget = await db.budgets.find_one({"company_id": company_id, "month": month}, {"_id": 0})
    if not budget:
        return None

    # The month's spend: the expenses of the one profit (period_profit), as
    # Home shows them - the invoices and off-book expenses of the month's
    # days (without VAT for a business registered for VAT), the payroll
    # with the salaries not entered yet, the recurring costs and the
    # depreciation by the days (real costs a budget cap must not ignore).
    year, mon = int(month[:4]), int(month[5:7])
    scope = await company_data_scope(company_id)
    whole = Period.month(year, mon)
    # A month still running counts through today, like Home (counted_period):
    # the invoices and off-book expenses so far, and the days gone by of
    # the month's monthly costs - not a whole month of salaries on its
    # first day. user_id is unused by the payroll/depreciation helpers
    # whenever company_id is set - a placeholder is safe.
    counted = counted_period(whole)
    company = await db.companies.find_one({"id": company_id}, PROFIT_COMPANY_FIELDS)
    one_profit = await period_profit(company_id, scope, "", counted, visibility, company=company)
    totals = one_profit["totals"]
    vat_registered = one_profit["vat_excluded"]
    show_off_book = visibility is None or bool(visibility.get("off_book_expenses"))
    show_payroll = visibility is None or bool(visibility.get("payroll", True))
    total_payroll_cost = one_profit["payroll"]
    total_depreciation_expense = one_profit["depreciation"]
    off_book = totals["off_book_expenses"] if show_off_book else 0.0
    total_spent = one_profit["expense"]

    limit = budget.get("expense_limit", 0)
    threshold = budget.get("alert_threshold", 80)

    percent_used = (total_spent / limit * 100) if limit > 0 else 0
    is_alert = percent_used >= threshold
    is_exceeded = percent_used >= 100

    # Where the month is heading: the goods at their pace so far, plus the
    # month's whole payroll (with the salaries not entered yet) and
    # depreciation (fixed, not a pace), plus its recurring expenses as they
    # are - paid or still to come, never spread as a pace (rent paid on the
    # 5th is not a daily rate).
    expected_month_end = None
    if counted.days < whole.days:
        expect_payroll = show_payroll and company_modules(company)["payroll"]
        fixed_whole_month = (
            (await get_payroll_cost_for_period(company_id, "", whole.start, whole.end) if show_payroll else 0.0)
            + (sum((await expected_payroll_by_month(company_id, scope, whole, today_local())).values()) if expect_payroll else 0.0)
            + await get_depreciation_cost_for_period(company_id, "", whole.start, whole.end)
        )
        recurring = await recurring_service.month_projection(
            db, company_id, scope, year, mon, counted.end, show_off_book, vat_registered,
        )
        paced = max(0.0, one_profit["goods"])
        expected_month_end = round(paced / counted.days * whole.days + recurring["month_total"] + fixed_whole_month, 2)

    return {
        "is_running": counted.days < whole.days,
        "counted_through": counted.end.isoformat(),
        "expected_month_end": expected_month_end,
        "expected_percent": round(expected_month_end / limit * 100, 1) if expected_month_end is not None and limit > 0 else None,
        "has_budget": True,
        "month": month,
        "expense_limit": limit,
        "total_spent": round(total_spent, 2),
        # Without VAT for a business registered for VAT, as the spend.
        "vat_excluded": vat_registered,
        "total_invoice_amount": round(totals["invoice_net"] if vat_registered else totals["invoice_total"], 2),
        "total_non_invoice_expenses": round(off_book, 2) if show_off_book else None,
        "total_payroll_cost": round(total_payroll_cost, 2) if show_payroll else None,
        "total_depreciation_expense": round(total_depreciation_expense, 2),
        "remaining": round(max(0, limit - total_spent), 2),
        "percent_used": round(percent_used, 1),
        "alert_threshold": threshold,
        "is_alert": is_alert,
        "is_exceeded": is_exceeded
    }


# Recurring expenses: routers/recurring.py and services/recurring_service.py.




# ===================== FORECAST ENDPOINTS =====================



# ===================== PAYROLL / ВЕДОМОСТ ЗА ЗАПЛАТИ =====================

class PayrollAgreementType(str, Enum):
    GROSS = "gross"  # договорено е брутното - служителят носи стандартната си част
    NET = "net"      # договорено е нетното "на ръка" - работодателят поема разликата
    # На час: ставка на час (бруто или "на ръка" - hourly_basis) по часовете
    # от графика за месеца; осигуровките и данъкът - както при заплатата.
    HOURLY = "hourly"

class Employee(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str  # who CREATED/owns this payroll record (scope field, see simple_scope_query) - not the employee's own login
    company_id: Optional[str] = None
    name: str
    position: Optional[str] = None
    hire_date: Optional[str] = None
    base_salary: float  # тълкува се според agreement_type
    agreement_type: PayrollAgreementType = PayrollAgreementType.GROSS
    # Paid by the hour (agreement_type "hourly"): the rate, and whether it is
    # gross or what they get in hand ("net").
    hourly_rate: Optional[float] = None
    hourly_basis: Literal["gross", "net"] = "gross"
    food_vouchers: float = 0  # ваучери за храна, месечно
    additional_insurance: float = 0  # ДДЗО, месечно
    active: bool = True
    # Optional link to this SAME person's actual app account (a company
    # member with their own login), distinct from the `user_id` field
    # above. Lets the work-schedule feature cross-check a shift against
    # this employee's already-recorded leave - an Employee payroll record
    # doesn't require a login at all (e.g. kitchen staff who never use the
    # app), so this stays optional rather than merging the two identities.
    linked_user_id: Optional[str] = None
    # The location they work at (routers/locations) - its payroll goes there.
    location_id: Optional[str] = None
    # Paid annual leave, in working days a year (чл. 155 КТ: at least 20),
    # and the unused days carried into a year - {"year", "days"} - entered
    # once; the years after it are worked out (employee_leave_balance).
    annual_leave_days: float = 20
    leave_carryover: Optional[Dict[str, Any]] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # Made by itself for an account that works here (services/people).
    from_account: bool = False
    # Day and month ("MM-DD") of a person without an account - one with an
    # account sets their own.
    birthday: Optional[str] = None


class EmployeeOut(Employee):
    """A person of the team as the screens show them: their key in the
    schedule, and what their account is - its role and picture, its email
    for who manages access - and whether they were invited."""
    key: str = ""
    has_account: bool = False
    role: Optional[str] = None
    picture: Optional[str] = None
    email: Optional[str] = None
    invited: bool = False

class EmployeeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    position: Optional[str] = None
    hire_date: Optional[str] = None
    # A person of the team with no salary here (the owner, someone paid by
    # the hour from the schedule) has none: 0.
    base_salary: float = Field(default=0, ge=0)
    agreement_type: PayrollAgreementType = PayrollAgreementType.GROSS
    hourly_rate: Optional[float] = Field(default=None, ge=0, le=1000)
    hourly_basis: Literal["gross", "net"] = "gross"
    food_vouchers: float = 0
    additional_insurance: float = 0
    linked_user_id: Optional[str] = None
    annual_leave_days: float = Field(default=20, ge=0, le=365)
    location_id: Optional[str] = Field(default=None, max_length=64)

class EmployeeUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    birthday: Optional[str] = Field(default=None, max_length=5)
    position: Optional[str] = None
    hire_date: Optional[str] = None
    base_salary: Optional[float] = None
    agreement_type: Optional[PayrollAgreementType] = None
    hourly_rate: Optional[float] = Field(default=None, ge=0, le=1000)
    hourly_basis: Optional[Literal["gross", "net"]] = None
    food_vouchers: Optional[float] = None
    additional_insurance: Optional[float] = None
    active: Optional[bool] = None
    linked_user_id: Optional[str] = None
    annual_leave_days: Optional[float] = Field(default=None, ge=0, le=365)
    # "" takes them off any location.
    location_id: Optional[str] = Field(default=None, max_length=64)

class PayrollRates(BaseModel):
    company_id: str
    employee_rate_percent: float = 13.78  # осигуровки за сметка на осигурения
    employer_rate_percent: float = 18.92  # осигуровки за сметка на работодателя
    income_tax_percent: float = 10.0      # данък общ доход (плосък данък)
    min_insurance_income: float = 550.71  # минимален осигурителен доход (EUR)
    max_insurance_income: float = 1917.56  # максимален осигурителен доход (EUR)

DEFAULT_PAYROLL_RATES = {
    "employee_rate_percent": 13.78,
    "employer_rate_percent": 18.92,
    "income_tax_percent": 10.0,
    "min_insurance_income": 550.71,
    "max_insurance_income": 1917.56,
}

class PayrollEntryCreate(BaseModel):
    employee_id: str
    period_month: int = Field(ge=1, le=12)  # 1-12
    period_year: int
    gross_amount: Optional[float] = Field(default=None, gt=0)  # подадено ако agreement_type=gross (или ръчна корекция)
    net_target: Optional[float] = Field(default=None, gt=0)    # подадено ако agreement_type=net
    # Paid by the hour: the hours worked in the month - left out, the
    # schedule's (with the hours corrected to what was worked).
    hours: Optional[float] = Field(default=None, ge=0, le=744)
    bonus_amount: float = Field(default=0, ge=0)
    notes: Optional[str] = None
    image_base64: Optional[str] = None
    # A month already paid to this person through Work Schedule needs an
    # explicit yes (answered 428 otherwise).
    confirm_double_pay: bool = False

def calculate_payroll(
    base_amount: float,
    agreement_type: str,
    rates: dict,
    bonus_amount: float = 0,
    food_vouchers: float = 0,
    additional_insurance: float = 0,
    min_income_share: float = 1.0,
) -> dict:
    """Изчислява разбивка на трудово възнаграждение.

    min_income_share: the part of a full-time month worked - the minimum
    insurance income is in proportion to it (one paid by the hour for a
    few hours is insured on what they earn, not on a whole month).

    Опростен модел: осигуровки върху ограничен (мин/макс) осигурителен доход,
    данък общ доход върху (бруто - осигуровки на осигурения). Не отчита данъчни
    облекчения (деца, инвалидност), втори трудов договор или други частни
    случаи - реалната ведомост на счетоводителя е меродавна, това е работна
    оценка за статистиката на приложението.
    """
    employee_rate = rates["employee_rate_percent"] / 100
    employer_rate = rates["employer_rate_percent"] / 100
    tax_rate = rates["income_tax_percent"] / 100
    min_income = rates["min_insurance_income"] * max(0.0, min(1.0, min_income_share))
    max_income = rates["max_insurance_income"]

    def slip(gross: float) -> dict:
        """The payslip of a gross: each part to the cent, worked out from
        the parts already rounded, as the slip prints them - so the gross
        less the contributions and the tax is the net to the cent. Before,
        each part was rounded on its own from the unrounded others, and a
        slip could be a cent off its own sum."""
        insurance_base = cents(max(min_income, min(gross, max_income)))
        employee_contributions = cents(insurance_base * employee_rate)
        income_tax = cents(max(0.0, gross - employee_contributions) * tax_rate)
        return {
            "gross_amount": gross,
            "insurance_base": insurance_base,
            "employee_contributions": employee_contributions,
            "employer_contributions": cents(insurance_base * employer_rate),
            "income_tax": income_tax,
            "net_amount": cents(gross - employee_contributions - income_tax),
        }

    if agreement_type == PayrollAgreementType.NET or agreement_type == "net":
        # Gross-up: намери брутното, което след удръжки дава точно това нето.
        # Формулата долу приема, че осигурителният доход = брутото - вярно е
        # само докато резултатът попада в диапазона мин/макс осигурителен
        # доход. Извън него удръжките се таксуват върху ограничения праг, не
        # върху нарастващото бруто, затова без тази проверка изплатеното
        # нето тихо се разминава с договореното при по-високи (или много
        # ниски) заплати - виж съответната клауза долу.
        net_target = cents(base_amount)
        gross_amount = net_target / ((1 - employee_rate) * (1 - tax_rate))
        if gross_amount > max_income:
            gross_amount = net_target / (1 - tax_rate) + max_income * employee_rate
        elif gross_amount < min_income:
            gross_amount = net_target / (1 - tax_rate) + min_income * employee_rate
        # The formula lands within a cent or two of it; the slip's own
        # rounding settles it: the least gross whose net is the agreed net.
        # A cent more of gross adds a cent or nothing to the net, so that
        # net is always reached exactly.
        gross_amount = cents(gross_amount)
        for _ in range(1000):
            if slip(gross_amount)["net_amount"] >= net_target:
                break
            gross_amount = cents(gross_amount + 0.01)
        for _ in range(1000):
            lower = cents(gross_amount - 0.01)
            if lower < 0 or slip(lower)["net_amount"] < net_target:
                break
            gross_amount = lower
    else:
        gross_amount = cents(base_amount)

    parts = slip(cents(gross_amount + bonus_amount))
    return {
        **parts,
        # Only ever non-zero for a ведомост imported from the accountant's
        # own PDF (see PAYROLL PDF IMPORT below) - this formula-based
        # estimate has no concept of an advance/garnishment/other
        # withholding, so it's always 0 here.
        "other_deductions": 0.0,
        "food_vouchers": cents(food_vouchers),
        "additional_insurance": cents(additional_insurance),
        "total_employer_cost": cents(
            parts["gross_amount"] + parts["employer_contributions"] + food_vouchers + additional_insurance
        ),
    }

# A full-time working day, in hours (чл. 136 КТ).
FULL_TIME_DAY_HOURS = 8


def full_time_hours(year: int, month: int) -> float:
    """A full-time month's hours: its working days (Monday to Friday, not a
    public holiday) at 8 hours."""
    first = date(year, month, 1)
    last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    holidays = {h["date"] for h in get_bulgarian_public_holidays(year)}
    working = sum(
        1 for n in range((last - first).days + 1)
        if (first + timedelta(days=n)).weekday() < 5 and (first + timedelta(days=n)).isoformat() not in holidays
    )
    return float(working * FULL_TIME_DAY_HOURS)


async def month_schedule_hours(company_id: Optional[str], employee: dict, year: int, month: int) -> Tuple[float, float]:
    """(hours, earned) of one paid by the hour in a month, from the schedule:
    the hours of their shifts - corrected to what was worked, a day of
    their leave left out - each at its shift's own rate or their card's."""
    if not company_id:
        return 0.0, 0.0
    # Deferred: routers/schedule.py itself does `from server import *`.
    from routers.schedule import _resolve_occurrences
    first = date(year, month, 1)
    last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    shifts = await db.work_shifts.find(
        {"company_id": company_id, "user_id": people_service.person_key(employee)}, {"_id": 0},
    ).to_list(5000)
    occurrences = await _resolve_occurrences(shifts, company_id, first.isoformat(), last.isoformat()) if shifts else []
    paid = [o for o in occurrences if o.get("payable", True)]
    card_rate = float(employee.get("hourly_rate") or 0)
    hours = sum(float(o["hours"]) for o in paid)
    earned = sum(float(o["hours"]) * float(o.get("hourly_rate") or card_rate) for o in paid)
    # The hours as they are (5 h 10 min stays 5.1666... h); the pay from
    # them rounded once, to the cent.
    return round(hours, 9), cents(earned)


async def payroll_breakdown_for(
    company_id: Optional[str], employee: dict, year: int, month: int, rates: dict,
    amount: Optional[float] = None, hours: Optional[float] = None, bonus: float = 0,
) -> dict:
    """One person's pay for a month, worked out: a monthly salary as agreed
    (or the amount given); by the hour, the month's hours - the schedule's,
    or the ones given - at their rate, gross or in hand, with the minimum
    insurance income in proportion to a full-time month."""
    vouchers = float(employee.get("food_vouchers") or 0)
    insurance = float(employee.get("additional_insurance") or 0)
    if employee.get("agreement_type") == PayrollAgreementType.HOURLY.value:
        rate = float(employee.get("hourly_rate") or 0)
        basis = employee.get("hourly_basis") or "gross"
        if hours is None:
            worked, earned = await month_schedule_hours(company_id, employee, year, month)
        else:
            worked, earned = round(float(hours), 9), cents(float(hours) * rate)
        full = full_time_hours(year, month)
        breakdown = calculate_payroll(
            earned, basis, rates, bonus, vouchers, insurance, min_income_share=(worked / full) if full else 1.0,
        )
        return {**breakdown, "hours": worked, "hourly_rate": rate, "hourly_basis": basis}
    base = amount if amount is not None else float(employee.get("base_salary") or 0)
    return calculate_payroll(base, employee.get("agreement_type") or "gross", rates, bonus, vouchers, insurance)


# The rates before any version was dated: they count from the start.
RATES_FROM_THE_START = "2000-01"


def payroll_rate_versions(stored: Optional[dict]) -> List[dict]:
    """The company's payroll rates as dated versions, oldest first: each
    {"effective_from": "YYYY-MM", <the five rates>}. Rates saved before
    versions existed are one version that counts from the start."""
    if not stored:
        return []
    versions = [
        {**DEFAULT_PAYROLL_RATES, **{k: v for k, v in version.items() if k in DEFAULT_PAYROLL_RATES},
         "effective_from": str(version.get("effective_from") or RATES_FROM_THE_START)}
        for version in (stored.get("versions") or []) if isinstance(version, dict)
    ]
    if not versions:
        versions = [{**DEFAULT_PAYROLL_RATES, **{k: v for k, v in stored.items() if k in DEFAULT_PAYROLL_RATES},
                     "effective_from": RATES_FROM_THE_START}]
    return sorted(versions, key=lambda version: version["effective_from"])


def rates_in_effect(versions: List[dict], month_key: str) -> dict:
    """The version in effect in a month: the last one dated on or before
    it - or, for a month before every version, the earliest."""
    if not versions:
        return {**DEFAULT_PAYROLL_RATES, "effective_from": None}
    chosen = versions[0]
    for version in versions:
        if version["effective_from"] <= month_key:
            chosen = version
    return dict(chosen)


async def get_payroll_rates_dict(company_id: Optional[str], year: Optional[int] = None, month: Optional[int] = None) -> dict:
    """The payroll rates in effect in a month (this month unless given) -
    a payroll for last December is worked out with December's rates, not
    with the ones that took effect in January."""
    if year is None or month is None:
        today = today_local()
        year, month = today.year, today.month
    stored = await db.payroll_rates.find_one({"company_id": company_id}, {"_id": 0}) if company_id else None
    versions = payroll_rate_versions(stored)
    rates = rates_in_effect(versions, f"{year}-{month:02d}")
    rates["versions"] = versions
    return rates

# ===================== PAYROLL PDF IMPORT (ведомост от счетоводителя) =====================
# calculate_payroll above is an ESTIMATE (see its own docstring) - useful
# when there's no real figure yet, but once the accountant's actual
# ведомост PDF exists it is the authoritative source, not this app's own
# approximation. This lets that real PDF (either of the two standard
# Bulgarian payroll-software layouts - a single-person "Ведомост за
# договори за управление и контрол" for a managing director, or a
# multi-employee "Разчетно-платежна ведомост") be parsed directly into
# payroll_entries, carrying the real numbers through untouched rather than
# re-deriving them from calculate_payroll's own formula.
class ClaudePayrollImportEntry(BaseModel):
    name: str = Field(description="Пълното име на лицето (служител или управител) точно както е изписано до 'Име:'")
    egn: Optional[str] = Field(default=None, description="ЕГН на лицето, ако е видимо до 'ЕГН:'")
    position: Optional[str] = Field(default=None, description="Длъжност, ако е изписана (напр. след 'длъжност:')")
    gross_amount: float = Field(description="Брутното трудово възнаграждение за периода - полето 'Брутна заплата', или 'Сума за отработени дни' в документа за управление и контрол. НЕ включва осигуровки или данък.")
    insurance_base: float = Field(description="Осигурителният доход за лицето - полето 'Осигурителен доход'")
    employee_contributions: float = Field(description="Сборът от ВСИЧКИ осигурителни и здравни вноски за сметка на самия служител/осигурен (редовете, означени с 'от осигурен' или 'от осиг-н' - напр. ФПенсии, ФОбщо заб., ФБезраб., ЗО, ДЗПО). НЕ включва данъка върху дохода и НЕ включва 'Други удръжки', 'Аванс' или 'Запор'.")
    employer_contributions: float = Field(description="Сборът от ВСИЧКИ осигурителни и здравни вноски за сметка на работодателя/осигурителя (редовете, означени с 'от осигурител' или 'от осиг-л' - напр. ФПенсии, ФОбщо заб., ФБезраб., ЗО, ДЗПО, Фонд ТЗПБ, Фонд ГВРС).")
    income_tax: float = Field(description="Полето 'Данък за месеца' (данък върху дохода за текущия период)")
    other_deductions: float = Field(default=0, description="Сборът от 'Други удръжки', 'Аванс' и 'Запор върху възнаграждението', ако има такива - обикновено 0")
    net_amount: float = Field(description="Полето 'Сума за получаване' - нетната сума, която лицето реално получава")

class ClaudePayrollImportExtraction(BaseModel):
    period_month: int = Field(description="Месецът, за който е ведомостта (1-12), от заглавието 'за [месец] [година] г.'")
    period_year: int = Field(description="Годината, за която е ведомостта")
    entries: List[ClaudePayrollImportEntry] = Field(default_factory=list, description="Едно физическо лице на запис - може да е само едно (управител) или няколко (служители)")

PAYROLL_IMPORT_SYSTEM_PROMPT = """Ти си експертен AI асистент за разпознаване на данни от български ведомости за заплати.

Документът е ЕДИН от следните два стандартни формата на счетоводен софтуер за заплати:
1. "Ведомост за договори за управление и контрол" - за управител/управляващ съдружник по договор за управление и контрол, обикновено само ЕДНО лице.
2. "Разчетно - платежна ведомост" - за служители на трудов договор, обикновено НЯКОЛКО лица едно след друго, всяко в собствена секция, започваща с "Име: ... длъжност: ...".

ВАЖНО - ПРОПУСНИ ОБОБЩАВАЩИЯ РЕД: И двата формата завършват с обобщаваща секция "Общо:", която сумира всички лица от документа в едни общи числа. Това НЕ Е отделно физическо лице - НИКОГА не го добавяй като отделен запис в 'entries'. Ако в документа има само едно лице (управителския формат), секцията "Общо:" просто повтаря неговите числа - пак я пропускай, връщай само реалната секция с "Име:".

Етикетите на удръжките се различават леко между двата формата, но означават едно и също:
- "от осигурен" (управителски формат) = "от осиг-н" (служителски формат) = за сметка на самия служител/управител.
- "от осигурител" (управителски формат) = "от осиг-л" (служителски формат) = за сметка на работодателя.

Прегледай ЦЯЛОТО изображение внимателно, страница по страница - не пропускай лица само защото са в края на документ с много страници. Извлечи числата ТОЧНО както са отпечатани, не закръгляй и не измисляй стойности, които не се виждат."""








async def get_payroll_cost_for_period(
    company_id: Optional[str], user_id: str, start_date: Any, end_date: Any, include_wages: bool = True,
) -> float:
    """Employer cost (total_employer_cost) of the payroll entries for the
    period - used by period_totals, so by /statistics/summary, the budget,
    the chat and the forecast. A payroll entry is the cost of its whole
    month, so a period gets the share of it that its days cover: a full
    month all of it, a week 7/30 of a 30-day month, a range over two
    months its share of each - never the whole month in the week of the
    1st and nothing in the others. Bounds are days ("YYYY-MM-DD" or date);
    None for an open end. Entries with counted_in_expenses=False are left
    out - the owner/accountant can exclude one (a duplicate, a wrong
    import) without deleting it."""
    period = Period.parse(start_date, end_date, default=Period(OPEN_START, OPEN_END))
    query = simple_scope_query(company_id, user_id)
    entries = await db.payroll_entries.find(
        query, {"_id": 0, "period_month": 1, "period_year": 1, "total_employer_cost": 1, "counted_in_expenses": 1}
    ).to_list(ALL_ROWS)

    total = 0.0
    for e in entries:
        if e.get("counted_in_expenses") is False:
            continue
        share = period.month_share(int(e["period_year"]), int(e["period_month"]))
        if share:
            total += (e.get("total_employer_cost") or 0) * share
    if include_wages:
        total += await schedule_wages_for_period(company_id, user_id, period)
    return total


async def schedule_wages_for_period(company_id: Optional[str], user_id: str, period: Period) -> float:
    """Wages paid through Work Schedule for the days of the period - on the
    days actually worked, not spread like a monthly salary."""
    rows = await db.expenses.aggregate([
        {"$match": {**simple_scope_query(company_id, user_id), "kind": SCHEDULE_WAGES, "date": period.text_filter()}},
        {"$group": {"_id": None, "total": {"$sum": "$amount"}}},
    ]).to_list(ALL_ROWS)
    return float(rows[0].get("total") or 0) if rows else 0.0


async def schedule_wages_by_day(company_id: Optional[str], user_id: str, period: Period) -> Dict[str, float]:
    rows = await db.expenses.aggregate([
        {"$match": {**simple_scope_query(company_id, user_id), "kind": SCHEDULE_WAGES, "date": period.text_filter()}},
        {"$group": {"_id": "$date", "total": {"$sum": "$amount"}}},
    ]).to_list(ALL_ROWS)
    return {str(row["_id"])[:10]: float(row.get("total") or 0) for row in rows if row.get("_id")}

# ===================== OFFICIAL HOLIDAYS / РАБОТА НА ПРАЗНИЦИ И ОТПУСКИ =====================
# Tracks which employees worked on an official Bulgarian public holiday
# (extra-pay entitlement under Чл. 262 КТ) and employee leave (paid/unpaid/
# sick), so an accountant can pull a list for a period to attach to the
# required company documents. The holiday calendar itself isn't stored -
# it's computed on demand from the fixed statutory dates plus the movable
# Orthodox Easter ones, so it never goes stale across years.

# The 9 fixed dates eligible for the Чл. 154, ал. 2 КТ weekend-shift rule
# (Гергьовден/6 май is a public holiday but is NOT on this list in the
# Labor Code, so it never shifts).
_BG_FIXED_HOLIDAYS = [
    (1, 1, "Нова година"),
    (3, 3, "Ден на Освобождението на България"),
    (5, 1, "Ден на труда и на международната работническа солидарност"),
    (5, 6, "Гергьовден, Ден на храбростта и на Българската армия"),
    (5, 24, "Ден на българската просвета и култура и на славянската писменост"),
    (9, 6, "Ден на Съединението"),
    (9, 22, "Ден на Независимостта на България"),
    (12, 24, "Бъдни вечер"),
    (12, 25, "Рождество Христово"),
    (12, 26, "Втори ден на Коледа"),
]
_BG_SHIFT_ELIGIBLE = {(m, d) for (m, d, _) in _BG_FIXED_HOLIDAYS if (m, d) != (5, 6)}

def _orthodox_easter(year: int) -> date:
    """Orthodox (Julian-calendar) Easter Sunday, converted to the Gregorian
    date - Meeus' Julian algorithm plus the +13 day Julian/Gregorian offset
    (valid 1900-2099, comfortably covering this app's lifetime)."""
    a = year % 4
    b = year % 7
    c = year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month = (d + e + 114) // 31
    day = (d + e + 114) % 31 + 1
    julian_easter = date(year, month, day)
    return julian_easter + timedelta(days=13)

def get_bulgarian_public_holidays(year: int) -> List[dict]:
    """Official non-working days for a civil year: the fixed statutory
    dates, the 4 Orthodox-Easter-based ones, and the Чл. 154, ал. 2 КТ
    weekend-shift day for any eligible fixed date that lands on a weekend.
    This is a best-effort calculation, not a substitute for the accountant
    checking the official government-published list for edge cases."""
    holidays = []
    for month, day, name in _BG_FIXED_HOLIDAYS:
        d = date(year, month, day)
        holidays.append({"date": d.isoformat(), "name": name})
        if (month, day) in _BG_SHIFT_ELIGIBLE and d.weekday() in (5, 6):  # Sat=5, Sun=6
            shift_days = 2 if d.weekday() == 5 else 1
            shift_date = d + timedelta(days=shift_days)
            holidays.append({
                "date": shift_date.isoformat(),
                "name": f"{name} (почивен ден по чл. 154, ал. 2 КТ)"
            })

    easter = _orthodox_easter(year)
    for offset, name in [(-2, "Велики петък"), (-1, "Велика събота"), (0, "Великден"), (1, "Велики понеделник")]:
        d = easter + timedelta(days=offset)
        holidays.append({"date": d.isoformat(), "name": name})

    # Two adjacent statutory dates (e.g. 25/26 December) can both fall on a
    # weekend and independently shift to the SAME following weekday - merge
    # those into one entry instead of listing the same date twice.
    merged: dict = {}
    for h in holidays:
        if h["date"] in merged:
            merged[h["date"]] = merged[h["date"]] + " / " + h["name"]
        else:
            merged[h["date"]] = h["name"]
    result = [{"date": d, "name": n} for d, n in merged.items()]
    result.sort(key=lambda h: h["date"])
    return result

def _holiday_name_for_date(date_str: str) -> Optional[str]:
    year = int(date_str[:4])
    for h in get_bulgarian_public_holidays(year):
        if h["date"] == date_str:
            return h["name"]
    return None


class EmployeeHolidayWork(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    # Who entered it - a business with no company record is scoped by it.
    user_id: Optional[str] = None
    employee_id: str
    employee_name: str  # snapshot - survives the employee being renamed/deactivated later
    date: str  # YYYY-MM-DD, must be an official holiday
    holiday_name: str  # snapshot of which holiday this was, at creation time
    note: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class EmployeeHolidayWorkCreate(BaseModel):
    employee_id: str
    date: str
    note: Optional[str] = None

class LeaveType(str, Enum):
    PAID = "paid"        # Платена
    UNPAID = "unpaid"    # Неплатена
    SICK = "sick"         # Болнична

class SickReason(str, Enum):
    """Why the sick-leave sheet was issued - what the accountant needs to
    know who pays what. Never the diagnosis: the employer needs no health
    details, and the program keeps none."""
    ILLNESS = "illness"              # Общо заболяване
    WORK_ACCIDENT = "work_accident"  # Трудова злополука
    OCCUPATIONAL = "occupational"    # Професионална болест
    FAMILY_CARE = "family_care"      # Гледане на болен член от семейството
    MATERNITY = "maternity"          # Бременност и раждане
    OTHER = "other"                  # Друго

class EmployeeLeave(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    # Who entered it - a business with no company record is scoped by it.
    user_id: Optional[str] = None
    employee_id: str
    employee_name: str
    leave_type: LeaveType
    start_date: str
    end_date: str
    note: Optional[str] = None
    # A sick leave's sheet, as the employer gets it: its number, the reason
    # and whether it continues an earlier sheet (only for sick leave).
    sheet_number: Optional[str] = None
    sick_reason: Optional[SickReason] = None
    is_continuation: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class EmployeeLeaveCreate(BaseModel):
    employee_id: str
    leave_type: LeaveType
    start_date: str
    end_date: str
    note: Optional[str] = None
    sheet_number: Optional[str] = Field(default=None, max_length=30)
    sick_reason: Optional[SickReason] = None
    is_continuation: bool = False

class EmployeeLeaveUpdate(BaseModel):
    """A leave entry corrected: what is sent changes (the employee stays)."""
    leave_type: Optional[LeaveType] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    note: Optional[str] = None
    sheet_number: Optional[str] = Field(default=None, max_length=30)
    sick_reason: Optional[SickReason] = None
    is_continuation: Optional[bool] = None

class LeaveSettingsUpdate(BaseModel):
    """An employee's paid leave: days a year, and the unused days carried
    into a year (from the years before the program knew them)."""
    annual_leave_days: Optional[float] = Field(default=None, ge=0, le=365)
    carryover_year: Optional[int] = Field(default=None, ge=2000, le=2100)
    carryover_days: Optional[float] = Field(default=None, ge=0, le=365)


def leave_working_days(start: date, end: date) -> int:
    """Working days from start to end, both included: paid leave is counted
    in them (Monday to Friday, not an official holiday, its moved days off
    included)."""
    holidays: Dict[int, set] = {}
    count = 0
    day = start
    while day <= end:
        if day.weekday() < 5:
            if day.year not in holidays:
                holidays[day.year] = {h["date"] for h in get_bulgarian_public_holidays(day.year)}
            if day.isoformat() not in holidays[day.year]:
                count += 1
        day += timedelta(days=1)
    return count


def _leave_entitlement(employee: dict, year: int) -> float:
    """The year's paid leave: the days a year, in proportion to the part
    of the year employed in the year of hiring."""
    annual = float(employee.get("annual_leave_days", 20) or 0)
    hired = business_day(employee.get("hire_date")) if employee.get("hire_date") else None
    if hired is None or hired.year < year:
        return annual
    if hired.year > year:
        return 0.0
    year_days = (date(year, 12, 31) - date(year, 1, 1)).days + 1
    employed = (date(year, 12, 31) - hired).days + 1
    return float(round(annual * employed / year_days))


def employee_leave_balance(employee: dict, paid_leave: List[dict], year: int, today: date) -> Dict[str, Any]:
    """An employee's paid leave in a year: carried over, the year's own
    days, used (to today), planned (booked later) and what remains. The
    unused days of a year carry into the next."""
    def used_in(y: int) -> Dict[str, int]:
        first, last = date(y, 1, 1), date(y, 12, 31)
        taken = planned = 0
        for entry in paid_leave:
            start, end = business_day(entry.get("start_date")), business_day(entry.get("end_date"))
            if not start or not end:
                continue
            start, end = max(start, first), min(end, last)
            if start > end:
                continue
            if end <= today:
                taken += leave_working_days(start, end)
            elif start > today:
                planned += leave_working_days(start, end)
            else:
                taken += leave_working_days(start, today)
                planned += leave_working_days(today + timedelta(days=1), end)
        return {"used": taken, "planned": planned}

    # Counted from the year whose carried days were entered - else from the
    # year the program began keeping this employee (or the hiring, if
    # later): what was used before it is not known, so nothing is assumed
    # unused (before, someone hired years ago showed a hundred days left).
    carry = employee.get("leave_carryover") or {}
    hired = business_day(employee.get("hire_date")) if employee.get("hire_date") else None
    created = employee.get("created_at")
    kept_from = created.year if isinstance(created, datetime) else (
        int(str(created)[:4]) if str(created or "")[:4].isdigit() else year
    )
    first_year = int(carry["year"]) if carry.get("year") else max(kept_from, hired.year if hired else kept_from)
    carried = float(carry.get("days") or 0) if carry.get("year") else 0.0
    for y in range(first_year, year):
        spent = used_in(y)
        carried = max(carried + _leave_entitlement(employee, y) - spent["used"] - spent["planned"], 0.0)
    if year < first_year:
        carried = 0.0
    entitlement = _leave_entitlement(employee, year)
    spent = used_in(year)
    return {
        "employee_id": employee["id"], "employee_name": employee.get("name"), "year": year,
        "annual_leave_days": float(employee.get("annual_leave_days", 20) or 0),
        "carried_over": round(carried, 1), "entitlement": round(entitlement, 1),
        "used": spent["used"], "planned": spent["planned"],
        "remaining": round(carried + entitlement - spent["used"] - spent["planned"], 1),
    }


async def _get_employee_for_company(employee_id: str, company_id: Optional[str], current_user: User) -> dict:
    query = simple_scope_query(company_id, current_user.user_id, id=employee_id)
    employee = await db.employees.find_one(query, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    return employee


# ===================== WORK SCHEDULE / РАБОТЕН ГРАФИК =====================
# A shift is assigned to a real team-member account (user_id - someone who
# can log in and see "their own shifts"), not to the separate payroll-only
# Employee record above, which doesn't require a login at all. The two are
# cross-referenced only for the leave-conflict check, via Employee's
# optional linked_user_id.

WORK_SHIFT_REPEAT_PATTERNS = ("none", "daily", "weekly", "monthly")
# A recurring series must still end somewhere - "repeat every Monday
# forever" has no natural stopping point to show a manager, and an
# unbounded series would make every future query scan further back in
# time for no benefit. Capped well past repeat_until so a reasonable
# multi-month schedule is never silently truncated.
WORK_SHIFT_MAX_HORIZON_DAYS = 400

class WorkShiftCreate(BaseModel):
    user_id: str
    date: str  # "YYYY-MM-DD" - the anchor date (first/only occurrence)
    start_time: str  # "HH:MM"
    end_time: str  # "HH:MM" - may be earlier than start_time for an overnight shift
    repeat_pattern: str = "none"  # "none" | "daily" | "weekly" | "monthly"
    repeat_until: Optional[str] = None  # required when repeat_pattern != "none"
    hourly_rate: Optional[float] = None
    note: Optional[str] = None

class WorkShiftUpdate(BaseModel):
    date: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    repeat_pattern: Optional[str] = None
    repeat_until: Optional[str] = None
    hourly_rate: Optional[float] = None
    note: Optional[str] = None

class WorkShift(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    user_id: str
    created_by: str
    date: str
    start_time: str
    end_time: str
    repeat_pattern: str = "none"
    repeat_until: Optional[str] = None
    hourly_rate: Optional[float] = None
    note: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

def _shift_hours(start_time: str, end_time: str) -> float:
    """Duration of one occurrence in hours. end_time < start_time means an
    overnight shift (e.g. 22:00-06:00), not a negative-length mistake.

    Not rounded: 08:50-14:00 is 5 h 10 min, 5.1666... h. Rounded to 5.17 h
    it was paid 20,68 € at 4 € an hour instead of 20,67 € - every amount
    from hours is rounded once, at the end, to the cent (services/money)."""
    sh, sm = (int(x) for x in start_time.split(":"))
    eh, em = (int(x) for x in end_time.split(":"))
    minutes = (eh * 60 + em) - (sh * 60 + sm)
    if minutes <= 0:
        minutes += 24 * 60
    return minutes / 60

def _expand_shift_occurrences(shift: dict, range_start: str, range_end: str) -> List[str]:
    """Concrete calendar dates (within [range_start, range_end]) this shift
    template actually falls on. A 'none' shift occurs exactly once, on its
    own date. A recurring one repeats daily/weekly/monthly from that date
    up to repeat_until (or the query window's end, whichever is sooner -
    and never past WORK_SHIFT_MAX_HORIZON_DAYS out, regardless of
    repeat_until, so one series can't make a single list call scan years
    of dates)."""
    anchor = date.fromisoformat(shift["date"])
    window_start = date.fromisoformat(range_start)
    window_end = date.fromisoformat(range_end)
    series_end = min(window_end, anchor + timedelta(days=WORK_SHIFT_MAX_HORIZON_DAYS))
    if shift.get("repeat_until"):
        series_end = min(series_end, date.fromisoformat(shift["repeat_until"]))

    pattern = shift.get("repeat_pattern", "none")
    if pattern == "none":
        return [anchor.isoformat()] if window_start <= anchor <= window_end else []

    occurrences = []
    cursor = anchor
    while cursor <= series_end:
        if cursor >= window_start:
            occurrences.append(cursor.isoformat())
        if pattern == "daily":
            cursor = cursor + timedelta(days=1)
        elif pattern == "weekly":
            cursor = cursor + timedelta(days=7)
        elif pattern == "monthly":
            y, m = _ym_add(cursor.year, cursor.month, 1)
            # Same 1-28 simplification RecurringExpense's day_of_month
            # already relies on, to sidestep "Feb 30th" overflow.
            cursor = date(y, m, min(anchor.day, 28))
        else:
            break
    return occurrences

async def _leave_conflict_for(company_id: Optional[str], user_id: str, occ_date: str) -> Optional[dict]:
    """Whether this person already has recorded leave covering occ_date -
    the person their schedule key names (services/people: their account,
    or their own record when they have none); None when there is none."""
    if not company_id:
        return None
    employee = await people_service.person_for_key(db, company_id, user_id)
    if not employee:
        return None
    return await db.employee_leave.find_one(
        {"company_id": company_id, "employee_id": employee["id"], "start_date": {"$lte": occ_date}, "end_date": {"$gte": occ_date}},
        {"_id": 0},
    )

# A correction to ONE occurrence's hours/pay - e.g. the employee actually
# left early, or the manager and employee disagree on the scheduled time
# and settle on a different figure. Deliberately separate from WorkShift
# itself: editing the shift template changes the PLAN (and every future
# occurrence with it), while an adjustment corrects what actually
# happened on one specific date, without touching the plan or any other
# occurrence of a recurring series. At most one per (shift_id, date) -
# re-adjusting the same date replaces the previous correction rather than
# stacking a second one.
class ShiftAdjustmentCreate(BaseModel):
    actual_hours: float
    actual_hourly_rate: Optional[float] = None  # None keeps the shift's own rate
    reason: str  # required - this exists for disputes, so every correction must say why

class ShiftAdjustment(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    shift_id: str
    user_id: str
    date: str
    actual_hours: float
    actual_hourly_rate: Optional[float] = None
    reason: str
    adjusted_by: str
    adjusted_by_name: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Work Schedule's hours*rate estimate is deliberately NOT counted in
# business expenses automatically (unlike the formal payroll entries
# above) - the owner/manager decides WHEN that money has actually gone
# out, by explicitly marking a period as paid. That action creates a
# real off-book expense (same `expenses` collection /statistics/summary
# already totals) and records this marker so the same period can't be
# paid twice and the UI can show what's already been settled.
class SchedulePaymentCreate(BaseModel):
    user_id: str
    period_start: str  # "YYYY-MM-DD"
    period_end: str
    # Paying hours to someone whose formal payroll already covers the same
    # month needs an explicit yes (answered 428 otherwise).
    confirm_double_pay: bool = False

class SchedulePayment(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    user_id: str
    user_name: str
    period_start: str
    period_end: str
    total_hours: float
    amount: float
    expense_id: str  # the first of the resulting db.expenses records (older payments: the only one)
    # One wages record per day worked; deleting the payment removes them all.
    expense_ids: List[str] = []
    paid_by: str
    paid_by_name: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Private, manager-only performance notes on a team member - never shown to
# the team member themselves (unlike everything else in the app, which is
# either self-facing or openly shared across the team). Any manager
# (manage_budget) can add one; only the person who wrote a note can delete
# it, so one manager's assessment can't be silently erased by another.
TEAM_NOTE_TYPES = ("positive", "negative")

class TeamNoteCreate(BaseModel):
    user_id: str
    note_type: str  # "positive" | "negative"
    text: str

class TeamNote(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    user_id: str
    note_type: str
    text: str
    created_by: str
    created_by_name: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))





# ===================== FIXED ASSETS / ДЪЛГОТРАЙНИ АКТИВИ (ДМА) =====================

class AssetCategory(str, Enum):
    CAT_I = "cat_i"       # Сгради, съоръжения, предавателни устройства
    CAT_II = "cat_ii"     # Машини, производствено оборудване, апаратура
    CAT_III = "cat_iii"   # Превозни средства (без леки автомобили), пътни настилки
    CAT_IV = "cat_iv"     # Компютри, периферни устройства, софтуер
    CAT_V = "cat_v"       # Леки автомобили
    CAT_VI = "cat_vi"     # Активи с ограничен срок на ползване по договор/закон
    CAT_VII = "cat_vii"   # Други амортизируеми активи

# Максимални годишни данъчни амортизационни норми по чл. 55 ЗКПО
ASSET_CATEGORY_INFO: Dict[str, Dict[str, Any]] = {
    "cat_i": {"label": "Категория I – Сгради, съоръжения, предавателни устройства", "max_rate": 4.0},
    "cat_ii": {"label": "Категория II – Машини, производствено оборудване, апаратура", "max_rate": 30.0},
    "cat_iii": {"label": "Категория III – Превозни средства (без леки автомобили), пътни настилки", "max_rate": 10.0},
    "cat_iv": {"label": "Категория IV – Компютри, периферни устройства, софтуер", "max_rate": 50.0},
    "cat_v": {"label": "Категория V – Леки автомобили", "max_rate": 25.0},
    # Category VI's real legal cap is 100% / срока по договор или закон в
    # години - различен за всеки конкретен актив (напр. 2-годишен лиценз ->
    # 50%, 10-годишна концесия -> 10%), затова 33.33% тук е само предложен
    # ориентир (приема се 3-годишен срок), не наложен таван - виж validation
    # в create_asset/update_asset, което нарочно не го налага за тази категория.
    "cat_vi": {"label": "Категория VI – Активи с ограничен срок на ползване по договор/закон (нормата = 100% / срока в години)", "max_rate": 33.33},
    "cat_vii": {"label": "Категория VII – Други амортизируеми активи", "max_rate": 15.0},
}

# Праг на същественост за данъчен дълготраен материален актив по чл. 50 ЗКПО
# (700 лв., конвертирани към еврото по фиксирания курс 1.95583)
ASSET_LOW_VALUE_THRESHOLD_EUR = 357.93

class AssetStatus(str, Enum):
    ACTIVE = "active"
    FULLY_DEPRECIATED = "fully_depreciated"
    DISPOSED = "disposed"

class FixedAsset(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    company_id: Optional[str] = None
    inventory_number: str
    name: str
    category: AssetCategory
    acquisition_date: str   # YYYY-MM-DD, дата на придобиване
    in_service_date: str    # YYYY-MM-DD, дата на въвеждане в експлоатация
    acquisition_value: float
    annual_depreciation_rate_percent: float
    responsible_person: Optional[str] = None  # материално отговорно лице
    image_base64: Optional[str] = None
    notes: Optional[str] = None
    # The purchase invoice: while linked, that invoice is not an expense of
    # its day (the asset is expensed by its depreciation), VAT still counts.
    invoice_id: Optional[str] = None
    invoice_label: Optional[str] = None
    status: AssetStatus = AssetStatus.ACTIVE
    disposal_date: Optional[str] = None
    disposal_reason: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    monthly_depreciation: float = 0
    accumulated_depreciation: float = 0
    net_book_value: float = 0

class FixedAssetCreate(BaseModel):
    name: str
    category: AssetCategory
    acquisition_date: str
    in_service_date: str
    acquisition_value: float = Field(gt=0)
    annual_depreciation_rate_percent: Optional[float] = Field(default=None, gt=0, le=100)  # ако липсва, взима се максималната норма за категорията
    responsible_person: Optional[str] = None
    image_base64: Optional[str] = None
    notes: Optional[str] = None
    invoice_id: Optional[str] = None

class FixedAssetUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[AssetCategory] = None
    acquisition_date: Optional[str] = None
    in_service_date: Optional[str] = None
    acquisition_value: Optional[float] = Field(default=None, gt=0)
    annual_depreciation_rate_percent: Optional[float] = Field(default=None, gt=0, le=100)
    responsible_person: Optional[str] = None
    image_base64: Optional[str] = None
    notes: Optional[str] = None
    # "" unlinks the purchase invoice; None leaves the link as it is.
    invoice_id: Optional[str] = None

class AssetDisposeRequest(BaseModel):
    disposal_date: str
    disposal_reason: Optional[str] = None

def _ym_add(year: int, month: int, delta: int) -> tuple:
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1

def _ym_diff(y1: int, m1: int, y2: int, m2: int) -> int:
    return (y2 * 12 + m2) - (y1 * 12 + m1)

def get_asset_depreciation_start_ym(in_service_date: str) -> tuple:
    """Данъчната/счетоводната амортизация започва от началото на месеца,
    следващ месеца на въвеждане в експлоатация (чл. 58 ЗКПО)."""
    d = datetime.fromisoformat(in_service_date[:10])
    return _ym_add(d.year, d.month, 1)

def compute_asset_monthly_depreciation(acquisition_value: float, annual_rate_percent: float) -> float:
    return acquisition_value * (annual_rate_percent / 100) / 12

def get_asset_depreciation_for_month(asset: dict, year: int, month: int) -> float:
    """Линейна (равномерна) амортизация за конкретен месец, автоматично
    спряна при достигане на пълната стойност на актива или при бракуване."""
    start_y, start_m = get_asset_depreciation_start_ym(asset["in_service_date"])
    if (year, month) < (start_y, start_m):
        return 0.0
    if asset.get("status") == "disposed" and asset.get("disposal_date"):
        dd = datetime.fromisoformat(asset["disposal_date"][:10])
        if (year, month) > (dd.year, dd.month):
            return 0.0
    monthly = compute_asset_monthly_depreciation(asset["acquisition_value"], asset["annual_depreciation_rate_percent"])
    if monthly <= 0:
        return 0.0
    elapsed = _ym_diff(start_y, start_m, year, month) + 1
    accumulated_before = monthly * (elapsed - 1)
    if accumulated_before >= asset["acquisition_value"]:
        return 0.0
    remaining = asset["acquisition_value"] - accumulated_before
    return round(min(monthly, remaining), 2)

def get_asset_accumulated_depreciation(asset: dict, as_of_year: int, as_of_month: int) -> float:
    start_y, start_m = get_asset_depreciation_start_ym(asset["in_service_date"])
    if (as_of_year, as_of_month) < (start_y, start_m):
        return 0.0
    monthly = compute_asset_monthly_depreciation(asset["acquisition_value"], asset["annual_depreciation_rate_percent"])
    end_y, end_m = as_of_year, as_of_month
    if asset.get("status") == "disposed" and asset.get("disposal_date"):
        dd = datetime.fromisoformat(asset["disposal_date"][:10])
        if (dd.year, dd.month) < (end_y, end_m):
            end_y, end_m = dd.year, dd.month
    elapsed = max(0, _ym_diff(start_y, start_m, end_y, end_m) + 1)
    accumulated = monthly * elapsed
    return round(min(accumulated, asset["acquisition_value"]), 2)

def enrich_asset_with_depreciation(asset: dict) -> dict:
    now = today_local()
    accumulated = get_asset_accumulated_depreciation(asset, now.year, now.month)
    net_book_value = round(asset["acquisition_value"] - accumulated, 2)
    asset["monthly_depreciation"] = round(compute_asset_monthly_depreciation(asset["acquisition_value"], asset["annual_depreciation_rate_percent"]), 2)
    asset["accumulated_depreciation"] = accumulated
    asset["net_book_value"] = net_book_value
    if asset.get("status") != "disposed" and net_book_value <= 0.005:
        asset["status"] = "fully_depreciated"
    return asset

async def next_asset_inventory_number(company_id: Optional[str], user_id: str) -> str:
    scope = company_id or f"user:{user_id}"
    counter_id = f"asset_{scope}"
    result: Dict[str, Any] = await db.counters.find_one_and_update(
        {"_id": counter_id},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True
    )
    return f"ДМА-{result['seq']:04d}"








async def get_depreciation_cost_for_period(company_id: Optional[str], user_id: str, start_date: Any, end_date: Any) -> float:
    """Depreciation of every asset for the period - each month's charge by
    the share of its days the period covers, like payroll above. Months run
    from the asset's first depreciation month to its disposal, or to the
    current month."""
    period = Period.parse(start_date, end_date, default=Period(OPEN_START, OPEN_END))
    query = simple_scope_query(company_id, user_id)
    assets = await db.assets.find(query, {"_id": 0}).to_list(ALL_ROWS)
    if not assets:
        return 0.0

    today = today_local()
    first_month = (period.start.year, period.start.month)
    last_month = (period.end.year, period.end.month)
    total = 0.0
    for asset in assets:
        start_y, start_m = get_asset_depreciation_start_ym(asset["in_service_date"])
        if asset.get("status") == "disposed" and asset.get("disposal_date"):
            dd = datetime.fromisoformat(asset["disposal_date"][:10])
            end_y, end_m = dd.year, dd.month
        else:
            end_y, end_m = today.year, today.month

        y, m = max((start_y, start_m), first_month)
        while (y, m) <= min((end_y, end_m), last_month):
            total += get_asset_depreciation_for_month(asset, y, m) * period.month_share(y, m)
            y, m = _ym_add(y, m, 1)

    return round(total, 2)

# ===================== TEAM COLLABORATION (CALENDAR + MESSAGES + PUSH) =====================
# A shared calendar and messaging system for the owner/manager/accountant
# trio to coordinate (see the "team_collaboration" permission above) - a
# personal+shared calendar, one company-wide chat channel plus 1:1 direct
# messages, and Web Push so a new message/reminder shows up in the phone's
# own notification tray even with the app closed. Everything here is plain
# REST + polling (no websockets) to match the rest of this codebase and
# avoid a persistent-connection auth story of its own - see push_service.py
# for the actual browser-push delivery.

async def get_team_members(company_id: str) -> List[dict]:
    """Company members who currently hold team_collaboration - same
    active-company + accountant-membership union as GET /auth/users, since
    an accountant's ACTIVE company (and thus their live permissions) can be
    a different client than this one."""
    users = await db.users.find(
        {"company_id": company_id},
        {"_id": 0, "user_id": 1, "name": 1, "picture": 1, "role": 1, "permissions": 1, "permissions_schema_version": 1}
    ).to_list(1000)
    members = []
    existing_ids = set()
    for u in users:
        existing_ids.add(u["user_id"])
        if "team_collaboration" in effective_permissions(u):
            members.append({"user_id": u["user_id"], "name": u["name"], "picture": u.get("picture"), "role": u.get("role")})

    accountant_memberships = await db.company_memberships.find(
        {"company_id": company_id, "role": "accountant"},
        {"_id": 0, "user_id": 1, "permissions": 1}
    ).to_list(1000)
    membership_permissions = {
        m["user_id"]: (m.get("permissions") or resolve_permissions("accountant", None))
        for m in accountant_memberships
    }
    extra_ids = [uid for uid in membership_permissions if uid not in existing_ids]
    if extra_ids:
        extra_users = await db.users.find(
            {"user_id": {"$in": extra_ids}},
            {"_id": 0, "user_id": 1, "name": 1, "picture": 1}
        ).to_list(1000)
        for u in extra_users:
            if "team_collaboration" in membership_permissions.get(u["user_id"], []):
                members.append({"user_id": u["user_id"], "name": u["name"], "picture": u.get("picture"), "role": "accountant"})
    return members

def _team_channel_id(company_id: str) -> str:
    return f"team:{company_id}"

async def get_conversation_recipients(current_user: User, conversation_id: str) -> List[str]:
    """Authorizes current_user's access to conversation_id and returns the
    OTHER participants' user_ids (i.e. who to notify on a new message).
    Raises 404 if the conversation doesn't exist / isn't this company's,
    403 if it exists but current_user isn't a participant."""
    if conversation_id == _team_channel_id(current_user.company_id or ""):
        members = await get_team_members(current_user.company_id or "")
        return [m["user_id"] for m in members if m["user_id"] != current_user.user_id]

    conversation = await db.dm_conversations.find_one(
        {"id": conversation_id, "company_id": current_user.company_id}, {"_id": 0}
    )
    if not conversation:
        raise HTTPException(status_code=404, detail="Разговорът не е намерен")
    if current_user.user_id not in conversation["participant_ids"]:
        raise HTTPException(status_code=403, detail="Нямате достъп до този разговор")
    return [uid for uid in conversation["participant_ids"] if uid != current_user.user_id]

async def get_or_create_dm_conversation(company_id: str, user_a: str, user_b: str) -> str:
    participant_ids = sorted([user_a, user_b])
    existing = await db.dm_conversations.find_one(
        {"company_id": company_id, "participant_ids": participant_ids}, {"_id": 0, "id": 1}
    )
    if existing:
        return existing["id"]
    conversation_id = str(uuid.uuid4())
    await db.dm_conversations.insert_one({
        "id": conversation_id,
        "company_id": company_id,
        "participant_ids": participant_ids,
        "created_at": datetime.now(timezone.utc),
    })
    return conversation_id

async def notify_new_message(conversation_id: str, sender: User, text: str, recipient_ids: List[str]):
    if conversation_id == _team_channel_id(sender.company_id or ""):
        title = "Екипен чат"
    else:
        title = sender.name
    body = f"{sender.name}: {text[:120]}" if title == "Екипен чат" else text[:120]
    await push_service.send_to_users(
        db, recipient_ids, title=title, body=body,
        data={"type": "message", "conversation_id": conversation_id},
    )

class CalendarEventCreate(BaseModel):
    title: str
    description: Optional[str] = None
    event_date: str  # "YYYY-MM-DD"
    event_time: Optional[str] = None  # "HH:MM"
    visibility: str = "personal"  # "personal" | "shared"
    reminder_minutes_before: Optional[int] = None

class CalendarEventUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    event_date: Optional[str] = None
    event_time: Optional[str] = None
    visibility: Optional[str] = None
    reminder_minutes_before: Optional[int] = None

class CalendarEvent(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    company_id: str
    creator_id: str
    creator_name: str
    title: str
    description: Optional[str] = None
    event_date: str
    event_time: Optional[str] = None
    visibility: str = "personal"
    reminder_minutes_before: Optional[int] = None
    reminder_sent: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))











class PushSubscriptionIn(BaseModel):
    endpoint: str
    keys: Dict[str, str]



# ===================== IN-APP FEEDBACK =====================

class FeedbackCreate(BaseModel):
    message: str = Field(..., min_length=3, max_length=2000)
    is_anonymous: bool = False



async def _calendar_reminder_tick(now: Optional[datetime] = None):
    """One pass over due-and-unsent calendar reminders. Split out from the
    loop below so a test can call it directly without sleeping."""
    now = now or datetime.now(timezone.utc)
    candidates = await db.calendar_events.find(
        {"reminder_minutes_before": {"$ne": None}, "reminder_sent": {"$ne": True}}, {"_id": 0}
    ).to_list(500)
    for ev in candidates:
        try:
            # The time someone types for an event is the business's local
            # time - before, it was read as UTC and a 10:00 reminder came
            # two or three hours late.
            event_dt = datetime.fromisoformat(f"{ev['event_date']}T{ev.get('event_time') or '09:00'}:00").replace(tzinfo=BUSINESS_TZ)
        except ValueError:
            continue
        remind_at = event_dt - timedelta(minutes=ev["reminder_minutes_before"])
        if remind_at <= now:
            when = ev["event_date"] + (f" {ev['event_time']}" if ev.get("event_time") else "")
            await push_service.send_to_user(
                db, ev["creator_id"],
                title=f"Напомняне: {ev['title']}",
                body=when,
                data={"type": "calendar", "event_id": ev["id"]},
            )
            await db.calendar_events.update_one({"id": ev["id"]}, {"$set": {"reminder_sent": True}})

async def _calendar_reminder_loop():
    await error_log.run_job(db, "calendar_reminders", _calendar_reminder_tick, JOB_INTERVALS["calendar_reminders"])

async def start_calendar_reminder_loop():
    # In-process only - if this dyno is asleep (free-tier idle scale-down) a
    # reminder simply fires on the next request that wakes it instead of
    # exactly on time. Acceptable for a first release; a dedicated cron
    # hitting a small internal endpoint would be the fix if exact timing
    # ever matters more than "eventually, once the app is open again".
    asyncio.create_task(_calendar_reminder_loop())

async def _budget_alert_tick():
    """Pushes a real phone notification the moment a company crosses its
    monthly budget's alert threshold (and again, separately, if it goes on
    to exceed the budget entirely) - unlike the in-app price-change alerts,
    nobody has to have the app open to find out. Each of the two crossings
    fires at most once per month per company: alert_sent/exceeded_sent on
    the budget document (reset whenever the limit/threshold itself changes,
    see create_budget) is the dedupe, exactly like calendar's reminder_sent.

    Exposed as its own tick function (called from the loop below) so a test
    can call it directly without sleeping.

    Each member is written with their own figures - what they may not see
    (off-book expenses, the payroll) is out of them, as out of their screen -
    and alerted once their own figures cross: alert_sent_to/exceeded_sent_to
    hold who has been (the old alert_sent/exceeded_sent - sent to everyone
    of that time)."""
    current_month = today_local().strftime("%Y-%m")
    budgets = await db.budgets.find({"month": current_month}, {"_id": 0}).to_list(1000)

    for budget in budgets:
        company_id = budget["company_id"]
        members = await company_members_with(company_id, "manage_budget")
        if not members:
            continue
        everyone = [member["user_id"] for member in members]
        alerted = set(budget.get("alert_sent_to") or (everyone if budget.get("alert_sent") else []))
        exceeded = set(budget.get("exceeded_sent_to") or (everyone if budget.get("exceeded_sent") else []))
        statuses: Dict[tuple, Optional[dict]] = {}
        to_send: Dict[tuple, Dict[str, List[str]]] = {}
        for member in members:
            visibility = visibility_from_permissions(sanitize_user(member).get("permissions"))
            key = (visibility["off_book_expenses"], visibility["payroll"])
            if key not in statuses:
                statuses[key] = await compute_budget_status(company_id, current_month, visibility)
            status = statuses[key]
            if not status:
                continue
            user_id = member["user_id"]
            if status["is_exceeded"] and user_id not in exceeded:
                to_send.setdefault(key, {"exceeded": [], "alert": []})["exceeded"].append(user_id)
            elif status["is_alert"] and not status["is_exceeded"] and user_id not in alerted:
                to_send.setdefault(key, {"exceeded": [], "alert": []})["alert"].append(user_id)

        for key, groups in to_send.items():
            status = statuses[key]
            if not status:
                continue
            if groups["exceeded"]:
                await push_service.send_to_users(
                    db, groups["exceeded"],
                    title="Бюджетът е надхвърлен",
                    body=(
                        f"Разходите за {current_month} вече са {fmt_eur(status['total_spent'])} - "
                        f"над лимита от {fmt_eur(status['expense_limit'])}."
                    ),
                    data={"type": "budget", "month": current_month},
                )
                exceeded.update(groups["exceeded"])
                alerted.update(groups["exceeded"])
            if groups["alert"]:
                await push_service.send_to_users(
                    db, groups["alert"],
                    title="Приближавате бюджетния лимит",
                    body=(
                        f"Разходите за {current_month} достигнаха {status['percent_used']:.0f}% "
                        f"от лимита от {fmt_eur(status['expense_limit'])}."
                    ),
                    data={"type": "budget", "month": current_month},
                )
                alerted.update(groups["alert"])
        if to_send:
            await db.budgets.update_one(
                {"company_id": company_id, "month": current_month},
                {"$set": {
                    "alert_sent_to": sorted(alerted), "exceeded_sent_to": sorted(exceeded),
                    # Sent to everyone who manages the budget now.
                    "alert_sent": set(everyone) <= alerted, "exceeded_sent": set(everyone) <= exceeded,
                }},
            )

async def _budget_alert_loop():
    # Hourly is plenty for a monthly threshold - unlike a calendar
    # reminder, there's no "exact minute" to hit.
    await error_log.run_job(db, "budget_alerts", _budget_alert_tick, JOB_INTERVALS["budget_alerts"])

async def start_budget_alert_loop():
    asyncio.create_task(_budget_alert_loop())


async def _backup_email_tick():
    from routers.backup import send_monthly_backup_emails
    await send_monthly_backup_emails()


async def _backup_email_loop():
    await error_log.run_job(db, "backup_email", _backup_email_tick, JOB_INTERVALS["backup_email"])


async def start_backup_email_loop():
    """The owner's monthly copy of the data by email, for whoever asked
    for it (routers/backup)."""
    if EMAIL_FEATURES_ENABLED:
        asyncio.create_task(_backup_email_loop())


async def _daily_backup_tick():
    from routers.backup import run_daily_backups
    await run_daily_backups()


async def _daily_backup_loop():
    await error_log.run_job(db, "daily_backup", _daily_backup_tick, JOB_INTERVALS["daily_backup"])


async def start_daily_backup_loop():
    """Every company's data into the file storage once a day (P1-3) - only
    with a file storage set up (services/object_storage)."""
    if object_storage.enabled():
        asyncio.create_task(_daily_backup_loop())


async def _photo_move_tick():
    from services import photo_store
    await photo_store.move_invoice_photos(db)


async def _photo_move_loop():
    await error_log.run_job(db, "photos_to_storage", _photo_move_tick, JOB_INTERVALS["photos_to_storage"])


async def start_photo_move_loop():
    """The invoice photos still kept in the database move to the file
    storage, a batch every hour (P1-4)."""
    if object_storage.enabled():
        asyncio.create_task(_photo_move_loop())

PERIODIC_REMINDER_FALLBACK = "Отворете Дневния преглед в Pulse AI и вижте какво чака действие."


PERIODIC_REMINDER_FALLBACK_EN = "Open the Daily briefing in Pulse AI to see what waits for you."


async def periodic_reminder_body(user_id: str) -> str:
    """What waits for this user today - the top of Home's daily review -
    instead of a reminder that only said today was one of the chosen days.
    In the language the person's app shows."""
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        return PERIODIC_REMINDER_FALLBACK
    english = app_in_english(user_doc)
    try:
        signals = await get_proactive_signals(User(**sanitize_user(dict(user_doc))), english)
    except Exception:
        logger.exception(f"Periodic reminder: signals failed for {user_id}")
        return PERIODIC_REMINDER_FALLBACK_EN if english else PERIODIC_REMINDER_FALLBACK
    return review_summary_text(signals, english)


async def _scan_credit_depletion_tick():
    """Module 5 audit finding: the scan-credit ledger can already predict
    a depletion date (ScanCreditService.get_depletion_forecast), but
    nothing used it to warn anyone before the balance actually hit zero.
    One pass over every balance not yet alerted this cycle; pushes once
    when 3 days or fewer remain at the current pace, then stays quiet
    until a purchase or the next monthly reset clears the flag (see
    get_or_create_balance/credit_purchase)."""
    DEPLETION_ALERT_THRESHOLD_DAYS = 3
    balances = await scan_credit_service.list_balances_needing_depletion_check()

    for balance in balances:
        scope = balance["_id"]
        company_id = balance.get("company_id")
        # A company-scoped balance ignores the user_id argument entirely
        # (see ScanCreditService.scope_id) - only a solo ("user:<id>")
        # scope actually needs it, parsed back out of the scope string.
        probe_user_id = scope.split("user:", 1)[1] if scope.startswith("user:") else "_"

        forecast = await scan_credit_service.get_depletion_forecast(company_id, probe_user_id)
        if forecast["insufficient_data"] or forecast["days_remaining"] is None:
            continue
        if forecast["days_remaining"] > DEPLETION_ALERT_THRESHOLD_DAYS:
            continue

        if company_id:
            recipient_ids = [u["user_id"] for u in await company_members_with(company_id, "manage_invoices")]
        else:
            recipient_ids = [probe_user_id]
        if not recipient_ids:
            continue

        days = forecast["days_remaining"]
        body = (
            "Кредитите ви за сканиране вече са на привършване."
            if days <= 0 else
            f"При текущия темп кредитите ви за сканиране ще свършат за около {days} {'ден' if days == 1 else 'дни'}."
        )
        await push_service.send_to_users(
            db, recipient_ids, title="Кредитите ви свършват", body=body,
            data={"type": "scan_credit_depletion", "days_remaining": days},
        )
        await scan_credit_service.mark_depletion_alert_sent(scope)

async def _scan_credit_depletion_loop():
    await error_log.run_job(db, "scan_credits", _scan_credit_depletion_tick, JOB_INTERVALS["scan_credits"])

async def start_scan_credit_depletion_loop():
    asyncio.create_task(_scan_credit_depletion_loop())

# ===================== BULK IMPORT (CSV/EXCEL) =====================
# Each entity's commit step calls the EXISTING create_* route function per
# row instead of re-implementing its business logic (duplicate detection,
# depreciation defaults, payroll gross-up math, budget upsert...) - see
# services/import_service.py's module docstring for why.

_IMPORT_PERMISSIONS = {
    "invoices": "manage_invoices",
    "assets": "manage_budget",
    "budget": "manage_budget",
    "daily_revenue": "add_revenue",
    "expenses": "add_expenses",
    "payroll": "manage_budget",
}

class ImportCommitRequest(BaseModel):
    rows: List[dict]




# ===================== AUDIT LOG =====================


# ===================== DATABASE INDEXES =====================

# What there is exactly one of: a sign-in token, an account, a company, an
# account's place in a company, the person of an account in a company, and a
# supplier with an EIK in a company.
UNIQUE_INDEXES: List[Tuple[str, List[Tuple[str, int]], Dict[str, Any]]] = [
    ("user_sessions", [("session_token", 1)], {}),
    ("users", [("user_id", 1)], {}),
    ("companies", [("id", 1)], {}),
    ("company_memberships", [("user_id", 1), ("company_id", 1)], {}),
    ("employees", [("linked_user_id", 1), ("company_id", 1)],
     {"name": "one_person_per_account", "partialFilterExpression": {"linked_user_id": {"$gt": ""}}}),
    ("suppliers", [("company_id", 1), ("eik", 1)],
     {"name": "one_supplier_per_eik", "partialFilterExpression": {"eik": {"$gt": ""}}}),
    ("my_money", [("user_id", 1)], {}),
]


async def create_indexes():
    """Create database indexes for performance"""
    try:
        # Invoices indexes
        await db.invoices.create_index([("company_id", 1), ("date", -1)])
        await db.invoices.create_index([("company_id", 1), ("supplier", 1)])
        await db.invoices.create_index([("user_id", 1), ("date", -1)])
        
        # Revenues indexes
        await db.daily_revenue.create_index([("company_id", 1), ("date", -1)])
        await db.daily_revenue.create_index([("user_id", 1), ("date", -1)])

        # Expenses indexes
        await db.expenses.create_index([("company_id", 1), ("date", -1)])
        await db.expenses.create_index([("user_id", 1), ("date", -1)])
        
        # Price history indexes
        await db.item_price_history.create_index([("company_id", 1), ("item_name", 1)])
        await db.item_price_history.create_index([("company_id", 1), ("supplier", 1)])
        # Edits/deletes of an invoice resync its rows by invoice_id
        await db.item_price_history.create_index([("company_id", 1), ("invoice_id", 1)])
        # The ordering plan reads the last year or so of purchases.
        await db.item_price_history.create_index([("company_id", 1), ("invoice_date", -1)])
        # "Поръчано": one mark per item, and the orders it learns from.
        await db.reorder_marks.create_index([("company_id", 1), ("item_key", 1)])
        await db.reorder_orders.create_index([("company_id", 1), ("ordered_at", -1)])
        await db.price_alerts.create_index([("company_id", 1), ("invoice_id", 1)])

        # Price alerts - read on every app open via GET /items/price-alerts
        # (mounted in app/_layout.tsx), so this one matters more than its
        # small row size suggests.
        await db.price_alerts.create_index([("company_id", 1), ("status", 1), ("created_at", -1)])

        # Customers & receivables
        await db.customers.create_index([("company_id", 1), ("name", 1)])
        await db.receivables.create_index([("company_id", 1), ("is_paid", 1), ("due_date", 1)])
        await db.billing_documents.create_index([("company_id", 1), ("created_at", -1)])
        # The money in from the bank statements read (routers/financial_health).
        await db.bank_inflows.create_index([("company_id", 1), ("id", 1)])
        await db.bank_inflows.create_index([("company_id", 1), ("date", -1)])
        await db.bank_statement_spans.create_index([("company_id", 1)])
        # Write-offs and stock counts (routers/stock_records).
        await db.write_offs.create_index([("company_id", 1), ("date", -1)])
        await db.stock_counts.create_index([("company_id", 1), ("date", -1)])

        # The morning push: one state doc per person (when it was last looked at)
        await db.daily_push_state.create_index([("user_id", 1)], unique=True)
        # What each viewer snoozed/dismissed on Home (read on every Home load)
        await db.signal_states.create_index([("user_id", 1), ("until", 1)])
        await db.signal_states.create_index([("user_id", 1), ("key", 1), ("fingerprint", 1)], unique=True)
        await db.item_preferences.create_index([("company_id", 1), ("item_key", 1)], unique=True)
        await db.item_pack_rules.create_index([("company_id", 1), ("item_key", 1), ("supplier_key", 1)], unique=True)
        await db.item_distinctions.create_index([("company_id", 1), ("a", 1), ("b", 1)], unique=True)
        await db.signal_seen.create_index([("user_id", 1), ("situation", 1)], unique=True)
        await db.signal_seen.create_index("last_seen_at", expireAfterSeconds=90 * 24 * 3600)

        # The money the business said it has, latest first.
        await db.cash_positions.create_index([("company_id", 1), ("date", -1), ("created_at", -1)])
        # Invoices that repeat, and the month's invoice each one issued.
        await db.recurring_invoices.create_index([("company_id", 1)])
        # The business's own selling prices, one per name.
        await db.price_list.create_index([("company_id", 1), ("name_key", 1)])
        # The owner's own deadlines.
        await db.deadlines.create_index([("company_id", 1), ("due_date", 1)])
        # The business's locations (shops, sites, branches).
        await db.locations.create_index([("company_id", 1), ("created_at", 1)])
        await db.billing_documents.create_index([("company_id", 1), ("recurring_invoice_id", 1), ("recurring_month", 1)])

        # The program's error log (services/error_log): one record per
        # error, day and company, gone after its days; the background jobs'
        # last runs, one per job.
        await db.error_log.create_index([("fingerprint", 1), ("day", 1), ("company_id", 1)], unique=True)
        await db.error_log.create_index([("company_id", 1), ("last_at", -1)])
        await db.error_log.create_index([("last_at", -1)])
        await db.error_log.create_index("expires_at", expireAfterSeconds=0)
        await db.job_status.create_index([("key", 1)], unique=True)
        # The code that confirms an account's email: one per account, gone
        # by itself once it expires.
        await db.email_verifications.create_index([("user_id", 1)], unique=True)
        await db.email_verifications.create_index("expires_at", expireAfterSeconds=0)
        # The key of the owner's emailed backups; how far the daily backup got.
        await db.backup_keys.create_index([("user_id", 1)], unique=True)
        await db.daily_backup_state.create_index([("company_id", 1)], unique=True)

        # A login waiting for its second step: found by its token, gone
        # once expired (the TTL monitor sweeps it; the code checks the time).
        await db.login_challenges.create_index([("token", 1)], unique=True)
        await db.login_challenges.create_index("expires_at", expireAfterSeconds=0)

        # Users indexes
        await db.users.create_index([("email", 1)], unique=True, sparse=True)
        await db.users.create_index([("company_id", 1)])
        
        # Audit log index
        await db.audit_logs.create_index([("company_id", 1), ("created_at", -1)])

        # Personal wallet indexes
        await db.personal_wallet_entries.create_index([("company_id", 1), ("date", -1)])
        await db.personal_wallet_entries.create_index([("company_id", 1), ("is_recurring", 1), ("next_due_date", 1)])
        await db.personal_wallet_settings.create_index([("company_id", 1)], unique=True)

        # Team collaboration indexes (calendar, messages, push)
        await db.calendar_events.create_index([("company_id", 1), ("event_date", 1)])
        await db.calendar_events.create_index([("reminder_minutes_before", 1), ("reminder_sent", 1)])
        await db.messages.create_index([("conversation_id", 1), ("created_at", -1)])
        await db.dm_conversations.create_index([("company_id", 1), ("participant_ids", 1)])
        await db.conversation_reads.create_index([("conversation_id", 1), ("user_id", 1)], unique=True)
        await db.push_subscriptions.create_index([("endpoint", 1)], unique=True)
        await db.feedback_submissions.create_index([("created_at", -1)])
        await db.push_subscriptions.create_index([("user_id", 1)])
        await db.ai_usage_log.create_index([("company_id", 1), ("created_at", -1)])

        # Multi-owner removal-approval requests
        await db.owner_actions.create_index([("company_id", 1), ("status", 1)])

        # Closed-day exceptions (one override per company per date)
        await db.closed_date_exceptions.create_index([("company_id", 1), ("date", 1)], unique=True)

        # Employee holiday-work / leave tracking
        await db.employee_holiday_work.create_index([("company_id", 1), ("date", 1)])
        await db.employee_leave.create_index([("company_id", 1), ("start_date", 1), ("end_date", 1)])
        await db.employees.create_index([("company_id", 1), ("linked_user_id", 1)], sparse=True)

        # Work schedule
        await db.work_shifts.create_index([("company_id", 1), ("user_id", 1)])
        await db.shift_adjustments.create_index([("shift_id", 1), ("date", 1)], unique=True)
        await db.schedule_notices.create_index([("user_id", 1), ("company_id", 1), ("seen_at", 1)])
        await db.schedule_payments.create_index([("company_id", 1), ("user_id", 1), ("period_start", 1)])
        await db.team_notes.create_index([("company_id", 1), ("user_id", 1), ("created_at", -1)])

        # Scan credits (balance doc is keyed by its own scope _id already;
        # auto_reload_subscription_id is looked up by the Stripe webhook)
        await db.scan_balances.create_index([("auto_reload_subscription_id", 1)], sparse=True)
        await db.scan_transactions.create_index([("scope_id", 1), ("created_at", -1)])

        # The pilot: a company has one place at most; every code is its own.
        await db.pilot_members.create_index([("company_id", 1)], unique=True)
        await db.pilot_codes.create_index([("code", 1)], unique=True)
        await db.operator_actions.create_index([("kind", 1), ("at", -1)])
        await db.billing_events.create_index([("stripe_id", 1), ("kind", 1)], unique=True)
        await db.company_plans.create_index([("company_id", 1)], unique=True)
        await db.plan_purchases.create_index([("payment_reference", 1)], unique=True)
        await db.plan_purchases.create_index([("payment_intent", 1)])
        await db.plan_purchases.create_index([("at", -1)])
        # One line in the history for each payment, however often its
        # message comes (credit_purchase writes it by the payment). On its
        # own: a history from before with a payment written twice must not
        # keep the indexes after it from being made.
        try:
            await db.scan_transactions.create_index(
                [("payment_reference", 1)], unique=True,
                partialFilterExpression={"payment_reference": {"$type": "string"}},
            )
        except Exception as index_error:
            logger.warning(f"One history line per payment not enforced yet: {index_error}")

        # Every request finds its sign-in and its person, and most find the
        # company: without an index each of these reads the whole collection.
        # An expired sign-in goes by itself (the TTL monitor) - the code
        # refuses it anyway (get_current_user).
        await db.user_sessions.create_index([("user_id", 1)])
        await db.user_sessions.create_index("expires_at", expireAfterSeconds=0)
        await db.company_memberships.create_index([("company_id", 1)])
        await db.invitations.create_index([("code", 1), ("status", 1)])
        await db.invitations.create_index([("company_id", 1), ("created_at", -1)])
        await db.suppliers.create_index([("company_id", 1), ("name", 1)])
        # Each person's own money (routers/my_money): by its person alone.
        await db.my_money_entries.create_index([("user_id", 1), ("date", -1)])
        await db.my_money_entries.create_index([("id", 1)])
        # One of each - each on its own, so that records doubled before
        # (two servers at once during a deploy) cannot keep the rest from
        # being made; the code that writes them takes the refusal calmly.
        for collection, keys, options in UNIQUE_INDEXES:
            try:
                await db[collection].create_index(keys, unique=True, **options)
            except Exception as index_error:
                logger.warning(f"{collection} {keys}: one of each not enforced yet: {index_error}")

        logger.info("Database indexes created successfully")
    except Exception as e:
        logger.error(f"Error creating indexes: {e}")


async def migrate_invoice_dates_to_business_days() -> dict:
    """Invoice dates used to be kept as whatever moment the device sent: a
    phone sends the picked day with the time of day it was picked at, the
    web sends local midnight - the evening before, in UTC. Each module then
    guessed the day its own way, and invoices from the first or last day of
    a month went missing from one screen or moved to the previous month on
    another. This puts every stored invoice date, due date and price-history
    date onto its business day once (services/business_calendar: the day
    the moment falls on in Bulgaria, which is the day that was picked
    whichever device picked it). The original invoice values are kept in
    data_migration_backups; price-history rows are derived from invoices
    and need none."""
    marker = "invoice_business_days_v1"
    if await db.data_migrations.find_one({"_id": marker}):
        return {"skipped": True}
    changed_invoices = 0
    async for invoice in db.invoices.find({}, {"_id": 1, "date": 1, "payment_due_date": 1}):
        update = {}
        for field in ("date", "payment_due_date"):
            value = invoice.get(field)
            if value in (None, "") or is_stored_day(value):
                continue
            try:
                update[field] = stored_day(value)
            except (TypeError, ValueError):
                logger.warning(f"Invoice {invoice['_id']}: unreadable {field} {value!r} left as it is")
        if update:
            await db.data_migration_backups.insert_one({
                "migration": marker, "collection": "invoices", "doc_id": invoice["_id"],
                "original": {field: invoice.get(field) for field in update},
            })
            await db.invoices.update_one({"_id": invoice["_id"]}, {"$set": update})
            changed_invoices += 1
    changed_rows = 0
    async for row in db.item_price_history.find({}, {"_id": 1, "invoice_date": 1}):
        value = row.get("invoice_date")
        if isinstance(value, datetime) and not is_stored_day(value):
            await db.item_price_history.update_one({"_id": row["_id"]}, {"$set": {"invoice_date": stored_day(value)}})
            changed_rows += 1
    result = {"invoices": changed_invoices, "price_rows": changed_rows}
    await db.data_migrations.insert_one({"_id": marker, "done_at": datetime.now(timezone.utc), **result})
    return result


REVENUE_AMOUNT_FIELDS = ("fiscal_revenue", "pocket_money", "card_revenue")


def _row_stamp(row: dict) -> datetime:
    value = row.get("updated_at") or row.get("created_at")
    return _as_utc(value) if isinstance(value, datetime) else datetime.min.replace(tzinfo=timezone.utc)


def merge_revenue_duplicates(rows: List[dict]) -> dict:
    """One day's revenue from several records of the same day. A figure
    only one of them holds (or all hold alike) is that figure - copies made
    by a restore, or the till total in one and pocket money in another; a
    figure they disagree on is the one entered last. Before, every summary
    added them all up and the day counted twice."""
    ordered = sorted(rows, key=_row_stamp)
    latest = ordered[-1]
    merged: Dict[str, Any] = {}
    for f in REVENUE_AMOUNT_FIELDS:
        values = {round(float(r.get(f) or 0), 2) for r in rows} - {0.0}
        merged[f] = values.pop() if len(values) == 1 else round(float(latest.get(f) or 0), 2)
    merged["vat_rate_percent"] = latest.get("vat_rate_percent", 20.0)
    return merged


async def dedupe_revenue_days_and_payroll() -> dict:
    """One record per business day of revenue and per employee-month of
    payroll, then unique indexes so it stays that way (a double tap, two
    devices, a restore or an import used to be able to add a second one,
    and every total counted both). A member's own record from before
    joining (no company) that collides with the company's day is merged
    into it. Every removed record is kept in data_migration_backups."""
    marker = "dedupe_revenue_payroll_v1"
    if await db.data_migrations.find_one({"_id": marker}):
        return {"skipped": True}
    merged_days = 0
    removed_rows = 0
    member_company = {
        u["user_id"]: u["company_id"]
        for u in await db.users.find({"company_id": {"$ne": None}}, {"_id": 0, "user_id": 1, "company_id": 1}).to_list(ALL_ROWS)
    }
    groups: Dict[tuple, List[dict]] = {}
    async for row in db.daily_revenue.find({}, {"_id": 1, "id": 1, "company_id": 1, "user_id": 1, "date": 1,
                                                 "created_at": 1, "updated_at": 1, "vat_rate_percent": 1,
                                                 **{f: 1 for f in REVENUE_AMOUNT_FIELDS}}):
        company = row.get("company_id") or member_company.get(row.get("user_id"))
        owner = ("company", company) if company else ("user", row.get("user_id"))
        groups.setdefault((owner, str(row.get("date") or "")[:10]), []).append(row)
    for (owner, _day), rows in groups.items():
        if len(rows) < 2:
            continue
        # The company's own record survives (else the newest), with the merged figures.
        keep = max(rows, key=lambda r: (r.get("company_id") is not None, _row_stamp(r)))
        update = merge_revenue_duplicates(rows)
        if owner[0] == "company":
            update["company_id"] = owner[1]
        for row in rows:
            if row["_id"] == keep["_id"]:
                continue
            await db.data_migration_backups.insert_one({
                "migration": marker, "collection": "daily_revenue", "doc_id": row["_id"],
                "original": {k: v for k, v in row.items() if k != "_id"}, "merged_into": keep.get("id"),
            })
            await db.daily_revenue.delete_one({"_id": row["_id"]})
            removed_rows += 1
        await db.daily_revenue.update_one({"_id": keep["_id"]}, {"$set": update})
        merged_days += 1

    removed_payroll = 0
    payroll_groups: Dict[tuple, List[dict]] = {}
    async for entry in db.payroll_entries.find({"employee_id": {"$type": "string"}},
                                               {"_id": 1, "company_id": 1, "employee_id": 1, "period_year": 1, "period_month": 1, "created_at": 1}):
        key = (entry.get("company_id"), entry["employee_id"], entry.get("period_year"), entry.get("period_month"))
        payroll_groups.setdefault(key, []).append(entry)
    for entries in payroll_groups.values():
        if len(entries) < 2:
            continue
        ordered = sorted(entries, key=_row_stamp)
        for entry in ordered[:-1]:
            full: Dict[str, Any] = dict(await db.payroll_entries.find_one({"_id": entry["_id"]}) or {})
            full.pop("_id", None)
            await db.data_migration_backups.insert_one({
                "migration": marker, "collection": "payroll_entries", "doc_id": entry["_id"], "original": full,
            })
            await db.payroll_entries.delete_one({"_id": entry["_id"]})
            removed_payroll += 1

    result = {"revenue_days_merged": merged_days, "revenue_rows_removed": removed_rows, "payroll_removed": removed_payroll}
    await db.data_migrations.insert_one({"_id": marker, "done_at": datetime.now(timezone.utc), **result})
    return result


async def mark_schedule_wages() -> dict:
    """Expenses that schedule payments created before wages were their own
    kind: marked as wages (counted with payroll, not as off-book expenses)
    and tied to their payment."""
    marker = "schedule_wages_kind_v1"
    if await db.data_migrations.find_one({"_id": marker}):
        return {"skipped": True}
    marked = 0
    async for payment in db.schedule_payments.find({}, {"_id": 0, "id": 1, "expense_id": 1}):
        if not payment.get("expense_id"):
            continue
        result = await db.expenses.update_one(
            {"id": payment["expense_id"], "kind": {"$ne": SCHEDULE_WAGES}},
            {"$set": {"kind": SCHEDULE_WAGES, "schedule_payment_id": payment["id"]}},
        )
        marked += result.modified_count
    await db.data_migrations.insert_one({"_id": marker, "done_at": datetime.now(timezone.utc), "marked": marked})
    return {"marked": marked}


async def mark_till_paid_invoices() -> dict:
    """Invoices issued in cash or by card before the till was taken into
    account: for a business that enters its till's daily revenue they went
    through the till (fiscal receipts) - marked so, and no longer counted a
    second time as income and VAT."""
    marker = "issued_invoices_in_till_v1"
    if await db.data_migrations.find_one({"_id": marker}):
        return {"skipped": True}
    unmarked = {"doc_type": "invoice", "payment_method": {"$in": ["cash", "card"]}, "in_till": {"$exists": False}}
    marked = 0
    for company_id in await db.billing_documents.distinct("company_id", unmarked):
        if not company_id or not await db.daily_revenue.find_one({"company_id": company_id, "fiscal_revenue": {"$gt": 0}}, {"_id": 1}):
            continue
        result = await db.billing_documents.update_many({"company_id": company_id, **unmarked}, {"$set": {"in_till": True}})
        marked += result.modified_count
    await db.data_migrations.insert_one({"_id": marker, "done_at": datetime.now(timezone.utc), "marked": marked})
    return {"marked": marked}


async def end_stale_team_memberships() -> dict:
    """Before end_membership, an employee removed from a company (or who
    left it) kept their membership of it: the company switcher would let
    them back in with their old rights, and the team still counted them as
    signing in. An account with no active company has no team it works in -
    its memberships as staff or manager go. Its own company (as owner)
    stays."""
    marker = "stale_team_memberships_v1"
    if await db.data_migrations.find_one({"_id": marker}):
        return {"skipped": True}
    ended = 0
    async for membership in db.company_memberships.find({"role": {"$in": ["staff", "manager"]}}, {"_id": 0, "user_id": 1, "company_id": 1}):
        user = await db.users.find_one({"user_id": membership["user_id"]}, {"_id": 0, "company_id": 1})
        if user is None or not user.get("company_id"):
            result = await db.company_memberships.delete_one({"user_id": membership["user_id"], "company_id": membership["company_id"]})
            ended += result.deleted_count
    await db.data_migrations.insert_one({"_id": marker, "done_at": datetime.now(timezone.utc), "ended": ended})
    return {"ended": ended}


async def stamp_invited_rights_version() -> dict:
    """Before versions were stamped when an invitation was taken up, the
    rights ticked in it read as a list from long ago: everything added to
    the role since was put on top - a manager invited with "Бюджет" alone
    saw pay, profit and the rest. An account (and a membership) that came in
    by an invitation gets the version of the list that invitation was ticked
    from, and its rights read exactly as chosen. Nothing else changes: with
    no invitation found, or an empty list (the role's own), it reads as
    before; an owner's real edit stamped its own version already."""
    marker = "invited_rights_version_v1"
    if await db.data_migrations.find_one({"_id": marker}):
        return {"skipped": True}
    by_email: Dict[tuple, dict] = {}
    by_person: Dict[tuple, dict] = {}
    async for invitation in db.invitations.find(
        {"status": "accepted"}, {"_id": 0, "company_id": 1, "email": 1, "employee_id": 1, "created_at": 1},
    ):
        keys = []
        if invitation.get("email"):
            keys.append((by_email, (invitation["company_id"], invitation["email"].strip().lower())))
        if invitation.get("employee_id"):
            keys.append((by_person, (invitation["company_id"], invitation["employee_id"])))
        made = invitation.get("created_at")
        for index, key in keys:
            known = index.get(key)
            # The latest one is the one whose rights hold.
            if known is None or (isinstance(made, datetime) and (
                not isinstance(known.get("created_at"), datetime) or made >= known["created_at"]
            )):
                index[key] = invitation

    async def ticked_version(user_id: str, email: Optional[str], company_id: str) -> Optional[int]:
        invitation = by_email.get((company_id, (email or "").strip().lower())) if email else None
        if invitation is None:
            card = await db.employees.find_one({"company_id": company_id, "linked_user_id": user_id}, {"_id": 0, "id": 1})
            invitation = by_person.get((company_id, card["id"])) if card else None
        return permissions_version_at(invitation.get("created_at")) if invitation else None

    users = memberships = 0
    async for user in db.users.find(
        {"permissions_schema_version": {"$exists": False}, "role": {"$ne": "owner"}, "company_id": {"$nin": [None, ""]}},
        {"_id": 0, "user_id": 1, "email": 1, "company_id": 1, "permissions": 1},
    ):
        if not user.get("permissions"):
            continue
        version = await ticked_version(user["user_id"], user.get("email"), user["company_id"])
        if version is not None:
            result = await db.users.update_one(
                {"user_id": user["user_id"], "permissions_schema_version": {"$exists": False}},
                {"$set": {"permissions_schema_version": version}},
            )
            users += result.modified_count
    async for membership in db.company_memberships.find(
        {"permissions_schema_version": {"$exists": False}, "role": {"$ne": "owner"}},
        {"_id": 0, "user_id": 1, "company_id": 1, "permissions": 1},
    ):
        if not membership.get("permissions"):
            continue
        account = await db.users.find_one({"user_id": membership["user_id"]}, {"_id": 0, "email": 1}) or {}
        version = await ticked_version(membership["user_id"], account.get("email"), membership["company_id"])
        if version is not None:
            result = await db.company_memberships.update_one(
                {"user_id": membership["user_id"], "company_id": membership["company_id"],
                 "permissions_schema_version": {"$exists": False}},
                {"$set": {"permissions_schema_version": version}},
            )
            memberships += result.modified_count
    await db.data_migrations.insert_one({
        "_id": marker, "done_at": datetime.now(timezone.utc), "users": users, "memberships": memberships,
    })
    return {"users": users, "memberships": memberships}


async def start_legacy_recurring_expenses() -> dict:
    """Recurring expenses saved before they did anything: they start with
    this month (no questions about months long gone) and ask before
    recording - nothing is recorded for them by itself."""
    marker = "recurring_expenses_kinds_v1"
    if await db.data_migrations.find_one({"_id": marker}):
        return {"skipped": True}
    this_month = today_local().strftime("%Y-%m")
    result = await db.recurring_expenses.update_many(
        {"start_month": {"$exists": False}},
        {"$set": {"start_month": this_month, "kind": "no_invoice", "auto_record": False}},
    )
    await db.data_migrations.insert_one({"_id": marker, "done_at": datetime.now(timezone.utc), "started": result.modified_count})
    return {"started": result.modified_count}


async def ensure_unique_records():
    """After dedupe_revenue_days_and_payroll: one revenue record per company
    and day, one payroll record per employee and month."""
    try:
        await db.daily_revenue.create_index(
            [("company_id", 1), ("date", 1)], unique=True, name="one_revenue_day_per_company",
            partialFilterExpression={"company_id": {"$type": "string"}},
        )
    except Exception:
        logger.exception("Unique revenue-day index could not be created")
    try:
        await db.payroll_entries.create_index(
            [("company_id", 1), ("employee_id", 1), ("period_year", 1), ("period_month", 1)],
            unique=True, name="one_payroll_per_employee_month",
            partialFilterExpression={"employee_id": {"$type": "string"}},
        )
    except Exception:
        logger.exception("Unique payroll index could not be created")
    try:
        await db.billing_documents.create_index(
            [("company_id", 1), ("invoice_number", 1)], unique=True, name="one_invoice_number_per_company",
            partialFilterExpression={"invoice_number": {"$type": "string"}},
        )
    except Exception:
        logger.exception("Unique issued-invoice number index could not be created")
    try:
        await db.expenses.create_index(
            [("recurring_id", 1), ("recurring_month", 1)], unique=True, name="one_record_per_recurring_month",
            partialFilterExpression={"recurring_id": {"$type": "string"}},
        )
    except Exception:
        logger.exception("Unique recurring-month index could not be created")


async def run_data_migrations():
    """One-time data repairs, each guarded by its own marker in
    `data_migrations` so a restart never re-runs them. A failure is logged
    and swallowed - a broken migration must never keep the API from
    starting."""
    from routers.price_tracking import cleanup_orphan_price_data
    try:
        result = await cleanup_orphan_price_data()
        if result:
            logger.info(f"Price data cleanup: {result}")
    except Exception:
        logger.exception("Price data cleanup failed")
    try:
        result = await migrate_invoice_dates_to_business_days()
        if result and not result.get("skipped"):
            logger.info(f"Invoice dates moved onto business days: {result}")
    except Exception:
        logger.exception("Invoice business-day migration failed")
    try:
        result = await dedupe_revenue_days_and_payroll()
        if result and not result.get("skipped"):
            logger.info(f"Duplicate revenue days / payroll merged: {result}")
    except Exception:
        logger.exception("Revenue/payroll dedupe failed")
    await ensure_unique_records()
    try:
        result = await mark_schedule_wages()
        if result and not result.get("skipped"):
            logger.info(f"Schedule payments' expenses marked as wages: {result}")
    except Exception:
        logger.exception("Schedule wages migration failed")
    try:
        result = await mark_till_paid_invoices()
        if result and not result.get("skipped"):
            logger.info(f"Issued invoices paid at the till marked: {result}")
    except Exception:
        logger.exception("Till-paid invoices migration failed")
    try:
        result = await start_legacy_recurring_expenses()
        if result and not result.get("skipped"):
            logger.info(f"Recurring expenses from before kinds started this month: {result}")
    except Exception:
        logger.exception("Recurring expenses migration failed")
    try:
        result = await end_stale_team_memberships()
        if result and not result.get("skipped"):
            logger.info(f"Memberships left behind by removed employees ended: {result}")
    except Exception:
        logger.exception("Stale team memberships migration failed")
    try:
        result = await stamp_invited_rights_version()
        if result and not result.get("skipped"):
            logger.info(f"Invited people's rights read as ticked: {result}")
    except Exception:
        logger.exception("Invited rights version migration failed")

# ===================== HEALTH CHECK =====================

@api_router.get("/")
async def root():
    return {"message": "Invoice Manager API", "status": "running"}

# GET and HEAD: an outside timer that keeps the free server awake (so its
# background jobs - the morning push, reminders, alerts, the monthly
# backup - keep running) often checks with HEAD, and a 405 would read to
# it as the site being down.
@api_router.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return {"status": "healthy"}

# Include the router
app.include_router(api_router)

from routers import collaboration
app.include_router(collaboration.router)
from routers import import_data
app.include_router(import_data.router)
from routers import audit
app.include_router(audit.router)

from routers import budget
app.include_router(budget.router)
from routers import payroll
app.include_router(payroll.router)
from routers import schedule
app.include_router(schedule.router)
from routers import pay_run
app.include_router(pay_run.router)
from routers import assets
app.include_router(assets.router)
from routers import team_profile
app.include_router(team_profile.router)

# Cross-router dependencies for code that stays in server.py itself (the
# proactive-engine signal builders) or hasn't been extracted yet (the bulk
# import commit handler) but calls another domain's route-handler function
# directly, the same reuse pattern already used elsewhere in this codebase
# (see import_service's own module docstring). These two are genuinely
# cross-domain, not duplication: _signal_receivables/_signal_reorder reuse
# receivables/price_tracking's own logic instead of re-querying the same
# data a second way.
from routers.receivables import get_receivables_summary
from routers.price_tracking import reorder_overview
from routers.invoices import create_invoice
from routers.revenue_expenses import create_daily_revenue, create_expense
from routers.budget import create_budget
from routers.assets import create_asset
from routers.payroll import create_payroll_entry
from routers.recurring import recurring_expense_signals, start_recurring_expense_loop

from routers import recurring
app.include_router(recurring.router)
from routers import scan_credits
app.include_router(scan_credits.router)
from routers import price_tracking
app.include_router(price_tracking.router)
from routers import forecast
app.include_router(forecast.router)
from routers import ai_insights
app.include_router(ai_insights.router)
from routers import statistics as statistics_router
app.include_router(statistics_router.router)

from routers import invoices
app.include_router(invoices.router)
from routers import revenue_expenses
app.include_router(revenue_expenses.router)
from routers import receivables
app.include_router(receivables.router)
from routers import roi_wallet
app.include_router(roi_wallet.router)
from routers import cash_flow as cash_flow_router
app.include_router(cash_flow_router.router)
from routers import accountant_pack
app.include_router(accountant_pack.router)
from routers import z_report
app.include_router(z_report.router)
from routers import bank_statement as bank_statement_router
app.include_router(bank_statement_router.router)
from routers import payment_reminders as payment_reminders_router
app.include_router(payment_reminders_router.router)
from routers import recurring_invoices as recurring_invoices_router
app.include_router(recurring_invoices_router.router)
from routers import price_list as price_list_router
app.include_router(price_list_router.router)
from routers import deadlines as deadlines_router
app.include_router(deadlines_router.router)
from routers import locations as locations_router
app.include_router(locations_router.router)

from routers import auth
app.include_router(auth.router)
from routers import company
app.include_router(company.router)
from routers import backup
app.include_router(backup.router)
from routers import exports
app.include_router(exports.router)

from routers import admin
app.include_router(admin.router)

# Home in one request (Л14) - built from the handlers above.
from routers import margins as margins_router
app.include_router(margins_router.router)
from routers import vat as vat_router
app.include_router(vat_router.router)
from routers import home as home_router
app.include_router(home_router.router)
from routers import day_card as day_card_router
app.include_router(day_card_router.router)
from routers import team_moments as team_moments_router
app.include_router(team_moments_router.router)
from routers import system_status as system_status_router
app.include_router(system_status_router.router)
from routers import operator as operator_router
app.include_router(operator_router.router)
app.include_router(operator_router.panel_router)
from routers import operator_pilot as operator_pilot_router
app.include_router(operator_pilot_router.router)
from routers import pilot as pilot_router
app.include_router(pilot_router.router)
from routers import plans as plans_router
app.include_router(plans_router.router)
from routers import financial_health as financial_health_router
app.include_router(financial_health_router.router)
from routers import stock_records as stock_records_router
app.include_router(stock_records_router.router)
from routers import calendar as calendar_router
app.include_router(calendar_router.router)
from routers import suppliers as suppliers_router
app.include_router(suppliers_router.router)
from routers import my_money as my_money_router
app.include_router(my_money_router.router)

_cors_origins_env = os.environ.get("CORS_ORIGINS", "")
if _cors_origins_env:
    _cors_origins = [origin.strip() for origin in _cors_origins_env.split(",") if origin.strip()]
else:
    # Credentialed requests (cookies) can't use a wildcard origin per the CORS
    # spec - browsers silently reject the response. List explicit origins here,
    # or set CORS_ORIGINS (comma-separated) to override without a code change.
    _cors_origins = [
        "https://fakturaplus-frontend.onrender.com",
        "http://localhost:3000",
        "http://localhost:8081",
        "http://localhost:19006",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    # The invoice list's whole-filter count and sums travel in headers; a
    # browser on another origin may only read them when they are exposed.
    expose_headers=["X-Total-Count", "X-Total-Amount", "X-Total-Vat"],
)

@app.middleware("http")
async def csrf_protection_middleware(request: Request, call_next):
    """Double-submit CSRF check for cookie-authenticated, state-changing
    requests. samesite="none" on the session cookie (required because the
    frontend and backend sit on different origins) gives up the browser's
    own default CSRF protection, so this fills that gap explicitly.

    Only applies when a session_token COOKIE is present - the mobile
    client's Authorization-header path isn't vulnerable the way a
    browser-attached cookie is (a browser never auto-attaches a custom
    header cross-site), so it's untouched by this check.

    Also skipped whenever a (non-empty) Authorization header is present,
    on either platform: every client - the native app via its stored
    token, and the web app too, since it calls api.setToken() right after
    login the same way - already sends one on every authenticated
    request, and an attacker's forged cross-site request can never
    include a legitimate-looking one (reading it to forge the header
    would require reading something only same-origin JS can read, exactly
    like the csrf_token cookie below; and setting a custom Authorization
    header cross-origin forces the same CORS-preflight-against-the-
    allowlist rejection as a custom CSRF header would). This keeps the
    check from ever firing on normal traffic while still closing the real
    gap: a request authenticated purely by an auto-attached cookie, with
    no Authorization header at all - which is exactly what an attacker's
    forged request looks like, and also exactly the one path this
    double-submit check exists to cover.

    Rollout note: for the requests this does apply to, a header is
    required outright (blocks both a plain cross-site form, which cannot
    set custom headers at all, and a cross-origin fetch(), which the
    existing CORS allowlist already turns away at the preflight before
    any custom header matters) but a MISSING csrf_token cookie does not
    itself fail the request - only a cookie that's present and doesn't
    match the header does. This grandfathers in sessions created before
    this check existed (no csrf_token cookie yet) instead of locking out
    every already-logged-in browser tab the moment this deploys; they get
    the real cookie-matched check on their next login, same as everyone
    else."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        session_cookie = request.cookies.get("session_token")
        auth_header = request.headers.get("Authorization")
        if session_cookie and not auth_header:
            csrf_header = request.headers.get(CSRF_HEADER_NAME)
            if not csrf_header:
                return JSONResponse(status_code=403, content={"detail": "Невалиден CSRF токен"})
            csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
            if csrf_cookie and csrf_header != csrf_cookie:
                return JSONResponse(status_code=403, content={"detail": "Невалиден CSRF токен"})
    return await call_next(request)

async def shutdown_db_client():
    client.close()

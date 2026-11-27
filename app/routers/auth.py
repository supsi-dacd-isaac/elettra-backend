from fastapi import APIRouter, Depends, HTTPException, Request, status, Response
from fastapi.security import HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from datetime import timedelta

from app.database import AsyncSessionLocal, get_async_session
from app.schemas.auth import (
    UserLogin,
    Token,
    UserRegister,
    LogoutResponse,
    UserUpdate,
    UserPasswordUpdate,
    UserProfileRead,
    validate_password_breach,
)
from app.schemas.database import UsersRead
from app.models import Users
from app.core.auth import (
    authenticate_user,
    create_access_token,
    get_password_hash,
    get_current_user,
    verify_password
)
from app.core.config import get_settings
from app.core.auth_attempts import AuthRequestLimiter, PostgresAuthAttemptStore
from app.core.login_protection import LoginProtection
from app.core.turnstile import TurnstileVerifier, TurnstileVerificationError
from app.services.security_audit import get_security_audit
from app.services.auth_sessions import issue_login, revoke_sessions, lock_user

router = APIRouter()
settings = get_settings()


def get_auth_attempt_store() -> PostgresAuthAttemptStore:
    return PostgresAuthAttemptStore(AsyncSessionLocal, settings.secret_key)


def get_auth_rate_limiter() -> AuthRequestLimiter:
    return AuthRequestLimiter(get_auth_attempt_store(), settings.auth_counters)


def get_turnstile_verifier() -> TurnstileVerifier:
    """Dependency seam for deterministic provider mocks; no test-mode bypass."""
    return TurnstileVerifier(settings.turnstile)


def get_login_protection(captcha: TurnstileVerifier = Depends(get_turnstile_verifier)) -> LoginProtection:
    return LoginProtection(get_auth_attempt_store(), settings.auth_counters, captcha)


def get_login_session_issuer(audit=Depends(get_security_audit)):
    async def issue(db, user, request, *, captcha_verified):
        return await issue_login(db, user, request, audit=audit, minutes=settings.access_token_expire_minutes,
                                 encode=create_access_token, captcha_verified=captcha_verified)
    return issue


async def commit_account(db, audit):
    try:
        await db.commit()
        audit.note_success()
    except SQLAlchemyError:
        await db.rollback()
        audit.note_failure()
        raise HTTPException(status_code=503, detail='Account storage is temporarily unavailable.') from None


def _normalized_email(value: str) -> str:
    return value.strip().casefold()


async def _email_exists(db: AsyncSession, email: str, *, exclude_user_id=None) -> bool:
    query = select(Users.id).where(func.lower(Users.email) == _normalized_email(email))
    if exclude_user_id is not None:
        query = query.where(Users.id != exclude_user_id)
    return await db.scalar(query.limit(1)) is not None

@router.get("/check-email/{email}")
async def check_email_availability(
    email: str, request: Request, limits: AuthRequestLimiter = Depends(get_auth_rate_limiter),
    audit=Depends(get_security_audit),
):
    """Accept an availability probe without disclosing account existence."""
    try:
        await limits.enforce("email_check", request, subject=email)
    except HTTPException as exc:
        await audit.rejected(request, exc, endpoint='email_check', subject=email)
        raise
    return {"status": "accepted"}

@router.post("/register", response_model=UsersRead)
async def register(
    user_data: UserRegister,
    request: Request,
    db: AsyncSession = Depends(get_async_session),
    captcha: TurnstileVerifier = Depends(get_turnstile_verifier),
    limits: AuthRequestLimiter = Depends(get_auth_rate_limiter),
    audit=Depends(get_security_audit),
):
    """Register only after a server-verified Turnstile challenge."""
    normalized_email = _normalized_email(str(user_data.email))
    try:
        await limits.enforce("register", request, subject=normalized_email)
    except HTTPException as exc:
        await audit.rejected(request, exc, endpoint='register', subject=normalized_email)
        raise
    try:
        await captcha.verify(user_data.captcha_token.get_secret_value(), action="register")
    except TurnstileVerificationError as exc:
        unavailable = exc.code == "captcha_unavailable"
        rejection = HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE if unavailable else status.HTTP_403_FORBIDDEN,
            detail={
                "code": exc.code,
                "message": (
                    "Security verification is unavailable. Please try again."
                    if unavailable else "Security verification is required. Please try again."
                ),
            },
        )
        await audit.rejected(request, rejection, endpoint='register', subject=normalized_email)
        raise rejection from None
    try:
        await validate_password_breach(user_data.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if await _email_exists(db, normalized_email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration could not be completed",
        )

    # Create new user
    hashed_password = get_password_hash(user_data.password)
    db_user = Users(
        company_id=user_data.company_id,
        email=normalized_email,
        full_name=user_data.full_name,
        password_hash=hashed_password,
        role="analyst"  # Automatically set all new users to analyst
    )

    db.add(db_user)
    try:
        await db.flush()
        await audit.activity(db, request, db_user, 'account.created', metadata={'captcha_verified': True}, anonymous=True)
        await commit_account(db, audit)
    except SQLAlchemyError:
        await db.rollback()
        audit.note_failure()
        raise HTTPException(status_code=503, detail='Account storage is temporarily unavailable.') from None
    await db.refresh(db_user)
    return db_user

@router.post("/login", response_model=Token)
async def login(
    user_credentials: UserLogin,
    request: Request,
    limits: AuthRequestLimiter = Depends(get_auth_rate_limiter),
    protection: LoginProtection = Depends(get_login_protection),
    issuer=Depends(get_login_session_issuer),
    audit=Depends(get_security_audit),
):
    """Authenticate after shared request limits and any required login CAPTCHA."""
    try:
        await limits.enforce("login", request, subject=user_credentials.email)
        token = user_credentials.captcha_token
        result = await protection.authenticate(
            user_credentials.email, token.get_secret_value() if token is not None else None,
            authenticate=lambda session: authenticate_user(user_credentials.email, user_credentials.password, session),
            finalize=lambda session, user: issuer(session, user, request, captcha_verified=token is not None),
        )
        audit.note_success()
        return result
    except HTTPException as exc:
        if exc.status_code == 503 and not (isinstance(exc.detail, dict) and exc.detail.get('code') == 'captcha_unavailable'):
            audit.note_failure()
        await audit.rejected(request, exc, endpoint='login', subject=user_credentials.email)
        raise
    except (SQLAlchemyError, RuntimeError):
        audit.note_failure()
        raise HTTPException(status_code=503, detail='Authentication is temporarily unavailable.') from None

@router.get("/me", response_model=UsersRead)
async def read_users_me(current_user: Users = Depends(get_current_user)):
    """Get current user information"""
    return current_user

@router.put("/me", response_model=UserProfileRead)
async def update_user_profile(
    request: Request,
    user_update: UserUpdate, 
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user), audit=Depends(get_security_audit),
):
    """Update current user profile information"""
    current_user = await lock_user(db, current_user.id)
    update_data = user_update.model_dump(exclude_unset=True)
    original_email = current_user.email
    
    # Check if email is being changed and if it already exists
    if "email" in update_data:
        update_data["email"] = _normalized_email(str(update_data["email"]))
    if 'email' in update_data and update_data['email'] != current_user.email:
        if await _email_exists(db, update_data['email'], exclude_user_id=current_user.id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Profile update could not be completed",
            )
    
    # Keep the self-service profile boundary explicit. Authorization fields are
    # managed only through the agency administration API.
    for field, value in update_data.items():
        if field not in {"email", "full_name"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Profile field '{field}' cannot be changed",
            )
        setattr(current_user, field, value)
    
    if update_data:
        await audit.activity(db, request, current_user, 'account.updated', metadata={'changed_fields': sorted(update_data)})
    if current_user.email != original_email:
        await revoke_sessions(db, current_user, request, audit, 'identity_changed')
    await commit_account(db, audit)
    await db.refresh(current_user)
    
    return UserProfileRead(
        id=current_user.id,
        company_id=current_user.company_id,
        email=current_user.email,
        full_name=current_user.full_name,
        role=current_user.role,
        created_at=current_user.created_at
    )

@router.put("/me/password")
async def update_user_password(
    request: Request,
    password_update: UserPasswordUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user), audit=Depends(get_security_audit),
):
    """Update current user password"""
    current_user = await lock_user(db, current_user.id)
    # Verify current password
    if not verify_password(password_update.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect"
        )
    
    try:
        await validate_password_breach(password_update.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Local validation is handled by Pydantic; breach validation is async.
    current_user.password_hash = get_password_hash(password_update.new_password)
    await revoke_sessions(db, current_user, request, audit, 'password_changed')
    await audit.activity(db, request, current_user, 'account.password_changed')
    await commit_account(db, audit)
    
    return {"message": "Password updated successfully"}


@router.post("/logout", response_model=LogoutResponse)
async def logout(request: Request, db: AsyncSession = Depends(get_async_session),
                 current_user: Users = Depends(get_current_user), audit=Depends(get_security_audit)):
    """Revoke the calling session; other devices remain authenticated."""
    sid = getattr(request.state, 'auth_session_id', None)
    if sid is None:
        raise HTTPException(status_code=401, detail='A session-bound login is required.')
    current_user = await lock_user(db, current_user.id)
    await revoke_sessions(db, current_user, request, audit, 'logout', only_session=sid)
    await commit_account(db, audit)
    return {"message": "Successfully logged out"}

@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_current_user(
    request: Request,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user), audit=Depends(get_security_audit),
):
    """Delete the current user account.

    Note: This will fail with 409 if the user has related records due to FK constraints.
    """
    # Serialize with operator promotion; a stale pre-promotion authentication
    # result must not permit deleting a now-supervisor account.
    current_user = (await db.execute(select(Users).where(Users.id == current_user.id)
                                    .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if current_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if current_user.role == "supervisor":
        raise HTTPException(status_code=403, detail={"code": "supervision_forbidden", "message": "Supervisor account deletion is operator-only."})
    try:
        await revoke_sessions(db, current_user, request, audit, 'account_deleted')
        await audit.activity(db, request, current_user, 'account.deleted')
        await db.delete(current_user)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete user due to existing references"
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

"""
Authentication and authorization utilities
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID
from types import SimpleNamespace
import jwt
from jwt import InvalidTokenError
from passlib.context import CryptContext
from fastapi import HTTPException, status, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select, update, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.database import get_async_session
from app.models import Users, AuthSessions
from app.core.account_security import load_account_security
from app.core.session_validity import validate_session_binding
from app.services.security_audit import get_security_audit
from app.core.supervisor_permissions import enforce_supervisor_route, enforce_route_roles
from app.core.supervision_definitions import STORED_ROLES
from app.services.account_identity import matching_account_ids
from app.services.identity_agency import is_global_supervisor

settings = get_settings()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash"""
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    """Generate password hash"""
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    """Create JWT access token"""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    
    if "exp" not in to_encode or expires_delta is not None:
        to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.secret_key, algorithm=settings.algorithm)
    return encoded_jwt

async def eligible_account(db, user_id, email, role):
    from app.core.workspaces import workspace_mode
    if not workspace_mode():
        return True
    final = await db.scalar(text("""SELECT EXISTS(SELECT FROM pg_constraint
        WHERE conrelid=to_regclass('public.users') AND conname='users_initial_agency_fkey')"""))
    if not final:
        return True
    return bool(await db.scalar(text("""SELECT EXISTS(SELECT FROM public.email_verification_accounts e
        WHERE e.user_id=:id AND e.email=:email AND
          (e.state IN ('verified_active','legacy_active') OR (e.state='operator_exempt' AND :role='supervisor')))"""),
        {'id': user_id, 'email': email, 'role': role}))


async def authenticate_user(email: str, password: str, db: AsyncSession) -> Optional[Users]:
    """Authenticate user with email and password"""
    matches = await matching_account_ids(db, email)
    if len(matches) != 1:
        return None
    user = await db.scalar(select(Users).where(Users.id == matches[0]).with_for_update())
    if user is None or user.email.strip().casefold() != email.strip().casefold():
        return None
    if not verify_password(password, user.password_hash) or not await eligible_account(db, user.id, user.email, user.role):
        return None
    return user

async def verify_jwt_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_async_session),
    audit = Depends(get_security_audit),
) -> Users:
    """Verify JWT token and return user"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    try:
        payload = jwt.decode(credentials.credentials, settings.secret_key, algorithms=[settings.algorithm],
                             options={"require": ["sub", "exp"]})
        user_id = UUID(payload["sub"])
    except (InvalidTokenError, ValueError, TypeError, AttributeError):
        raise credentials_exception
    
    # Get user from database
    try:
        result = await db.execute(select(Users).where(Users.id == user_id))
        user = result.scalar_one_or_none()
        if user is None or user.role not in STORED_ROLES or not await eligible_account(db, user.id, user.email, user.role):
            raise credentials_exception
        if user.company_id is None and not is_global_supervisor(user):
            raise HTTPException(status_code=503, detail='Authentication is temporarily unavailable.')
        session = await validate_session_binding(db, user, payload)
        await load_account_security(db, user)
        if session is not None:
            request.state.auth_session_id = session.id
            touched = await db.execute(update(AuthSessions).where(
                AuthSessions.id == session.id, AuthSessions.ended_at.is_(None),
                AuthSessions.expires_at > func.clock_timestamp(),
                AuthSessions.last_seen_at <= func.clock_timestamp() - timedelta(seconds=60),
            ).values(last_seen_at=func.least(func.clock_timestamp(), AuthSessions.expires_at)))
            if touched.rowcount:
                await db.commit()
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable.") from None
    try:
        enforce_supervisor_route(user, request)
        enforce_route_roles(user, request)
    except HTTPException as exc:
        actor = SimpleNamespace(id=user.id, role=user.role, company_id=user.company_id)
        # The denial writer uses its own transaction. Release the read/presence
        # transaction first so a saturated pool cannot wait on itself.
        await db.rollback()
        await audit.rejected(request, exc, endpoint=getattr(request.scope.get('route'), 'path', 'unknown'), user=actor)
        raise
    
    from app.services.work_audit import bind_work_actor
    from app.core.workspaces import business_actor
    user = await business_actor(request, db, user)
    await bind_work_actor(db, request, user)
    return user

def require_role(required_role: str):
    """Explicit role sets; administrators never inherit global supervision."""
    allowed = {
        "admin": frozenset({"admin"}),
        "analyst": frozenset({"analyst", "admin"}),
        "viewer": frozenset({"viewer", "admin"}),
        "supervisor": frozenset({"supervisor"}),
    }
    if required_role not in allowed:
        raise ValueError("Unknown required role")
    def role_checker(current_user: Users = Depends(verify_jwt_token)):
        if current_user.role not in allowed[required_role]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Required role: {required_role}"
            )
        return current_user
    role_checker.allowed_roles = allowed[required_role]
    role_checker.required_role = required_role
    return role_checker

# Convenience dependencies for common roles
require_admin = require_role("admin")
require_analyst = require_role("analyst")
require_supervisor = require_role("supervisor")

def get_current_user(current_user: Users = Depends(verify_jwt_token)) -> Users:
    """Get current authenticated user"""
    return current_user

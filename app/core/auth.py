"""
Authentication and authorization utilities
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID
import jwt
from jwt import InvalidTokenError
from passlib.context import CryptContext
from fastapi import HTTPException, status, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.database import get_async_session
from app.models import Users
from app.core.session_validity import validate_session_binding
from app.core.supervisor_permissions import enforce_supervisor_route
from app.core.supervision_definitions import STORED_ROLES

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
    
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.secret_key, algorithm=settings.algorithm)
    return encoded_jwt

async def authenticate_user(email: str, password: str, db: AsyncSession) -> Optional[Users]:
    """Authenticate user with email and password"""
    normalized_email = email.strip().casefold()
    result = await db.execute(
        select(Users).where(func.lower(Users.email) == normalized_email).limit(2)
    )
    matches = list(result.scalars().all())
    # Refuse ambiguous legacy case variants instead of authenticating an
    # arbitrary row. New writes are normalized by the routers.
    user = matches[0] if len(matches) == 1 else None
    
    if not user:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user

async def verify_jwt_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_async_session)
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
        if user is None or user.role not in STORED_ROLES:
            raise credentials_exception
        await validate_session_binding(db, user, payload)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable.") from None
    enforce_supervisor_route(user, request)
    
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
    return role_checker

# Convenience dependencies for common roles
require_admin = require_role("admin")
require_analyst = require_role("analyst")
require_supervisor = require_role("supervisor")

def get_current_user(current_user: Users = Depends(verify_jwt_token)) -> Users:
    """Get current authenticated user"""
    return current_user

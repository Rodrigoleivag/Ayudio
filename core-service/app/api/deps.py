"""Authentication / authorization dependencies.

* Admin panel: Bearer JWT -> User. Company scope comes from the user; platform admins pick a company
  with the `X-Company-Id` header.
* Internal (bot-service): `X-Internal-Api-Key` shared secret; company comes from the URL path.
"""

import hmac
import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..models import Company, User, UserRole
from ..security import decode_access_token

bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_db),
) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    try:
        claims = decode_access_token(creds.credentials)
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from exc
    user = await session.get(User, uuid.UUID(claims["sub"]))
    if not user or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User disabled")
    return user


def require_roles(*roles: UserRole):
    async def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed for your role")
        return user

    return dep


@dataclass
class AdminContext:
    user: User
    company: Company

    @property
    def branch_scope(self) -> uuid.UUID | None:
        """Branch managers are restricted to their branch; None means whole company."""
        return self.user.branch_id if self.user.role == UserRole.BRANCH_MANAGER else None

    def ensure_branch(self, branch_id: uuid.UUID | None) -> None:
        scope = self.branch_scope
        if scope is not None and branch_id != scope:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Outside of your branch")

    def ensure_company_admin(self) -> None:
        if self.user.role not in (UserRole.COMPANY_ADMIN, UserRole.PLATFORM_ADMIN):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Company administrators only")


async def get_admin_context(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    x_company_id: uuid.UUID | None = Header(default=None),
) -> AdminContext:
    if user.role == UserRole.PLATFORM_ADMIN:
        if x_company_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Platform admins must send X-Company-Id")
        company_id = x_company_id
    else:
        company_id = user.company_id
    company = await session.get(Company, company_id)
    if not company:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
    if not company.active and user.role != UserRole.PLATFORM_ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Company disabled")
    return AdminContext(user=user, company=company)


async def require_internal_key(x_internal_api_key: str = Header(default="")) -> None:
    expected = get_settings().internal_api_key
    if not hmac.compare_digest(x_internal_api_key.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid internal API key")


async def get_internal_company(company_id: uuid.UUID, session: AsyncSession = Depends(get_db)) -> Company:
    company = await session.get(Company, company_id)
    if not company or not company.active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found or disabled")
    return company

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import Company, User
from ..schemas.admin import LoginIn, TokenOut, UserOut
from ..security import create_access_token, verify_password
from ..services.timeutil import utcnow
from .deps import get_current_user

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenOut)
async def login(data: LoginIn, session: AsyncSession = Depends(get_db)):
    user = (
        await session.execute(select(User).where(func.lower(User.email) == data.email.lower()))
    ).scalar_one_or_none()
    if not user or not user.active or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Credenciales inválidas")
    if user.company_id:
        company = await session.get(Company, user.company_id)
        if not company or not company.active:
            raise HTTPException(403, "Empresa deshabilitada")
    user.last_login_at = utcnow()
    token = create_access_token(
        {
            "sub": str(user.id),
            "role": user.role.value,
            "company_id": str(user.company_id) if user.company_id else None,
            "branch_id": str(user.branch_id) if user.branch_id else None,
        }
    )
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user

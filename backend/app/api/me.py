from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, field_validator
from sqlalchemy import func

from app.deps import ReceptionistUser, SessionDep
from app.security import hash_password, verify_password
from app.validation import validate_password_strength

router = APIRouter(prefix="/api/me", tags=["me"])


class PasswordChange(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _strength(cls, v: str) -> str:
        return validate_password_strength(v)


@router.post("/password", status_code=204)
async def change_password(body: PasswordChange, user: ReceptionistUser, session: SessionDep) -> Response:
    """Receptionists may change only their password (email, name and languages are admin-managed)."""
    if not verify_password(user.password_hash, body.current_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    if body.current_password == body.new_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="New password must differ from the current one")
    user.password_hash = hash_password(body.new_password)
    user.password_changed_at = func.now()  # invalidates every token issued before this moment
    await session.commit()
    return Response(status_code=204)

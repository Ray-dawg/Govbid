"""Login, logout, and "who am I". The only unauthenticated route here is ``/auth/login``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from govbid.api.deps import client_ip, rate_limit, require_user
from govbid.auth import service
from govbid.auth.service import InvalidCredentials, Principal

router = APIRouter()


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


@router.post("/auth/login", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def login(body: LoginRequest, request: Request):
    try:
        token, principal, expires_at = await service.login(
            body.email, body.password, client_ip=client_ip(request)
        )
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail="Invalid email or password") from None
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "user": {"id": principal.user_id, "email": principal.email, "role": principal.role},
    }


@router.post("/auth/logout")
async def logout(principal: Principal = Depends(require_user)):
    await service.logout(principal)
    return {"status": "logged_out"}


@router.get("/auth/me")
async def me(principal: Principal = Depends(require_user)):
    return {"id": principal.user_id, "email": principal.email, "role": principal.role}

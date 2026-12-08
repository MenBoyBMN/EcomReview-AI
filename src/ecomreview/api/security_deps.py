"""API Security, JWT/Cookie Authentication, RBAC, and Shop Isolation dependencies."""

from __future__ import annotations

import logging
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException, Request, status

from ecomreview.api.auth import (
    SESSION_COOKIE_NAME,
    decode_access_token,
    is_production_env,
)

logger = logging.getLogger(__name__)

VALID_ROLES = {"admin", "owner", "cskh"}


@dataclass(frozen=True)
class AuthPrincipal:
    """Represents the authenticated caller (human user via JWT or machine via API key)."""

    user_id: int | None
    email: str
    full_name: str
    role: str
    allowed_shops: list[str] = field(default_factory=list)
    auth_type: str = "dev_bypass"  # 'jwt' | 'api_key' | 'dev_bypass'
    suspended_shops: dict[str, dict[str, Any]] = field(default_factory=dict, compare=False)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def can_access_shop(self, scenario_tag: str) -> bool:
        if self.is_admin or "*" in self.allowed_shops:
            return True
        return scenario_tag in self.allowed_shops


def _sanitize_reviewer_name(raw_name: str | None) -> str:
    """Strip control chars and spreadsheet formula prefixes from reviewer names."""
    if raw_name and raw_name.strip():
        clean = "".join(c for c in raw_name.strip() if c.isprintable() and c not in "\r\n\t")
        clean = clean.lstrip("=+@-")
        return (clean or "shop_owner")[:64]
    return "shop_owner"


def _extract_bearer_or_cookie_token(request: Request) -> str | None:
    """Extract JWT token from Authorization Bearer header or HttpOnly session cookie."""
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            return tok
    cookie_tok = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    return cookie_tok or None


def get_current_principal(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    x_reviewer: str | None = Header(default=None, alias="X-Reviewer"),
) -> AuthPrincipal:
    """Authenticate caller via JWT (Bearer/Cookie) or X-API-Key.

    In production (ECOMREVIEW_ENV=production), authentication is strictly fail-closed.
    In development/testing when ECOMREVIEW_API_KEY is unset and no JWT is provided,
    dev bypass preserves backward compatibility with existing unit/API tests.
    """
    cached = getattr(request.state, "principal", None)
    if isinstance(cached, AuthPrincipal):
        return cached

    # 1. Try JWT from Bearer header or HttpOnly Cookie
    token = _extract_bearer_or_cookie_token(request)
    if token:
        try:
            claims = decode_access_token(token)
        except jwt.ExpiredSignatureError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
            ) from exc
        except jwt.InvalidTokenError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token xác thực không hợp lệ.",
            ) from exc

        role = str(claims.get("role", "cskh")).lower()
        if role not in VALID_ROLES:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Vai trò tài khoản không hợp lệ.",
            )
        uid = int(claims["sub"]) if str(claims.get("sub", "")).isdigit() else None
        allowed_shops = [str(s) for s in (claims.get("allowed_shops") or [])]
        full_name = str(claims.get("name") or claims["email"])
        email = str(claims["email"])

        db = getattr(request.app.state, "db", None)
        suspended_shops: dict[str, dict[str, Any]] = {}
        if db is not None and uid is not None:
            db_user = db.get_user_by_id(uid)
            if not db_user:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=(
                        "Phiên đăng nhập đã bị thu hồi hoặc vô hiệu hóa. Vui lòng đăng nhập lại."
                    ),
                )
            lock_info = db.evaluate_user_lock_state(db_user)
            if lock_info is not None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=lock_info,
                    headers={"X-Account-Locked": "1"},
                )
            token_tv = int(claims.get("tv", 1))
            if int(db_user.get("token_version") or 1) != token_tv:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=(
                        "Phiên đăng nhập đã bị thu hồi hoặc vô hiệu hóa. Vui lòng đăng nhập lại."
                    ),
                )
            role = str(db_user.get("role") or role).lower()
            allowed_shops = [str(s) for s in (db_user.get("allowed_shops") or [])]
            full_name = str(db_user.get("full_name") or full_name)
            email = str(db_user.get("email") or email)
            if role in ("owner", "cskh") and "*" not in allowed_shops:
                shop_slugs = [s for s in allowed_shops if s and s != "*"]
                if shop_slugs:
                    shop_rows = db.list_pilot_shops(allowed_slugs=shop_slugs, include_inactive=True)
                    for srow in shop_rows:
                        if not srow.get("is_active"):
                            suspended_shops[str(srow["slug"])] = srow

        principal = AuthPrincipal(
            user_id=uid,
            email=email,
            full_name=full_name,
            role=role,
            allowed_shops=allowed_shops,
            auth_type="jwt",
            suspended_shops=suspended_shops,
        )
        request.state.principal = principal
        return principal

    # 2. Try X-API-Key (global key or scoped per-shop key)
    expected_key = os.getenv("ECOMREVIEW_API_KEY", "").strip()
    if x_api_key and x_api_key.strip():
        clean_key = x_api_key.strip()
        if expected_key and secrets.compare_digest(clean_key, expected_key):
            reviewer = _sanitize_reviewer_name(x_reviewer)
            principal = AuthPrincipal(
                user_id=None,
                email=reviewer,
                full_name=reviewer,
                role="admin",
                allowed_shops=["*"],
                auth_type="api_key",
            )
            request.state.principal = principal
            return principal

        db = getattr(request.app.state, "db", None)
        if db is not None:
            key_row = db.verify_shop_api_key(clean_key)
            if key_row is not None:
                principal = AuthPrincipal(
                    user_id=None,
                    email=f"apikey:{key_row['key_prefix']}",
                    full_name=str(key_row["name"]),
                    role=str(key_row["role"]),
                    allowed_shops=[str(key_row["scenario_tag"])],
                    auth_type="shop_api_key",
                )
                request.state.principal = principal
                return principal

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header.",
        )

    if expected_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header.",
        )

    # 3. Production fail-closed guard
    if is_production_env():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Vui lòng đăng nhập để truy cập hệ thống.",
        )

    # 4. Development / Test bypass when ECOMREVIEW_API_KEY is empty and not production
    reviewer = _sanitize_reviewer_name(x_reviewer)
    principal = AuthPrincipal(
        user_id=None,
        email=reviewer,
        full_name=reviewer,
        role="admin",
        allowed_shops=["*"],
        auth_type="dev_bypass",
    )
    request.state.principal = principal
    return principal


def require_api_key(
    principal: AuthPrincipal = Depends(get_current_principal),
) -> AuthPrincipal:
    """Backward-compatible dependency enforcing authentication (JWT or X-API-Key)."""
    return principal


def require_roles(*allowed_roles: str) -> Callable[..., AuthPrincipal]:
    """Dependency factory enforcing Role-Based Access Control (RBAC)."""
    allowed = {r.strip().lower() for r in allowed_roles}

    def _checker(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
        if principal.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Tài khoản vai trò '{principal.role}' không có quyền thực hiện thao tác này."
                ),
            )
        return principal

    return _checker


def assert_shop_access(principal: AuthPrincipal, scenario_tag: str) -> None:
    """Enforce per-shop tenant isolation and reject access to suspended shops."""
    if not principal.can_access_shop(scenario_tag):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Bạn không có quyền truy cập dữ liệu gian hàng '{scenario_tag}'.",
        )
    if not principal.is_admin and scenario_tag in principal.suspended_shops:
        s_info = principal.suspended_shops[scenario_tag]
        shop_name = str(s_info.get("name") or scenario_tag)
        reason = s_info.get("locked_reason") or ""
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "SHOP_SUSPENDED",
                "shop_slug": scenario_tag,
                "shop_name": shop_name,
                "reason": reason,
                "message": (
                    f"Gian hàng '{shop_name}' hiện đang bị Quản trị viên tạm khóa."
                    + (f" Lý do: {reason}" if reason else "")
                ),
            },
        )


def get_current_reviewer(
    request: Request,
    x_reviewer: str | None = Header(default=None, alias="X-Reviewer"),
) -> str:
    """Return authenticated reviewer identity (JWT email takes precedence over X-Reviewer)."""
    principal = getattr(request.state, "principal", None)
    if isinstance(principal, AuthPrincipal) and principal.auth_type == "jwt":
        return _sanitize_reviewer_name(principal.email)
    return _sanitize_reviewer_name(x_reviewer)


# CreBy: MenBoyBMN

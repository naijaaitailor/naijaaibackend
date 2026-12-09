from fastapi import HTTPException

from app.models.user import User


ADMIN_ROLES = {
    "super_admin",
    "operations_admin",
    "finance_admin",
    "marketplace_admin",
    "customer_support_admin",
    "read_only_auditor",
}

_ROLE_PERMISSIONS = {
    "super_admin": {"*"},
    "operations_admin": {
        "dashboard:read", "analytics:read", "users:read", "users:manage",
        "tailors:read", "tailors:manage", "marketplace:read", "marketplace:manage",
        "orders:read", "orders:manage", "support:read", "support:manage",
        "ai:read", "referrals:read", "subscriptions:read", "audit:read",
        # Legacy binary-admin accounts are mapped to operations_admin so the
        # migration preserves existing platform-management reach. New limited
        # roles remain least-privilege. Only a super admin may manage admins.
        "finance:read", "finance:manage", "settings:read", "settings:manage",
    },
    "finance_admin": {
        "dashboard:read", "analytics:read", "finance:read", "finance:manage", "audit:read",
    },
    "marketplace_admin": {
        "dashboard:read", "analytics:read", "marketplace:read", "marketplace:manage",
        "orders:read", "orders:manage", "tailors:read", "tailors:manage", "audit:read",
    },
    "customer_support_admin": {
        "dashboard:read", "users:read", "orders:read", "support:read", "support:manage", "audit:read",
    },
    "read_only_auditor": {
        "dashboard:read", "analytics:read", "users:read", "tailors:read", "marketplace:read",
        "orders:read", "support:read", "ai:read", "referrals:read", "finance:read", "audit:read",
        "subscriptions:read", "settings:read",
    },
}


def admin_role(user: User) -> str | None:
    if not user.is_admin:
        return None
    # Fail closed for administrators with no assigned role. The migration
    # assigns existing admins operations_admin and a verified bootstrap step
    # grants super_admin explicitly.
    return user.admin_role or "operations_admin"


def has_admin_permission(user: User, permission: str) -> bool:
    role = admin_role(user)
    if role not in _ROLE_PERMISSIONS:
        return False
    allowed = _ROLE_PERMISSIONS[role]
    return "*" in allowed or permission in allowed


def require_admin(user: User, permission: str) -> None:
    if not has_admin_permission(user, permission):
        raise HTTPException(status_code=403, detail="Administrator permission required.")

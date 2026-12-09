"""One-time operational commands for safe bootstrap tasks."""
import argparse
import getpass
import sys
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.core.security import hash_password, verify_password
from app.models.platform import AdminAuditLog
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.services.auth_service import normalize_phone
from app.services.wallet_service import create_wallet


def create_initial_admin(phone_number: str, email: str | None = None) -> int:
    phone = normalize_phone(phone_number)
    with SessionLocal() as db:
        if db.query(User.id).filter(User.is_admin.is_(True)).first():
            raise RuntimeError("An administrator already exists; no account was changed.")
        if db.query(User.id).filter(User.phone_number == phone).first():
            raise RuntimeError("That phone number belongs to an existing account; it was not modified.")

        password = getpass.getpass("Choose an administrator password (12+ characters): ")
        confirmation = getpass.getpass("Confirm administrator password: ")
        if password != confirmation:
            raise RuntimeError("Passwords did not match; no account was created.")
        if len(password) < 12 or len(password.encode("utf-8")) > 72:
            raise RuntimeError("Password must contain 12–72 UTF-8 bytes; no account was created.")

        user = User(
            phone_number=phone,
            email=email.strip().lower() if email else None,
            password_hash=hash_password(password),
            role_customer=False,
            role_tailor=False,
            is_active=True,
            is_phone_verified=True,
            is_admin=True,
            admin_role="super_admin",
        )
        db.add(user)
        try:
            db.flush()
            create_wallet(db, user.id)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise RuntimeError("The account could not be created because its phone or email is already registered.") from exc
        return user.id


def promote_verified_admin(phone_number: str) -> int:
    """Bootstrap one super admin by verifying the existing account password."""
    phone = normalize_phone(phone_number)
    with SessionLocal() as db:
        user = db.query(User).filter_by(phone_number=phone, is_admin=True, is_active=True).with_for_update().first()
        if user is None or not user.password_hash:
            raise RuntimeError("No active administrator account with that phone number was found.")
        if db.query(User.id).filter(User.is_admin.is_(True), User.is_active.is_(True), User.admin_role == "super_admin").first():
            raise RuntimeError("An active super administrator already exists; no account was changed.")
        password = getpass.getpass("Verify this administrator account password: ")
        if not verify_password(password, user.password_hash):
            raise RuntimeError("Password verification failed; no account was changed.")
        user.admin_role = "super_admin"
        db.query(RefreshToken).filter(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).update(
            {RefreshToken.revoked_at: datetime.now(timezone.utc)}, synchronize_session=False
        )
        db.add(AdminAuditLog(admin_id=user.id, action="admin.super_admin.bootstrapped",
                             target_type="user", target_id=str(user.id), details={"source": "verified-cli-bootstrap"}))
        db.commit()
        return user.id


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-admin", help="Create the initial super administrator if none exists.")
    create.add_argument("--phone", required=True, help="Administrator phone number in a supported format.")
    create.add_argument("--email", default=None, help="Optional administrator email.")
    promote = commands.add_parser("promote-super-admin", help="Promote one existing admin after password verification; intended for first setup only.")
    promote.add_argument("--phone", required=True, help="Phone number belonging to an existing active administrator.")
    args = parser.parse_args()
    if args.command == "create-admin":
        try:
            user_id = create_initial_admin(args.phone, args.email)
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"Created initial super administrator (user id {user_id}). No password was printed or stored in plain text.")
        return 0
    if args.command == "promote-super-admin":
        try:
            user_id = promote_verified_admin(args.phone)
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"Promoted existing administrator (user id {user_id}) after password verification. Existing sessions were revoked.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

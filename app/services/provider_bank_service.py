import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commission import CommissionSettlement
from app.models.provider_finance import ProviderBankAccount
from app.models.seller_marketplace import SellerApplication
from app.models.tailor import Tailor
from app.models.user import User
from app.services.paystack_service import paystack_request, paystack_request_data


def _cipher() -> Fernet:
    seed = settings.BANK_ACCOUNT_ENCRYPTION_KEY
    if not seed:
        if not settings.DEBUG:
            raise HTTPException(503, "Payout bank encryption is not configured.")
        # Development compatibility only. Production settings validation
        # requires a dedicated stable key before the app can start.
        seed = settings.JWT_SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(("naija-provider-bank-v1:" + seed).encode()).digest())
    return Fernet(key)


def encrypt_account_number(value: str) -> str:
    return _cipher().encrypt(value.encode()).decode()


def decrypt_account_number(value: str) -> str:
    try:
        return _cipher().decrypt(value.encode()).decode()
    except (InvalidToken, ValueError) as exc:
        # Existing rows may still use the historical JWT-derived cipher. Keep
        # read-only compatibility during a controlled key transition; never
        # re-encrypt rows automatically or rotate either key here.
        if settings.BANK_ACCOUNT_ENCRYPTION_KEY:
            try:
                legacy_key = base64.urlsafe_b64encode(
                    hashlib.sha256(("naija-provider-bank-v1:" + settings.JWT_SECRET_KEY).encode()).digest()
                )
                return Fernet(legacy_key).decrypt(value.encode()).decode()
            except (InvalidToken, ValueError):
                pass
        raise HTTPException(503, "Stored payout account details cannot be decrypted; contact support.") from exc


def require_approved_provider(db: Session, user_id: int) -> None:
    seller = db.query(SellerApplication.id).filter_by(user_id=user_id, status="approved").first()
    tailor = db.query(Tailor.id).filter_by(user_id=user_id, is_active=True, approval_status="approved").first()
    if not seller and not tailor:
        raise HTTPException(403, "An approved seller or tailor profile is required.")


def list_ng_banks() -> list[dict]:
    result = paystack_request_data("GET", "/bank?country=nigeria&perPage=200")
    if not isinstance(result, list):
        raise HTTPException(502, "Paystack returned an invalid bank list.")
    return [{"name": str(row.get("name", "")), "code": str(row.get("code", "")),
             "active": bool(row.get("active", True)), "country": row.get("country"),
             "currency": row.get("currency")} for row in result if isinstance(row, dict)]


def replace_bank_account(db: Session, *, user: User, bank_code: str, account_number: str) -> ProviderBankAccount:
    require_approved_provider(db, user.id)
    # Use the same provider row lock as withdrawal reservations so a beneficiary
    # cannot be changed while a settlement is being created or transferred.
    db.query(User.id).filter_by(id=user.id).with_for_update().first()
    pending = db.query(CommissionSettlement.id).filter(
        CommissionSettlement.provider_user_id == user.id,
        CommissionSettlement.status.in_(("pending", "approved", "initiating", "transfer_pending")),
    ).first()
    if pending:
        raise HTTPException(409, "Bank details cannot change while a settlement is pending.")
    resolved = paystack_request_data("GET", f"/bank/resolve?account_number={account_number}&bank_code={bank_code}")
    if not isinstance(resolved, dict):
        raise HTTPException(502, "Paystack returned invalid account verification details.")
    account_name = str(resolved.get("account_name") or "").strip()
    resolved_number = str(resolved.get("account_number") or "")
    if len(account_name) < 2 or resolved_number != account_number:
        raise HTTPException(422, "Paystack could not verify this bank account.")
    recipient = paystack_request("POST", "/transferrecipient", payload={
        "type": "nuban", "name": account_name, "account_number": account_number,
        "bank_code": bank_code, "currency": "NGN",
    })
    recipient_code = str(recipient.get("recipient_code") or "")
    if not recipient_code:
        raise HTTPException(502, "Paystack did not return a transfer-recipient code.")
    existing = db.query(ProviderBankAccount).filter_by(user_id=user.id).with_for_update().first()
    values = dict(bank_code=bank_code, bank_name=str(recipient.get("details", {}).get("bank_name") or ""),
        account_name=account_name, account_number_ciphertext=encrypt_account_number(account_number),
        account_number_last4=account_number[-4:], recipient_code=recipient_code, status="verified")
    if existing:
        for key, value in values.items():
            setattr(existing, key, value)
        db.flush()
        return existing
    row = ProviderBankAccount(user_id=user.id, **values)
    db.add(row)
    db.flush()
    return row


def bank_account_view(row: ProviderBankAccount) -> dict:
    return {"id": row.id, "bank_code": row.bank_code, "bank_name": row.bank_name,
        "account_name": row.account_name, "account_number_masked": f"******{row.account_number_last4}",
        "status": row.status, "created_at": row.created_at, "updated_at": row.updated_at}

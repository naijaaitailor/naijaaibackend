from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import verify_password
from app.dependencies.auth import get_current_user
from app.models.provider_finance import ProviderBankAccount
from app.models.user import User
from app.schemas.provider_finance import BankAccountReplace
from app.services.paystack_service import require_paystack_key
from app.services.provider_bank_service import bank_account_view, list_ng_banks, replace_bank_account

router = APIRouter()


@router.get("/banks")
def banks(user: User = Depends(get_current_user)):
    require_paystack_key()
    return list_ng_banks()


@router.get("/bank-account")
def my_bank_account(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(ProviderBankAccount).filter_by(user_id=user.id).first()
    return bank_account_view(row) if row else None


@router.put("/bank-account")
def set_bank_account(payload: BankAccountReplace, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not user.password_hash or not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(401, "Current password is incorrect.")
    require_paystack_key()
    row = replace_bank_account(db, user=user, bank_code=payload.bank_code, account_number=payload.account_number)
    db.commit()
    return bank_account_view(row)

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.platform import ReferralAward
from app.models.user import User
from app.schemas.platform import ReferralAwardClaim, ReferralSummaryOut
from app.services.platform_service import claim_referral_award, referral_summary

router = APIRouter()


@router.get("/me", response_model=ReferralSummaryOut)
def my_referrals(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return referral_summary(db, user.id)


@router.post("/awards/{award_id}/claim", response_model=ReferralSummaryOut)
def claim_award(award_id: int, payload: ReferralAwardClaim, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    claim_referral_award(db, user.id, award_id, payload.plan_slug)
    return referral_summary(db, user.id)

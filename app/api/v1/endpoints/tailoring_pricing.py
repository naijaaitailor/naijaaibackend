from decimal import Decimal
from math import asin, cos, radians, sin, sqrt

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.admin_permissions import require_admin
from app.dependencies.auth import get_current_user
from app.models.marketplace import Product
from app.models.tailor import Tailor
from app.models.tailoring_pricing import TailoringPriceRule, TailoringQuotation
from app.models.tailoring_request import TailoringRequest
from app.models.user import User
from app.services.platform_service import audit_admin_action
from app.models.wallet_transaction import WalletTransaction
from app.services.wallet_service import debit_wallet
from app.services.commission_service import snapshot_tailoring_commission
from app.schemas.refunds import RefundRequestIn
from app.services.refund_service import create_refund_request

router = APIRouter()


class PriceRuleWrite(BaseModel):
    state: str = Field(default="*", min_length=1, max_length=100)
    garment_type: str = Field(min_length=2, max_length=100)
    material_type: str = Field(min_length=2, max_length=100)
    complexity: str = Field(min_length=2, max_length=40)
    labor_min_kobo: int = Field(ge=0, le=1_000_000_000)
    labor_max_kobo: int = Field(ge=0, le=1_000_000_000)
    delivery_min_kobo: int = Field(default=0, ge=0, le=1_000_000_000)
    delivery_max_kobo: int = Field(default=0, ge=0, le=1_000_000_000)
    delivery_rate_kobo_per_km: int = Field(default=0, ge=0, le=100_000_000)
    active: bool = True


class EstimateRequest(BaseModel):
    state: str = Field(min_length=2, max_length=100)
    garment_type: str = Field(min_length=2, max_length=100)
    material_type: str = Field(min_length=2, max_length=100)
    complexity: str = Field(min_length=2, max_length=40)
    product_id: int | None = Field(default=None, gt=0)
    tailor_id: int | None = Field(default=None, gt=0)
    customer_latitude: float | None = Field(default=None, ge=-90, le=90)
    customer_longitude: float | None = Field(default=None, ge=-180, le=180)
    quantity: int = Field(default=1, ge=1, le=20)


class QuoteWrite(BaseModel):
    amount_kobo: int = Field(gt=0, le=1_000_000_000)
    note: str | None = Field(default=None, max_length=2000)


def _admin(user: User):
    require_admin(user, "settings:manage")


@router.post("/estimate")
def estimate_price(payload: EstimateRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rule = db.query(TailoringPriceRule).filter(
        TailoringPriceRule.active.is_(True),
        TailoringPriceRule.state.in_([payload.state.strip(), "*"]),
        TailoringPriceRule.garment_type.ilike(payload.garment_type.strip()),
        TailoringPriceRule.material_type.ilike(payload.material_type.strip()),
        TailoringPriceRule.complexity.ilike(payload.complexity.strip()),
    ).order_by(TailoringPriceRule.state.desc()).first()
    if rule is None:
        raise HTTPException(404, "No administrator pricing rule is configured for these selections.")
    if (payload.customer_latitude is None) != (payload.customer_longitude is None):
        raise HTTPException(422, "Customer latitude and longitude must be provided together.")
    if payload.customer_latitude is not None and payload.tailor_id is None:
        raise HTTPException(422, "A tailor selection is required to estimate distance-based delivery.")
    distance_km = None
    if payload.tailor_id is not None:
        tailor = db.query(Tailor).filter(Tailor.id == payload.tailor_id, Tailor.is_active.is_(True), Tailor.approval_status == "approved").first()
        if tailor is None: raise HTTPException(404, "Approved tailor profile not found.")
        if payload.customer_latitude is not None and tailor.business_latitude is not None and tailor.business_longitude is not None:
            lat1, lat2 = radians(payload.customer_latitude), radians(tailor.business_latitude)
            dlat, dlon = radians(tailor.business_latitude - payload.customer_latitude), radians(tailor.business_longitude - payload.customer_longitude)
            haversine = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
            distance_km = round(6371.0088 * 2 * asin(sqrt(haversine)), 2)
    material_total_kobo = None
    if payload.product_id is not None:
        product = db.query(Product).filter(Product.id == payload.product_id, Product.is_active.is_(True)).first()
        if product is None:
            raise HTTPException(404, "Selected material product was not found.")
        material_total_kobo = int(Decimal(str(product.price)) * 100) * payload.quantity
    historical_query = db.query(TailoringRequest.payment_amount_kobo).join(Tailor, Tailor.id == TailoringRequest.tailor_id).filter(
        Tailor.state.ilike(payload.state.strip()),
        TailoringRequest.garment_type.ilike(payload.garment_type.strip()),
        TailoringRequest.material_type.ilike(payload.material_type.strip()),
        TailoringRequest.complexity.ilike(payload.complexity.strip()),
        TailoringRequest.status == "completed", TailoringRequest.payment_status == "success",
        TailoringRequest.payment_amount_kobo.is_not(None))
    historical_count = historical_query.count()
    historical = [int(value[0]) for value in historical_query.order_by(TailoringRequest.payment_amount_kobo).all()] if historical_count >= 10 else []
    if len(historical) >= 10:
        labor_min = historical[(len(historical) - 1) // 4]
        labor_max = historical[(3 * (len(historical) - 1)) // 4]
        estimate_source = "verified_historical_prices"
    else:
        labor_min, labor_max = rule.labor_min_kobo, rule.labor_max_kobo
        estimate_source = "administrator_pricing_rule"
    distance_fee = int(round((distance_km or 0) * rule.delivery_rate_kobo_per_km))
    delivery_min = rule.delivery_min_kobo + distance_fee
    delivery_max = rule.delivery_max_kobo + distance_fee
    return {
        "currency": "NGN", "estimate_only": True, "source": estimate_source,
        "historical_sample_count": len(historical), "labor_min_kobo": labor_min, "labor_max_kobo": labor_max,
        "material_cost_kobo": material_total_kobo,
        "delivery_min_kobo": delivery_min, "delivery_max_kobo": delivery_max, "distance_km": distance_km,
        "total_min_kobo": labor_min + delivery_min + (material_total_kobo or 0),
        "total_max_kobo": labor_max + delivery_max + (material_total_kobo or 0),
        "material_cost_included": material_total_kobo is not None,
        "factors": {"state": payload.state, "garment_type": payload.garment_type,
            "material_type": payload.material_type, "complexity": payload.complexity,
            "delivery_pricing_configured": bool(rule.delivery_min_kobo or rule.delivery_max_kobo or rule.delivery_rate_kobo_per_km)},
        "note": "Estimate only. A tailor quotation is confirmed only after customer acceptance.",
    }


@router.post("/admin/price-rules", status_code=201)
def upsert_price_rule(payload: PriceRuleWrite, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    if payload.labor_max_kobo < payload.labor_min_kobo or payload.delivery_max_kobo < payload.delivery_min_kobo:
        raise HTTPException(422, "Maximum labor price must be at least the minimum.")
    values = payload.model_dump()
    row = db.query(TailoringPriceRule).filter_by(state=values["state"], garment_type=values["garment_type"], material_type=values["material_type"], complexity=values["complexity"]).with_for_update().first()
    if row is None:
        row = TailoringPriceRule(**values, updated_by=user.id)
        db.add(row)
    else:
        for key, value in values.items(): setattr(row, key, value)
        row.updated_by = user.id
    db.flush()
    audit_admin_action(db, user.id, "tailoring.price_rule.updated", "tailoring_price_rule", row.id, values)
    db.commit(); db.refresh(row)
    return {"id": row.id, **values}


@router.get("/admin/price-rules")
def list_price_rules(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _admin(user)
    rows = db.query(TailoringPriceRule).order_by(TailoringPriceRule.state, TailoringPriceRule.garment_type).all()
    return [{"id": r.id, "state": r.state, "garment_type": r.garment_type, "material_type": r.material_type,
        "complexity": r.complexity, "labor_min_kobo": r.labor_min_kobo, "labor_max_kobo": r.labor_max_kobo,
        "delivery_min_kobo": r.delivery_min_kobo, "delivery_max_kobo": r.delivery_max_kobo,
        "delivery_rate_kobo_per_km": r.delivery_rate_kobo_per_km, "active": r.active} for r in rows]


@router.post("/requests/{request_id}/quotations", status_code=201)
def submit_quotation(request_id: int, payload: QuoteWrite, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    request = db.query(TailoringRequest).filter(TailoringRequest.id == request_id).with_for_update().first()
    if request is None: raise HTTPException(404, "Tailoring request not found.")
    tailor = db.query(Tailor).filter(Tailor.id == request.tailor_id, Tailor.user_id == user.id, Tailor.is_active.is_(True), Tailor.approval_status == "approved").first()
    if not tailor: raise HTTPException(403, "Only the assigned approved tailor can submit a quotation.")
    if request.payment_status == "success":
        raise HTTPException(409, "A paid tailoring request cannot receive a new quotation.")
    if request.status not in {"pending", "accepted", "processing"}:
        raise HTTPException(409, "A quotation cannot be submitted for this request status.")
    version = (db.query(TailoringQuotation.version).filter_by(tailoring_request_id=request.id).order_by(TailoringQuotation.version.desc()).first() or (0,))[0] + 1
    db.query(TailoringQuotation).filter(TailoringQuotation.tailoring_request_id == request.id, TailoringQuotation.status.in_(["pending", "accepted"])).update({"status": "superseded"}, synchronize_session=False)
    row = TailoringQuotation(tailoring_request_id=request.id, version=version, amount_kobo=payload.amount_kobo, note=payload.note, created_by=user.id, status="pending")
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "version": row.version, "amount_kobo": row.amount_kobo, "currency": row.currency, "status": row.status, "note": row.note}


@router.get("/requests/{request_id}/quotations")
def quotation_history(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    request = db.query(TailoringRequest).filter_by(id=request_id).first()
    if request is None: raise HTTPException(404, "Tailoring request not found.")
    tailor = db.query(Tailor.id).filter_by(id=request.tailor_id, user_id=user.id).first()
    if request.customer_id != user.id and tailor is None:
        if not user.is_admin: raise HTTPException(403, "You cannot view these quotations.")
        require_admin(user, "tailors:read")
    rows = db.query(TailoringQuotation).filter_by(tailoring_request_id=request.id).order_by(TailoringQuotation.version).all()
    return [{"id": r.id, "version": r.version, "amount_kobo": r.amount_kobo, "currency": r.currency,
        "status": r.status, "note": r.note, "created_at": r.created_at} for r in rows]


@router.post("/requests/{request_id}/quotations/{quotation_id}/respond")
def respond_to_quotation(request_id: int, quotation_id: int, accept: bool = Query(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    request = db.query(TailoringRequest).filter_by(id=request_id).with_for_update().first()
    row = db.query(TailoringQuotation).filter_by(id=quotation_id, tailoring_request_id=request_id).with_for_update().first()
    if request is None or row is None: raise HTTPException(404, "Quotation not found.")
    if request.customer_id != user.id: raise HTTPException(403, "Only the customer can respond to this quotation.")
    if row.status != "pending": raise HTTPException(409, "This quotation has already been answered.")
    row.status = "accepted" if accept else "rejected"
    row.responded_by = user.id
    if accept:
        for other in db.query(TailoringQuotation).filter(TailoringQuotation.tailoring_request_id == request.id, TailoringQuotation.id != row.id, TailoringQuotation.status == "pending").all(): other.status = "superseded"
        tailor = db.query(Tailor).filter_by(id=request.tailor_id).first()
        if tailor is None:
            raise HTTPException(409, "The assigned tailor profile is unavailable.")
        # Freeze the rate when the customer accepts the quote; later configuration
        # changes must never reprice an already accepted service.
        snapshot_tailoring_commission(db, request, row, tailor.user_id)
    db.commit()
    return {"id": row.id, "status": row.status, "accepted_before_payment": True}


@router.post("/requests/{request_id}/pay-with-wallet")
def pay_accepted_quotation(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    request = db.query(TailoringRequest).filter_by(id=request_id, customer_id=user.id).with_for_update().first()
    if request is None:
        raise HTTPException(404, "Tailoring request not found.")
    if request.payment_status == "success":
        quotation = db.query(TailoringQuotation).filter_by(tailoring_request_id=request.id, status="paid").order_by(TailoringQuotation.version.desc()).first()
        if quotation is None:
            raise HTTPException(409, "Paid quotation history is inconsistent; contact support.")
        tx = db.query(WalletTransaction).filter_by(reference=f"TAILORQUOTE_{quotation.id}").first()
        return {"request_id": request.id, "quotation_id": quotation.id, "payment_status": "success", "amount_kobo": quotation.amount_kobo, "wallet_transaction_id": tx.id if tx else None}
    quotation = db.query(TailoringQuotation).filter_by(tailoring_request_id=request.id, status="accepted").order_by(TailoringQuotation.version.desc()).with_for_update().first()
    if quotation is None:
        raise HTTPException(409, "Accept a tailor quotation before paying.")
    reference = f"TAILORQUOTE_{quotation.id}"
    try:
        tx = debit_wallet(db, user_id=user.id, amount_kobo=quotation.amount_kobo,
            description=f"Payment for tailoring request {request.request_number}", reference=reference)
    except HTTPException:
        db.rollback()
        raise
    request.payment_status = "success"
    request.payment_amount_kobo = quotation.amount_kobo
    quotation.status = "paid"
    tailor = db.query(Tailor).filter_by(id=request.tailor_id).first()
    commission = snapshot_tailoring_commission(db, request, quotation, tailor.user_id)
    from app.services.commission_service import mark_commission_paid
    mark_commission_paid(db, source_type="tailoring_quotation", source_id=quotation.id)
    from app.services.financial_ledger_service import record_order_payment_allocation
    record_order_payment_allocation(db, payment_reference=reference, customer_id=user.id,
        allocations=[{"provider_user_id": tailor.user_id, "gross_kobo": quotation.amount_kobo,
                      "commission_kobo": commission.commission_kobo}],
        payment_method="wallet", source_type="tailoring_quotation", source_id=quotation.id,
        total_kobo=quotation.amount_kobo)
    db.commit()
    return {"request_id": request.id, "quotation_id": quotation.id, "payment_status": "success", "amount_kobo": quotation.amount_kobo, "wallet_transaction_id": tx.id}


@router.post("/requests/{request_id}/refund-requests", status_code=201)
def request_tailoring_refund(request_id: int, payload: RefundRequestIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    request = db.query(TailoringRequest).filter_by(id=request_id, customer_id=user.id).first()
    if request is None:
        raise HTTPException(404, "Tailoring request not found.")
    quote = db.query(TailoringQuotation).filter_by(tailoring_request_id=request.id, status="paid").order_by(TailoringQuotation.version.desc()).first()
    if quote is None:
        raise HTTPException(409, "Only a paid tailoring quotation can be refunded.")
    row = create_refund_request(db, source_type="tailoring_quotation", source_id=quote.id,
        customer_id=user.id, amount_kobo=payload.amount_kobo,
        idempotency_key=payload.idempotency_key, reason=payload.reason)
    db.commit()
    return {"id": row.id, "reference": row.reference, "amount_kobo": row.amount_kobo,
        "status": row.status, "message": "Refund request sent for administrator review."}

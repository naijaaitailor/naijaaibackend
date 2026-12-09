import hashlib
import json
import secrets
from decimal import Decimal
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.core.admin_permissions import admin_role, require_admin
from app.dependencies.auth import get_current_user
from app.models.marketplace import Order, OrderItem, OrderStatusEvent, Product
from app.models.marketplace_checkout import MarketplaceCheckout, MarketplaceCheckoutOrder
from app.models.measurement import Measurement
from app.models.user import User
from app.models.messaging import Notification
from app.models.seller_marketplace import ProductVariant, SellerApplication
from app.schemas.orders import OrderCreate, OrderOut, StatusUpdate
from app.schemas.refunds import RefundRequestIn
from app.services.refund_service import create_refund_request

router = APIRouter()

@router.post("", response_model=OrderOut, status_code=201)
def place_order(payload: OrderCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user), idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=80)):
    if not idempotency_key.strip():
        raise HTTPException(422, "Invalid idempotency key.")
    request_signature = json.dumps({
        "seller_id": payload.seller_id,
        "items": sorted((line.product_id, line.variant_id, line.quantity) for line in payload.items),
        "delivery_address": payload.delivery_address.strip(),
        "measurement_id": payload.measurement_id,
        "customer_note": payload.customer_note,
        "payment_method": payload.payment_method,
    }, sort_keys=True, separators=(",", ":"))
    request_hash = hashlib.sha256(request_signature.encode()).hexdigest()
    existing = db.query(Order).options(joinedload(Order.items), joinedload(Order.events)).filter(
        Order.customer_id == user.id, Order.idempotency_key == idempotency_key.strip()
    ).first()
    if existing:
        if existing.request_hash != request_hash:
            raise HTTPException(409, "This checkout key was already used for different order details.")
        return existing
    if payload.seller_id == user.id: raise HTTPException(400, "You cannot order from your own shop.")
    if payload.measurement_id is not None and not db.query(Measurement).filter(Measurement.id == payload.measurement_id, Measurement.user_id == user.id).first():
        raise HTTPException(404, "Measurement profile not found.")
    order_lines = []
    if not db.query(SellerApplication.id).filter(SellerApplication.user_id == payload.seller_id, SellerApplication.status == "approved").first():
        raise HTTPException(403, "Orders can only be placed with an approved seller.")
    subtotal = Decimal("0.00")
    seen = set()
    for line in payload.items:
        line_key = (line.product_id, line.variant_id)
        if line_key in seen: raise HTTPException(422, "Each product variant may appear only once; adjust its quantity.")
        seen.add(line_key)
        product = db.query(Product).filter(Product.id == line.product_id).with_for_update().first()
        if not product or not product.is_active: raise HTTPException(404, f"Product {line.product_id} not found.")
        if product.seller_id != payload.seller_id: raise HTTPException(422, "All items must belong to the selected seller.")
        variant = None
        if line.variant_id is not None:
            variant = db.query(ProductVariant).filter(ProductVariant.id == line.variant_id, ProductVariant.product_id == product.id).with_for_update().first()
            if not variant: raise HTTPException(404, "Product variant not found.")
            if variant.stock_quantity < line.quantity: raise HTTPException(409, f"Insufficient stock for {variant.name}.")
        elif product.stock_quantity < line.quantity: raise HTTPException(409, f"Insufficient stock for {product.name}.")
        unit_price = Decimal(str(variant.price if variant and variant.price is not None else product.price)); subtotal += unit_price * line.quantity
        order_lines.append((product, variant, line.quantity, unit_price))
    # Delivery has no server-side rate configured yet, so it stays zero until a
    # trusted delivery quote service is added. Never accept a client total/fee.
    delivery_fee = Decimal("0.00")
    order = Order(order_number="NAT-" + secrets.token_hex(6).upper(), customer_id=user.id, seller_id=payload.seller_id,
                  status="pending", subtotal=subtotal, delivery_fee=delivery_fee, total=subtotal + delivery_fee,
                  delivery_address=payload.delivery_address.strip(), requested_measurement_id=payload.measurement_id,
                  customer_note=payload.customer_note, payment_method=payload.payment_method, payment_status="pending",
                  idempotency_key=idempotency_key.strip(), request_hash=request_hash)
    db.add(order); db.flush()
    for product, variant, qty, unit_price in order_lines:
        if variant: variant.stock_quantity -= qty
        else: product.stock_quantity -= qty
        db.add(OrderItem(order_id=order.id, product_id=product.id, variant_id=variant.id if variant else None, product_name=product.name + (f" · {variant.name}" if variant else ""), unit_price=unit_price, quantity=qty))
    db.add(OrderStatusEvent(order_id=order.id, actor_id=user.id, status="pending", note="Order placed"))
    db.add(Notification(user_id=payload.seller_id, event_type="order_update", title="New order", body=f"Order {order.order_number} has been placed.", order_id=order.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            existing = db.query(Order).options(joinedload(Order.items), joinedload(Order.events)).filter(
                Order.customer_id == user.id, Order.idempotency_key == idempotency_key.strip()
            ).first()
            if existing and existing.request_hash == request_hash:
                return existing
            if existing:
                raise HTTPException(409, "This checkout key was already used for different order details.")
        raise
    return db.query(Order).options(joinedload(Order.items), joinedload(Order.events)).filter(Order.id == order.id).one()

@router.get("", response_model=list[OrderOut])
def list_my_orders(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = db.query(Order).options(joinedload(Order.items), joinedload(Order.events))
    if not user.is_admin:
        query = query.filter((Order.customer_id == user.id) | (Order.seller_id == user.id))
    else:
        require_admin(user, "orders:read")
    rows = query.order_by(Order.created_at.desc()).offset(offset).limit(limit).all()
    if user.is_admin and admin_role(user) == "read_only_auditor":
        return [_redact_order_address(row) for row in rows]
    return rows


def _redact_order_address(row: Order):
    data = OrderOut.model_validate(row).model_dump()
    data["delivery_address"] = "[REDACTED]"
    data["customer_note"] = None
    return data

@router.get("/customer", response_model=list[OrderOut])
def customer_orders(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.query(Order).options(joinedload(Order.items), joinedload(Order.events)).filter(Order.customer_id == user.id).order_by(Order.created_at.desc()).offset(offset).limit(limit).all()

@router.get("/tailor", response_model=list[OrderOut])
def tailor_orders(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.query(Order).options(joinedload(Order.items), joinedload(Order.events)).filter(Order.seller_id == user.id).order_by(Order.created_at.desc()).offset(offset).limit(limit).all()

@router.get("/{order_id}", response_model=OrderOut)
def get_order(order_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(Order).options(joinedload(Order.items), joinedload(Order.events)).filter(Order.id == order_id).first()
    if not row: raise HTTPException(404, "Order not found.")
    if user.id not in (row.customer_id, row.seller_id):
        if not user.is_admin: raise HTTPException(403, "You cannot view this order.")
        require_admin(user, "orders:read")
    if user.is_admin and admin_role(user) == "read_only_auditor":
        return _redact_order_address(row)
    return row


@router.post("/{order_id}/refund-requests", status_code=201)
def request_order_refund(order_id: int, payload: RefundRequestIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = create_refund_request(db, source_type="marketplace_order", source_id=order_id,
        customer_id=user.id, amount_kobo=payload.amount_kobo,
        idempotency_key=payload.idempotency_key, reason=payload.reason)
    db.commit()
    return {"id": row.id, "reference": row.reference, "amount_kobo": row.amount_kobo,
        "status": row.status, "message": "Refund request sent for administrator review."}

@router.patch("/{order_id}/status", response_model=OrderOut)
def update_order_status(order_id: int, payload: StatusUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if not row: raise HTTPException(404, "Order not found.")
    checkout_link = db.query(MarketplaceCheckoutOrder).filter(MarketplaceCheckoutOrder.order_id == row.id).first()
    if checkout_link:
        checkout = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.id == checkout_link.checkout_id).with_for_update().first()
        if checkout is None or checkout.status != "success":
            raise HTTPException(409, "This order cannot be managed until the shared checkout is paid and verified.")
    seller_steps = {"pending": {"accepted", "declined"}, "accepted": {"processing", "cancelled"}, "processing": {"ready", "cancelled"}, "ready": {"shipped", "delivered"}, "shipped": {"delivered"}}
    # The customer, rather than the seller, confirms delivery before funds are
    # released to withdrawable earnings.
    customer_steps = {"pending": {"cancelled"}, "delivered": {"completed"}}
    if user.id == row.seller_id or user.is_admin:
        if user.is_admin and user.id != row.seller_id:
            require_admin(user, "orders:manage")
        if user.id == row.seller_id and not user.is_admin and not db.query(SellerApplication.id).filter(SellerApplication.user_id == user.id, SellerApplication.status == "approved").first():
            raise HTTPException(403, "An approved seller account is required to manage orders.")
        allowed = seller_steps.get(row.status, set())
    elif user.id == row.customer_id:
        allowed = customer_steps.get(row.status, set())
    else: raise HTTPException(403, "You cannot change this order.")
    if payload.status not in allowed: raise HTTPException(409, f"Cannot change order from {row.status} to {payload.status}.")
    row.status = payload.status
    db.add(OrderStatusEvent(order_id=row.id, actor_id=user.id, status=payload.status, note=payload.note))
    recipient_ids = {row.customer_id, row.seller_id} if user.is_admin else {row.customer_id if user.id == row.seller_id else row.seller_id}
    for recipient_id in recipient_ids - {user.id}:
        db.add(Notification(user_id=recipient_id, event_type="order_update", title="Order update", body=f"Order {row.order_number} is now {payload.status}.", order_id=row.id))
    # Return reserved inventory for cancellations or seller declines.
    if payload.status in {"cancelled", "declined"}:
        for item in db.query(OrderItem).filter(OrderItem.order_id == row.id).all():
            if item.product_id:
                if item.variant_id:
                    variant = db.query(ProductVariant).filter(ProductVariant.id == item.variant_id).with_for_update().first()
                    if variant: variant.stock_quantity += item.quantity
                else:
                    product = db.query(Product).filter(Product.id == item.product_id).with_for_update().first()
                    if product: product.stock_quantity += item.quantity
    if payload.status == "completed":
        if row.payment_status != "success":
            raise HTTPException(409, "Only a paid order can release provider earnings.")
        from app.models.commission import CommissionRecord
        from app.services.financial_ledger_service import release_provider_earnings
        commission = db.query(CommissionRecord).filter_by(source_type="marketplace_order", source_id=row.id).with_for_update().first()
        if commission is None:
            raise HTTPException(409, "This legacy order has no frozen commission snapshot and cannot release earnings automatically.")
        release_provider_earnings(db, source_type="marketplace_order", source_id=row.id,
            provider_user_id=row.seller_id,
            net_kobo=commission.gross_kobo - commission.commission_kobo,
            commission_kobo=commission.commission_kobo,
            payment_source_type="marketplace_checkout" if checkout_link else "marketplace_order",
            payment_source_id=checkout_link.checkout_id if checkout_link else row.id)
    db.commit()
    return db.query(Order).options(joinedload(Order.items), joinedload(Order.events)).filter(Order.id == row.id).one()

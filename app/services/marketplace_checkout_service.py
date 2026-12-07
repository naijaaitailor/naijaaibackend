import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlparse

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.models.cart import Cart, CartItem
from app.models.marketplace import Order, OrderItem, OrderStatusEvent, Product
from app.models.marketplace_checkout import MarketplaceCheckout, MarketplaceCheckoutOrder
from app.models.messaging import Notification
from app.models.seller_marketplace import ProductVariant, SellerApplication
from app.models.user import User
from app.models.wallet import Wallet
from app.services.paystack_service import paystack_request, require_paystack_key
from app.services.wallet_service import debit_wallet, kobo_to_naira, naira_to_kobo


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _order_rows(db: Session, checkout_id: int) -> list[Order]:
    return (
        db.query(Order)
        .join(MarketplaceCheckoutOrder, MarketplaceCheckoutOrder.order_id == Order.id)
        .options(joinedload(Order.items), joinedload(Order.events))
        .filter(MarketplaceCheckoutOrder.checkout_id == checkout_id)
        .order_by(Order.id)
        .all()
    )


def checkout_payload(db: Session, checkout: MarketplaceCheckout) -> dict:
    return {
        "id": checkout.id,
        "reference": checkout.reference,
        "amount_kobo": checkout.amount_kobo,
        "amount_naira": str(kobo_to_naira(checkout.amount_kobo)),
        "currency": checkout.currency,
        "payment_method": checkout.payment_method,
        "status": checkout.status,
        "authorization_url": checkout.authorization_url,
        "access_code": checkout.access_code,
        "expires_at": checkout.expires_at,
        "paid_at": checkout.paid_at,
        "orders": _order_rows(db, checkout.id),
    }


def _linked_orders(db: Session, checkout: MarketplaceCheckout) -> list[Order]:
    return _order_rows(db, checkout.id)


def _release_reserved_stock(db: Session, checkout: MarketplaceCheckout, *, state: str, note: str) -> None:
    """Release stock exactly once while transitioning an unpaid checkout."""
    if checkout.status not in {"pending", "initializing"}:
        return
    for order in _linked_orders(db, checkout):
        for item in order.items:
            if item.variant_id is not None:
                variant = db.query(ProductVariant).filter(ProductVariant.id == item.variant_id).with_for_update().first()
                if variant:
                    variant.stock_quantity += item.quantity
            elif item.product_id is not None:
                product = db.query(Product).filter(Product.id == item.product_id).with_for_update().first()
                if product:
                    product.stock_quantity += item.quantity
        order.status = "cancelled"
        order.payment_status = "failed"
        db.add(OrderStatusEvent(order_id=order.id, actor_id=checkout.customer_id, status="cancelled", note=note))
    checkout.status = state


def _parse_paid_at(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except ValueError:
        return None


def _confirm_paystack_success(db: Session, checkout: MarketplaceCheckout, data: dict) -> MarketplaceCheckout:
    reference = data.get("reference")
    if reference != checkout.reference:
        raise HTTPException(status_code=400, detail="Paystack payment reference does not match this checkout.")
    try:
        provider_amount = int(data.get("amount", -1))
    except (TypeError, ValueError):
        provider_amount = -1
    if provider_amount != checkout.amount_kobo:
        raise HTTPException(status_code=400, detail="Paystack payment amount does not match this checkout.")
    if str(data.get("currency", "")).upper() != checkout.currency:
        raise HTTPException(status_code=400, detail="Paystack payment currency does not match this checkout.")
    if data.get("status") != "success":
        if data.get("status") in {"failed", "abandoned", "reversed"} and checkout.status in {"pending", "initializing"}:
            _release_reserved_stock(db, checkout, state="failed", note="Paystack payment failed; reserved stock was released.")
        elif checkout.status in {"pending", "initializing"} and _as_utc(checkout.expires_at) <= _utc_now():
            _release_reserved_stock(db, checkout, state="expired", note="Checkout expired; reserved stock was released.")
        return checkout

    if checkout.status == "success":
        return checkout
    orders = _linked_orders(db, checkout)
    late_payment = checkout.status in {"expired", "failed", "cancelled"}
    if late_payment:
        # A provider may report a late success after an expired reservation.
        # Reacquire inventory under row locks or require a refund; never oversell.
        locked: list[tuple[Product | None, ProductVariant | None, int]] = []
        for order in orders:
            for item in order.items:
                product = db.query(Product).filter(Product.id == item.product_id).with_for_update().first() if item.product_id else None
                variant = db.query(ProductVariant).filter(ProductVariant.id == item.variant_id).with_for_update().first() if item.variant_id else None
                locked.append((product, variant, item.quantity))
        if any((variant.stock_quantity if variant else product.stock_quantity if product else 0) < qty for product, variant, qty in locked):
            checkout.status = "refund_pending"
            checkout.payment_metadata = {**(checkout.payment_metadata or {}), "late_success": True, "refund_reason": "inventory_unavailable"}
            for order in orders:
                order.payment_status = "refund_pending"
            from app.services.financial_ledger_service import record_unallocated_external_payment
            record_unallocated_external_payment(db, reference=checkout.reference,
                source_type="marketplace_checkout", source_id=checkout.id,
                amount_kobo=checkout.amount_kobo, reason="inventory_unavailable")
            return checkout
        for product, variant, qty in locked:
            if variant:
                variant.stock_quantity -= qty
            elif product:
                product.stock_quantity -= qty
    elif checkout.status not in {"pending", "initializing"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This checkout cannot be marked paid.")

    allocations = []
    from app.models.commission import CommissionRecord
    from app.services.commission_service import snapshot_order_commission
    for order in orders:
        order.payment_status = "success"
        commission = db.query(CommissionRecord).filter_by(source_type="marketplace_order", source_id=order.id).with_for_update().first()
        if commission is None:
            commission = snapshot_order_commission(db, order)
        order_gross_kobo = naira_to_kobo(Decimal(str(order.total)))
        if order_gross_kobo != commission.gross_kobo:
            raise HTTPException(status_code=409, detail="Order payment and frozen commission bases do not reconcile.")
        allocations.append({"provider_user_id": order.seller_id, "gross_kobo": order_gross_kobo,
                            "commission_kobo": commission.commission_kobo})
        from app.services.commission_service import mark_commission_paid
        mark_commission_paid(db, source_type="marketplace_order", source_id=order.id)
        if late_payment:
            order.status = "pending"
            db.add(OrderStatusEvent(order_id=order.id, actor_id=checkout.customer_id, status="pending", note="Late payment confirmed and inventory reacquired."))
    from app.services.financial_ledger_service import record_order_payment_allocation
    try:
        provider_fee_kobo = int(data.get("fees") or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="Paystack returned an invalid processing fee.") from exc
    if provider_fee_kobo < 0 or provider_fee_kobo > checkout.amount_kobo:
        raise HTTPException(status_code=409, detail="Paystack processing fee does not reconcile to the checkout amount.")
    record_order_payment_allocation(db, payment_reference=checkout.reference, customer_id=checkout.customer_id,
        allocations=allocations, payment_method="paystack", source_type="marketplace_checkout",
        source_id=checkout.id, total_kobo=checkout.amount_kobo, processing_fee_kobo=provider_fee_kobo)
    checkout.status = "success"
    checkout.paid_at = _parse_paid_at(data.get("paid_at")) or _utc_now()
    checkout.payment_metadata = {
        **(checkout.payment_metadata or {}),
        "provider": "paystack",
        "channel": data.get("channel"),
        "paid_at": data.get("paid_at"),
        "provider_transaction_id": str(data.get("id")) if data.get("id") is not None else None,
    }
    _clear_customer_cart(db, checkout.customer_id)
    return checkout


def _clear_customer_cart(db: Session, customer_id: int) -> None:
    cart = db.query(Cart).filter(Cart.user_id == customer_id).with_for_update().first()
    if cart:
        db.query(CartItem).filter(CartItem.cart_id == cart.id).delete(synchronize_session=False)


def _verify_expired(db: Session, checkout: MarketplaceCheckout) -> MarketplaceCheckout:
    if checkout.status not in {"pending", "initializing"} or _as_utc(checkout.expires_at) > _utc_now():
        return checkout
    if checkout.payment_method != "paystack":
        checkout = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.id == checkout.id).with_for_update().first()
        if checkout and checkout.status in {"pending", "initializing"}:
            _release_reserved_stock(db, checkout, state="expired", note="Checkout expired; reserved stock was released.")
        return checkout
    # Verify before releasing: a Paystack payment may have completed just before
    # the customer returned from the hosted page.
    data = paystack_request("GET", f"/transaction/verify/{checkout.reference}")
    checkout = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.id == checkout.id).with_for_update().first()
    if checkout is None or checkout.status not in {"pending", "initializing"}:
        return checkout
    if data.get("status") == "success":
        return _confirm_paystack_success(db, checkout, data)
    _release_reserved_stock(db, checkout, state="expired", note="Checkout expired; reserved stock was released.")
    return checkout


def _cart_snapshot(db: Session, customer: User, delivery_address: str) -> tuple[dict[int, list], list[tuple], int, str]:
    cart = db.query(Cart).filter(Cart.user_id == customer.id).with_for_update().first()
    if cart is None:
        raise HTTPException(status_code=400, detail="Your cart is empty.")
    lines = db.query(CartItem).filter(CartItem.cart_id == cart.id).order_by(CartItem.product_id, CartItem.variant_id, CartItem.id).all()
    if not lines:
        raise HTTPException(status_code=400, detail="Your cart is empty.")
    grouped: dict[int, list] = {}
    priced_lines: list[tuple] = []
    subtotal = Decimal("0.00")
    signature_lines = []
    for line in lines:
        product = db.query(Product).filter(Product.id == line.product_id).with_for_update().first()
        if product is None or not product.is_active:
            raise HTTPException(status_code=409, detail=f"Product {line.product_id} is no longer available.")
        if product.seller_id == customer.id:
            raise HTTPException(status_code=400, detail="You cannot purchase products from your own shop.")
        approved = db.query(SellerApplication.id).filter(SellerApplication.user_id == product.seller_id, SellerApplication.status == "approved").first()
        if not approved:
            raise HTTPException(status_code=409, detail=f"Seller for {product.name} is not approved.")
        if product.currency.upper() != "NGN":
            raise HTTPException(status_code=409, detail="Marketplace checkout currently supports NGN products only.")
        variant = None
        if line.variant_id is not None:
            variant = db.query(ProductVariant).filter(ProductVariant.id == line.variant_id, ProductVariant.product_id == product.id).with_for_update().first()
            if variant is None:
                raise HTTPException(status_code=409, detail=f"A selected option for {product.name} is no longer available.")
        stock = variant.stock_quantity if variant else product.stock_quantity
        if stock < line.quantity:
            raise HTTPException(status_code=409, detail=f"Insufficient stock for {product.name}.")
        unit_price = Decimal(str(variant.price if variant and variant.price is not None else product.price)).quantize(Decimal("0.01"))
        if unit_price < 0:
            raise HTTPException(status_code=409, detail=f"Product {product.name} has an invalid price.")
        line_total = unit_price * line.quantity
        subtotal += line_total
        grouped.setdefault(product.seller_id, []).append((product, variant, line.quantity, unit_price))
        priced_lines.append((product, variant, line.quantity, unit_price))
        signature_lines.append({"product_id": product.id, "variant_id": variant.id if variant else None, "quantity": line.quantity, "unit_price": str(unit_price)})
    request_hash = hashlib.sha256(json.dumps({"items": signature_lines, "delivery_address": delivery_address.strip()}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return grouped, priced_lines, naira_to_kobo(subtotal), request_hash


def quote_cart(db: Session, customer: User) -> dict:
    active = db.query(MarketplaceCheckout).filter(
        MarketplaceCheckout.customer_id == customer.id,
        MarketplaceCheckout.status.in_(["pending", "initializing", "refund_pending"]),
    ).order_by(MarketplaceCheckout.id.desc()).first()
    if active and active.status in {"pending", "initializing"} and _as_utc(active.expires_at) <= _utc_now():
        active = _verify_expired(db, active)
        db.commit()
    if active and active.status in {"pending", "initializing", "success", "refund_pending"}:
        seller_quotes = []
        for order in _linked_orders(db, active):
            seller = db.query(SellerApplication).filter(SellerApplication.user_id == order.seller_id).first()
            seller_quotes.append({
                "seller_id": order.seller_id,
                "seller_name": seller.business_name if seller else f"Seller {order.seller_id}",
                "item_count": sum(item.quantity for item in order.items),
                "subtotal_kobo": naira_to_kobo(Decimal(str(order.subtotal))),
                "subtotal_naira": str(Decimal(str(order.subtotal)).quantize(Decimal("0.01"))),
            })
        return {
            "amount_kobo": active.amount_kobo,
            "amount_naira": str(kobo_to_naira(active.amount_kobo)),
            "currency": "NGN",
            "delivery_fee_kobo": 0,
            "sellers": seller_quotes,
            "active_checkout": checkout_payload(db, active),
        }
    grouped, _, total_kobo, _ = _cart_snapshot(db, customer, "quote")
    sellers = []
    for seller_id, lines in sorted(grouped.items()):
        application = db.query(SellerApplication).filter(SellerApplication.user_id == seller_id, SellerApplication.status == "approved").first()
        subtotal = sum((price * quantity for _, _, quantity, price in lines), Decimal("0.00"))
        sellers.append({"seller_id": seller_id, "seller_name": application.business_name if application else f"Seller {seller_id}",
                        "item_count": sum(quantity for _, _, quantity, _ in lines), "subtotal_kobo": naira_to_kobo(subtotal),
                        "subtotal_naira": str(kobo_to_naira(naira_to_kobo(subtotal)))})
    return {"amount_kobo": total_kobo, "amount_naira": str(kobo_to_naira(total_kobo)), "currency": "NGN", "delivery_fee_kobo": 0, "sellers": sellers, "active_checkout": None}


def _create_checkout(db: Session, customer: User, *, delivery_address: str, payment_method: str, idempotency_key: str) -> MarketplaceCheckout:
    address = delivery_address.strip()
    address_hash = hashlib.sha256(address.encode()).hexdigest()

    def replay_existing() -> MarketplaceCheckout | None:
        existing = db.query(MarketplaceCheckout).filter(
            MarketplaceCheckout.customer_id == customer.id,
            MarketplaceCheckout.idempotency_key == idempotency_key,
        ).with_for_update().first()
        if not existing:
            return None
        if existing.payment_method != payment_method or (existing.payment_metadata or {}).get("delivery_address_hash") != address_hash:
            raise HTTPException(status_code=409, detail="This checkout key was already used for different cart or payment details.")
        if existing.status in {"pending", "initializing"} and _as_utc(existing.expires_at) <= _utc_now():
            existing = _verify_expired(db, existing)
            db.commit()
        return existing

    # Fast replay handles normal retries after a successful checkout cleared the cart.
    existing = replay_existing()
    if existing:
        return existing

    # Serialize checkout attempts for this customer, including retries racing each
    # other. Cart rows are created when the cart is first used; lock the customer
    # row as a fallback if no cart row exists yet.
    cart = db.query(Cart).filter(Cart.user_id == customer.id).with_for_update().first()
    if cart is None:
        db.query(User).filter(User.id == customer.id).with_for_update().first()

    # A concurrent request may have committed while this transaction waited for
    # the cart lock. Re-read the idempotency record before inspecting now-reserved
    # inventory or a cart that may already have been cleared.
    existing = replay_existing()
    if existing:
        return existing

    pending = db.query(MarketplaceCheckout).filter(
        MarketplaceCheckout.customer_id == customer.id,
        MarketplaceCheckout.status.in_(["pending", "initializing"]),
    ).with_for_update().first()
    if pending and _as_utc(pending.expires_at) > _utc_now():
        raise HTTPException(status_code=409, detail="You already have a pending checkout. Verify it or wait for it to expire before starting another.")
    if pending:
        pending = _verify_expired(db, pending)
        db.commit()
        if pending.status in {"pending", "initializing"}:
            raise HTTPException(status_code=409, detail="The prior payment is still being confirmed. Please retry shortly.")
        if pending.status == "success":
            raise HTTPException(status_code=409, detail="The previous checkout was paid and your cart has been cleared.")

    # The snapshot locks product/variant rows and computes the authoritative total.
    grouped, _, amount_kobo, request_hash = _cart_snapshot(db, customer, address)

    reference = "NATMARKET_" + secrets.token_hex(16)
    checkout = MarketplaceCheckout(
        customer_id=customer.id, reference=reference, idempotency_key=idempotency_key,
        request_hash=request_hash, amount_kobo=amount_kobo, currency="NGN",
        payment_method=payment_method, status="pending",
        expires_at=_utc_now() + timedelta(minutes=settings.MARKETPLACE_CHECKOUT_RESERVATION_MINUTES),
        payment_metadata={"delivery_address_hash": address_hash},
    )
    db.add(checkout)
    db.flush()
    for seller_id in sorted(grouped):
        items = grouped[seller_id]
        subtotal = sum((price * quantity for _, _, quantity, price in items), Decimal("0.00"))
        seller_key = "MC-" + hashlib.sha256(f"{idempotency_key}:{seller_id}".encode()).hexdigest()[:64]
        order = Order(
            order_number="NAT-" + secrets.token_hex(6).upper(), customer_id=customer.id,
            seller_id=seller_id, status="pending", subtotal=subtotal, delivery_fee=Decimal("0.00"),
            total=subtotal, currency="NGN", delivery_address=address, payment_method=f"{payment_method}_checkout",
            payment_status="pending", idempotency_key=seller_key, request_hash=request_hash,
        )
        db.add(order)
        db.flush()
        # Freeze the provider's commission rate before wallet or Paystack payment.
        from app.services.commission_service import snapshot_order_commission
        snapshot_order_commission(db, order)
        db.add(MarketplaceCheckoutOrder(checkout_id=checkout.id, order_id=order.id))
        for product, variant, quantity, unit_price in items:
            if variant:
                variant.stock_quantity -= quantity
            else:
                product.stock_quantity -= quantity
            db.add(OrderItem(order_id=order.id, product_id=product.id, variant_id=variant.id if variant else None,
                             product_name=product.name + (f" · {variant.name}" if variant else ""), unit_price=unit_price, quantity=quantity))
        db.add(OrderStatusEvent(order_id=order.id, actor_id=customer.id, status="pending", note="Marketplace checkout started; inventory reserved."))
        db.add(Notification(user_id=seller_id, event_type="order_update", title="Checkout pending", body=f"A customer has started checkout for order {order.order_number}.", order_id=order.id))
    return checkout


def initialize_paystack_checkout(db: Session, customer: User, *, delivery_address: str, email: str | None, idempotency_key: str) -> dict:
    require_paystack_key()
    payer_email = email or customer.email
    if not payer_email:
        raise HTTPException(status_code=422, detail="An email address is required for Paystack checkout.")
    db.begin_nested()
    try:
        checkout = _create_checkout(db, customer, delivery_address=delivery_address, payment_method="paystack", idempotency_key=idempotency_key)
        already_initialized = bool(checkout.authorization_url)
        db.commit()
    except Exception:
        db.rollback()
        raise
    if checkout.status in {"success", "failed", "expired", "cancelled", "refund_pending"} or already_initialized:
        return checkout_payload(db, checkout)
    payload = {"email": payer_email, "amount": checkout.amount_kobo, "currency": "NGN", "reference": checkout.reference,
               "metadata": {"purpose": "naija_ai_tailor_marketplace_checkout", "checkout_id": checkout.id, "customer_id": customer.id}}
    if settings.MARKETPLACE_CHECKOUT_CALLBACK_URL:
        payload["callback_url"] = settings.MARKETPLACE_CHECKOUT_CALLBACK_URL
    provider = paystack_request("POST", "/transaction/initialize", payload=payload)
    auth_url = provider.get("authorization_url")
    parsed = urlparse(auth_url or "")
    if not auth_url or parsed.scheme != "https" or not parsed.hostname or not (parsed.hostname == "paystack.com" or parsed.hostname.endswith(".paystack.com")):
        raise HTTPException(status_code=502, detail="Paystack did not return a valid checkout URL.")
    if provider.get("reference") and provider["reference"] != checkout.reference:
        raise HTTPException(status_code=502, detail="Paystack returned a different payment reference.")
    checkout.authorization_url = auth_url
    checkout.access_code = provider.get("access_code")
    checkout.payment_metadata = {**(checkout.payment_metadata or {}), "provider": "paystack"}
    db.commit()
    return checkout_payload(db, checkout)


def pay_with_wallet(db: Session, customer: User, *, delivery_address: str, idempotency_key: str) -> dict:
    try:
        checkout = _create_checkout(db, customer, delivery_address=delivery_address, payment_method="wallet", idempotency_key=idempotency_key)
        if checkout.status == "success":
            db.rollback()
            existing = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.customer_id == customer.id, MarketplaceCheckout.idempotency_key == idempotency_key).first()
            return checkout_payload(db, existing)
        if checkout.status in {"failed", "expired", "cancelled", "refund_pending"}:
            raise HTTPException(status_code=409, detail="This wallet checkout is no longer payable. Start a new checkout with a new idempotency key.")
        wallet = db.query(Wallet).filter(Wallet.user_id == customer.id).with_for_update().first()
        if wallet is None:
            raise HTTPException(status_code=404, detail="Wallet not found for this account.")
        if wallet.balance_kobo < checkout.amount_kobo:
            raise HTTPException(status_code=402, detail="Insufficient wallet balance for this checkout.")
        transaction = debit_wallet(db, user_id=customer.id, amount_kobo=checkout.amount_kobo,
                                   description=f"Marketplace checkout {checkout.reference}", reference=checkout.reference)
        transaction.extra_data = {"purpose": "marketplace_checkout", "checkout_reference": checkout.reference, "checkout_id": checkout.id}
        checkout.status = "success"
        checkout.paid_at = _utc_now()
        checkout.payment_metadata = {**(checkout.payment_metadata or {}), "provider": "wallet", "wallet_transaction_id": transaction.id}
        allocations = []
        from app.models.commission import CommissionRecord
        from app.services.commission_service import snapshot_order_commission
        for order in _linked_orders(db, checkout):
            order.payment_status = "success"
            commission = db.query(CommissionRecord).filter_by(source_type="marketplace_order", source_id=order.id).with_for_update().first()
            if commission is None:
                commission = snapshot_order_commission(db, order)
            order_gross_kobo = naira_to_kobo(Decimal(str(order.total)))
            if order_gross_kobo != commission.gross_kobo:
                raise HTTPException(status_code=409, detail="Order payment and frozen commission bases do not reconcile.")
            allocations.append({"provider_user_id": order.seller_id, "gross_kobo": order_gross_kobo,
                                "commission_kobo": commission.commission_kobo})
            from app.services.commission_service import mark_commission_paid
            mark_commission_paid(db, source_type="marketplace_order", source_id=order.id)
        from app.services.financial_ledger_service import record_order_payment_allocation
        record_order_payment_allocation(db, payment_reference=checkout.reference, customer_id=customer.id,
            allocations=allocations, payment_method="wallet", source_type="marketplace_checkout",
            source_id=checkout.id, total_kobo=checkout.amount_kobo)
        _clear_customer_cart(db, customer.id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return checkout_payload(db, checkout)


def verify_paystack_checkout(db: Session, *, reference: str, customer_id: int | None = None) -> dict:
    query = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.reference == reference)
    if customer_id is not None:
        query = query.filter(MarketplaceCheckout.customer_id == customer_id)
    checkout = query.first()
    if checkout is None:
        raise HTTPException(status_code=404, detail="Marketplace checkout not found.")
    if checkout.payment_method != "paystack":
        raise HTTPException(status_code=409, detail="This checkout was not paid through Paystack.")
    if checkout.status in {"success", "refund_pending"}:
        return checkout_payload(db, checkout)
    data = paystack_request("GET", f"/transaction/verify/{reference}")
    checkout = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.id == checkout.id).with_for_update().first()
    if data.get("reference") != checkout.reference:
        raise HTTPException(status_code=400, detail="Paystack payment reference does not match this checkout.")
    try:
        provider_amount = int(data.get("amount", -1))
    except (TypeError, ValueError):
        provider_amount = -1
    if provider_amount != checkout.amount_kobo:
        raise HTTPException(status_code=400, detail="Paystack payment amount does not match this checkout.")
    if str(data.get("currency", "")).upper() != checkout.currency:
        raise HTTPException(status_code=400, detail="Paystack payment currency does not match this checkout.")
    _confirm_paystack_success(db, checkout, data)
    db.commit()
    return checkout_payload(db, checkout)


def apply_verified_marketplace_payment(db: Session, *, reference: str, data: dict) -> dict:
    checkout = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.reference == reference).with_for_update().first()
    if checkout is None:
        raise HTTPException(status_code=404, detail="Marketplace checkout not found.")
    if checkout.payment_method != "paystack":
        raise HTTPException(status_code=409, detail="This checkout was not paid through Paystack.")
    _confirm_paystack_success(db, checkout, data)
    db.commit()
    return checkout_payload(db, checkout)


def get_checkout(db: Session, reference: str, *, customer_id: int | None = None) -> dict:
    query = db.query(MarketplaceCheckout).filter(MarketplaceCheckout.reference == reference)
    if customer_id is not None:
        query = query.filter(MarketplaceCheckout.customer_id == customer_id)
    checkout = query.first()
    if checkout is None:
        raise HTTPException(status_code=404, detail="Marketplace checkout not found.")
    try:
        checkout = _verify_expired(db, checkout)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return checkout_payload(db, checkout)

import hashlib
import hmac
import pytest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.cart import Cart, CartItem
from app.models.marketplace import Category, Order, Product
from app.models.marketplace_checkout import MarketplaceCheckout, MarketplaceCheckoutOrder
from app.models.seller_marketplace import ProductVariant, SellerApplication
from app.models.user import User
from app.models.wallet import Wallet
from app.models.wallet_transaction import WalletTransaction
from app.models.commission import CommissionRecord, CommissionLedgerEntry
from app.services import marketplace_checkout_service, paystack_service


def _client_setup(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    db = factory()
    customer = User(phone_number="+2348000000001", email="checkout-customer@example.com", is_phone_verified=True)
    sellers = [User(phone_number=f"+234800000000{i}", is_phone_verified=True) for i in range(2, 5)]
    db.add_all([customer, *sellers])
    db.flush()
    db.add(Wallet(user_id=customer.id, wallet_number="8200000000001", currency="NGN", balance_kobo=20_000_000))
    for seller in sellers:
        db.add(SellerApplication(user_id=seller.id, business_name=f"Seller {seller.id}", full_name="Seller",
                                 phone_number=seller.phone_number, business_address="1 Test Street", state="Lagos",
                                 lga="Ikeja", category="Fabric", documents=[], status="approved"))
    category = Category(name="Checkout Fabrics", slug="checkout-fabrics")
    db.add(category)
    db.flush()
    products = [
        Product(seller_id=sellers[0].id, category_id=category.id, name="Fabric A", slug="checkout-fabric-a", price=11_000, stock_quantity=8, condition="new", is_active=True),
        Product(seller_id=sellers[0].id, category_id=category.id, name="Fabric B", slug="checkout-fabric-b", price=5_000, stock_quantity=8, condition="new", is_active=True),
        Product(seller_id=sellers[1].id, category_id=category.id, name="Fabric C", slug="checkout-fabric-c", price=20_000, stock_quantity=8, condition="new", is_active=True),
        Product(seller_id=sellers[2].id, category_id=category.id, name="Fabric D", slug="checkout-fabric-d", price=15_000, stock_quantity=8, condition="new", is_active=True),
    ]
    db.add_all(products)
    db.flush()
    variant = ProductVariant(product_id=products[0].id, name="Cut price", attributes={"length": "2 yards"}, price=10_000, stock_quantity=4)
    db.add(variant)
    cart = Cart(user_id=customer.id)
    db.add(cart)
    db.flush()
    db.add_all([
        CartItem(cart_id=cart.id, product_id=products[0].id, variant_id=variant.id, quantity=1),
        CartItem(cart_id=cart.id, product_id=products[1].id, quantity=1),
        CartItem(cart_id=cart.id, product_id=products[2].id, quantity=1),
        CartItem(cart_id=cart.id, product_id=products[3].id, quantity=1),
    ])
    db.commit()
    customer_id = customer.id
    seller_ids = [seller.id for seller in sellers]
    product_ids = [product.id for product in products]
    variant_id = variant.id
    db.close()
    headers = {"Authorization": f"Bearer {create_access_token(customer_id)}"}
    return engine, factory, customer_id, seller_ids, product_ids, variant_id, headers


def test_multi_seller_paystack_checkout_is_one_payment_and_idempotent(monkeypatch):
    engine, factory, customer_id, seller_ids, product_ids, variant_id, headers = _client_setup(monkeypatch)
    calls = []
    provider_status = "success"

    def fake_paystack(method, path, *, payload=None):
        calls.append((method, path, payload))
        if method == "POST":
            return {"authorization_url": "https://checkout.paystack.com/example", "access_code": "access-1", "reference": payload["reference"]}
        return {"reference": path.rsplit("/", 1)[-1], "amount": 5_000_000, "currency": "NGN", "status": provider_status, "channel": "card", "paid_at": "2026-11-27T10:00:00Z", "id": 991}

    monkeypatch.setattr(marketplace_checkout_service, "paystack_request", fake_paystack)
    monkeypatch.setattr(paystack_service.settings, "PAYSTACK_SECRET_KEY", "unit-test-secret")
    try:
        with TestClient(app) as client:
            quote = client.get("/api/v1/marketplace/checkout/quote", headers=headers)
            assert quote.status_code == 200, quote.text
            assert quote.json()["amount_kobo"] == 5_000_000
            assert [row["subtotal_kobo"] for row in quote.json()["sellers"]] == [1_500_000, 2_000_000, 1_500_000]
            initialized = client.post("/api/v1/marketplace/checkout/initialize", headers={**headers, "Idempotency-Key": "multi-seller-checkout-001"}, json={"delivery_address": "1 Test Road, Lagos", "email": "checkout-customer@example.com"})
            assert initialized.status_code == 201, initialized.text
            body = initialized.json()
            assert body["amount_kobo"] == 5_000_000 and body["status"] == "pending"
            assert body["authorization_url"] == "https://checkout.paystack.com/example"
            assert len(body["orders"]) == 3
            assert sorted(order["seller_id"] for order in body["orders"]) == sorted(seller_ids)
            assert sum(order["total"] for order in body["orders"]) == 50_000
            assert len([c for c in calls if c[0] == "POST"]) == 1
            unauthorized = client.get(
                f"/api/v1/marketplace/checkout/{body['reference']}",
                headers={"Authorization": f"Bearer {create_access_token(seller_ids[0])}"},
            )
            assert unauthorized.status_code == 404

            before_verify = client.get("/api/v1/cart", headers=headers)
            assert len(before_verify.json()["items"]) == 4
            verified = client.post("/api/v1/marketplace/checkout/verify", headers=headers, json={"reference": body["reference"]})
            assert verified.status_code == 200, verified.text
            assert verified.json()["status"] == "success"
            assert all(order["payment_status"] == "success" for order in verified.json()["orders"])
            assert client.get("/api/v1/cart", headers=headers).json()["items"] == []
            duplicate_payment_event = client.post("/api/v1/marketplace/checkout/verify", headers=headers, json={"reference": body["reference"]})
            assert duplicate_payment_event.status_code == 200

            replay = client.post("/api/v1/marketplace/checkout/initialize", headers={**headers, "Idempotency-Key": "multi-seller-checkout-001"}, json={"delivery_address": "1 Test Road, Lagos", "email": "checkout-customer@example.com"})
            assert replay.status_code == 201 and replay.json()["reference"] == body["reference"]
            assert len([c for c in calls if c[0] == "POST"]) == 1
            db = factory()
            try:
                assert db.query(MarketplaceCheckout).count() == 1
                assert db.query(MarketplaceCheckoutOrder).count() == 3
                assert db.query(WalletTransaction).count() == 0
                assert db.query(CommissionRecord).count() == 3
                assert db.query(CommissionLedgerEntry).filter(CommissionLedgerEntry.entry_type == "expected").count() == 3
                assert db.query(CommissionLedgerEntry).filter(CommissionLedgerEntry.entry_type == "collection").count() == 0
                assert db.query(Product).filter(Product.id == product_ids[0]).one().stock_quantity == 8
                assert db.query(ProductVariant).filter(ProductVariant.id == variant_id).one().stock_quantity == 3
            finally:
                db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_wallet_checkout_debits_once_and_clears_cart_only_on_success(monkeypatch):
    engine, factory, customer_id, _, _, _, headers = _client_setup(monkeypatch)
    monkeypatch.setattr(marketplace_checkout_service, "paystack_request", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("wallet checkout must not call Paystack")))
    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/marketplace/checkout/wallet", headers={**headers, "Idempotency-Key": "wallet-checkout-key-001"}, json={"delivery_address": "1 Test Road, Lagos"})
            assert response.status_code == 201, response.text
            checkout = response.json()
            assert checkout["status"] == "success" and checkout["payment_method"] == "wallet"
            assert checkout["amount_kobo"] == 5_000_000
            assert len(checkout["orders"]) == 3
            assert client.get("/api/v1/cart", headers=headers).json()["items"] == []
            replay = client.post("/api/v1/marketplace/checkout/wallet", headers={**headers, "Idempotency-Key": "wallet-checkout-key-001"}, json={"delivery_address": "1 Test Road, Lagos"})
            assert replay.status_code == 201 and replay.json()["reference"] == checkout["reference"]
            db = factory()
            try:
                wallet = db.query(Wallet).filter(Wallet.user_id == customer_id).one()
                assert wallet.balance_kobo == 15_000_000
                txs = db.query(WalletTransaction).filter(WalletTransaction.reference == checkout["reference"]).all()
                assert len(txs) == 1 and txs[0].transaction_type == "payment" and txs[0].amount_kobo == 5_000_000
                assert txs[0].extra_data["purpose"] == "marketplace_checkout"
            finally:
                db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_failed_paystack_verification_releases_stock_once_and_keeps_cart(monkeypatch):
    engine, factory, customer_id, _, product_ids, variant_id, headers = _client_setup(monkeypatch)
    monkeypatch.setattr(paystack_service.settings, "PAYSTACK_SECRET_KEY", "unit-test-secret")
    calls = []

    def fake_paystack(method, path, *, payload=None):
        calls.append((method, path))
        if method == "POST":
            return {"authorization_url": "https://checkout.paystack.com/example", "reference": payload["reference"]}
        return {"reference": path.rsplit("/", 1)[-1], "amount": 5_000_000, "currency": "NGN", "status": "failed"}

    monkeypatch.setattr(marketplace_checkout_service, "paystack_request", fake_paystack)
    try:
        with TestClient(app) as client:
            initialized = client.post("/api/v1/marketplace/checkout/initialize", headers={**headers, "Idempotency-Key": "failed-paystack-checkout-001"}, json={"delivery_address": "1 Test Road, Lagos", "email": "checkout-customer@example.com"})
            assert initialized.status_code == 201, initialized.text
            reference = initialized.json()["reference"]
            db = factory()
            try:
                assert db.query(ProductVariant).filter(ProductVariant.id == variant_id).one().stock_quantity == 3
                assert db.query(Product).filter(Product.id == product_ids[1]).one().stock_quantity == 7
            finally:
                db.close()
            failed = client.post("/api/v1/marketplace/checkout/verify", headers=headers, json={"reference": reference})
            assert failed.status_code == 200 and failed.json()["status"] == "failed"
            assert all(order["status"] == "cancelled" and order["payment_status"] == "failed" for order in failed.json()["orders"])
            replay = client.post("/api/v1/marketplace/checkout/verify", headers=headers, json={"reference": reference})
            assert replay.status_code == 200 and replay.json()["status"] == "failed"
            assert client.get("/api/v1/cart", headers=headers).json()["items"]
            db = factory()
            try:
                assert db.query(ProductVariant).filter(ProductVariant.id == variant_id).one().stock_quantity == 4
                assert db.query(Product).filter(Product.id == product_ids[1]).one().stock_quantity == 8
            finally:
                db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_insufficient_wallet_rolls_back_orders_and_reservations(monkeypatch):
    engine, factory, customer_id, _, product_ids, variant_id, headers = _client_setup(monkeypatch)
    db = factory()
    db.query(Wallet).filter(Wallet.user_id == customer_id).one().balance_kobo = 100
    db.commit()
    db.close()
    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/marketplace/checkout/wallet", headers={**headers, "Idempotency-Key": "wallet-insufficient-checkout-001"}, json={"delivery_address": "1 Test Road, Lagos"})
            assert response.status_code == 402, response.text
            assert client.get("/api/v1/cart", headers=headers).json()["items"]
            db = factory()
            try:
                assert db.query(MarketplaceCheckout).count() == 0
                assert db.query(Order).count() == 0
                assert db.query(ProductVariant).filter(ProductVariant.id == variant_id).one().stock_quantity == 4
                assert db.query(Product).filter(Product.id == product_ids[1]).one().stock_quantity == 8
                assert db.query(WalletTransaction).count() == 0
            finally:
                db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_webhook_signature_helper_uses_sha512_hmac(monkeypatch):
    secret = "unit-test-secret"
    body = b'{"event":"charge.success"}'
    monkeypatch.setattr(paystack_service.settings, "PAYSTACK_SECRET_KEY", secret)
    signature = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
    assert paystack_service.verify_paystack_signature(body, signature)
    assert not paystack_service.verify_paystack_signature(body, "wrong")


def test_timestamped_paystack_webhook_signature_checks_key_id_and_replay_window(monkeypatch):
    secret = "whsec_test-signing-secret"
    key_id = "whk_test1234"
    body = b'{"event":"transfer.success"}'
    timestamp = 1_800_000_000
    monkeypatch.setattr(paystack_service.settings, "PAYSTACK_WEBHOOK_SECRETS", f"{key_id}={secret}")
    digest = hmac.new(secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha512).hexdigest()
    header = f"t={timestamp},v1={key_id}:{digest}"
    assert paystack_service.verify_paystack_signature(body, header, now=timestamp)
    assert not paystack_service.verify_paystack_signature(body, header, now=timestamp + 301)
    assert not paystack_service.verify_paystack_signature(body, f"t={timestamp},v1=whk_other:{digest}", now=timestamp)


@pytest.mark.parametrize("altered", ["reference", "amount", "currency"])
def test_paystack_verification_rejects_mismatched_payment_details(monkeypatch, altered):
    engine, _, _, _, _, _, headers = _client_setup(monkeypatch)
    monkeypatch.setattr(paystack_service.settings, "PAYSTACK_SECRET_KEY", "unit-test-secret")
    provider_state = {"reference": None, "amount": 5_000_000, "currency": "NGN", "status": "success"}

    def fake_paystack(method, path, *, payload=None):
        if method == "POST":
            provider_state["reference"] = payload["reference"]
            return {"authorization_url": "https://checkout.paystack.com/example", "reference": payload["reference"]}
        result = dict(provider_state)
        if altered == "reference":
            result["reference"] = "NATMARKET_wrongreference"
        elif altered == "amount":
            result["amount"] -= 100
        else:
            result["currency"] = "USD"
        return result

    monkeypatch.setattr(marketplace_checkout_service, "paystack_request", fake_paystack)
    try:
        with TestClient(app) as client:
            started = client.post("/api/v1/marketplace/checkout/initialize", headers={**headers, "Idempotency-Key": f"mismatch-checkout-{altered}-001"}, json={"delivery_address": "1 Test Road, Lagos", "email": "checkout-customer@example.com"})
            assert started.status_code == 201, started.text
            result = client.post("/api/v1/marketplace/checkout/verify", headers=headers, json={"reference": started.json()["reference"]})
            assert result.status_code == 400
            assert "payment" in result.json()["detail"].lower()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()

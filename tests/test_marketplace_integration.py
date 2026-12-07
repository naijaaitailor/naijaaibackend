import io

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.models.user import User
from app.models.wallet import Wallet


def test_login_seller_approval_product_images_variants_and_orders(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    monkeypatch.chdir(tmp_path)
    db = session_factory()
    users = {}
    for role, phone, admin in (
        ("admin", "+2348000000001", True),
        ("seller", "+2348000000002", False),
        ("customer", "+2348000000003", False),
        ("outsider", "+2348000000004", False),
    ):
        user = User(phone_number=phone, password_hash=hash_password("fixture-password"), is_phone_verified=True, is_admin=admin)
        db.add(user)
        db.flush()
        db.add(Wallet(user_id=user.id, wallet_number=f"82{user.id:011d}", currency="NGN", balance_kobo=0))
        users[role] = user.id
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            tokens = {}
            for role, phone, _ in (
                ("admin", "+2348000000001", True),
                ("seller", "+2348000000002", False),
                ("customer", "+2348000000003", False),
                ("outsider", "+2348000000004", False),
            ):
                login = client.post("/api/v1/auth/login", json={"phone_number": phone, "password": "fixture-password"})
                assert login.status_code == 200, login.text
                tokens[role] = login.json()["access_token"]
            customer_auth = {"Authorization": f"Bearer {tokens['customer']}"}
            seller_auth = {"Authorization": f"Bearer {tokens['seller']}"}
            admin_auth = {"Authorization": f"Bearer {tokens['admin']}"}
            outsider_auth = {"Authorization": f"Bearer {tokens['outsider']}"}

            me = client.get("/api/v1/auth/me", headers=customer_auth)
            assert me.status_code == 200 and me.json()["id"] == users["customer"]

            application = client.post("/api/v1/seller-applications", headers=seller_auth, json={
                "business_name": "Test Ankara Shop", "full_name": "Test Seller", "email": "seller@example.test",
                "phone_number": "+2348000000002", "description": "Integration fixture", "business_address": "1 Test Road",
                "state": "Lagos", "lga": "Ikeja", "category": "Fabric", "documents": [],
            })
            assert application.status_code == 201, application.text
            application_id = application.json()["id"]
            approved = client.patch(f"/api/v1/admin/seller-applications/{application_id}", headers=admin_auth, json={"status": "approved", "reason": "Test fixture approval"})
            assert approved.status_code == 200 and approved.json()["status"] == "approved"

            category = client.post("/api/v1/categories", headers=admin_auth, json={"name": "Test Fabrics", "slug": "test-fabrics", "description": "Integration fixture category"})
            assert category.status_code == 201, category.text
            invalid_listing = client.post("/api/v1/products", headers=seller_auth, json={
                "category_id": category.json()["id"], "name": "Weak listing", "description": " ",
                "price": 12500, "stock_quantity": 1,
            })
            assert invalid_listing.status_code == 422
            product = client.post("/api/v1/products", headers=seller_auth, json={
                "category_id": category.json()["id"], "name": "Test Ankara Fabric", "description": "Fixture listing",
                "price": 12500, "stock_quantity": 10, "condition": "new", "currency": "NGN",
            })
            assert product.status_code == 201, product.text
            assert product.json()["is_active"] is False
            product_id = product.json()["id"]
            assert client.get(f"/api/v1/products/{product_id}").status_code == 404

            image = io.BytesIO()
            Image.new("RGB", (8, 8), color="navy").save(image, format="PNG")
            for position in range(2):
                uploaded = client.post(
                    f"/api/v1/products/{product_id}/images/upload",
                    headers=seller_auth,
                    data={"position": str(position), "is_primary": "true" if position == 0 else "false", "alt_text": f"Fixture view {position + 1}"},
                    files={"file": (f"fixture-{position}.png", image.getvalue(), "image/png")},
                )
                assert uploaded.status_code == 201, uploaded.text

            variant = client.post(f"/api/v1/products/{product_id}/variants", headers=seller_auth, json={
                "name": "Two yards", "sku": "fixture-two-yards", "attributes": {"length": "2 yards"}, "price": 13000, "stock_quantity": 4,
            })
            assert variant.status_code == 201, variant.text
            listed = client.get(f"/api/v1/products/{product_id}")
            assert listed.status_code == 200 and len(listed.json()["images"]) == 2

            added = client.post("/api/v1/cart/items", headers=customer_auth, json={
                "product_id": product_id, "variant_id": variant.json()["id"], "quantity": 2,
            })
            assert added.status_code == 200, added.text
            cart = client.get("/api/v1/cart", headers=customer_auth)
            assert cart.status_code == 200 and cart.json()["items"][0]["quantity"] == 2
            assert cart.json()["items"][0]["unit_price"] == 13000
            item_id = cart.json()["items"][0]["id"]
            changed = client.patch(f"/api/v1/cart/items/{item_id}", headers=customer_auth, json={"quantity": 3})
            assert changed.status_code == 200 and changed.json()["quantity"] == 3
            forbidden = client.delete(f"/api/v1/cart/items/{item_id}", headers=seller_auth)
            assert forbidden.status_code == 404
            overflow = client.patch(f"/api/v1/cart/items/{item_id}", headers=customer_auth, json={"quantity": 5})
            assert overflow.status_code == 409

            order_headers = {**customer_auth, "Idempotency-Key": "checkout-integration-001"}
            missing_key = client.post("/api/v1/orders", headers=customer_auth, json={
                "seller_id": users["seller"], "items": [{"product_id": product_id, "variant_id": variant.json()["id"], "quantity": 1}],
                "delivery_address": "1 Customer Test Road, Lagos",
            })
            assert missing_key.status_code == 422
            order = client.post("/api/v1/orders", headers=order_headers, json={
                "seller_id": users["seller"], "items": [{"product_id": product_id, "variant_id": variant.json()["id"], "quantity": 2}],
                "delivery_address": "1 Customer Test Road, Lagos", "delivery_fee": 1000, "customer_note": "Fixture order", "customer_id": 99999,
            })
            assert order.status_code == 201, order.text
            assert order.json()["items"][0]["variant_id"] == variant.json()["id"]
            assert order.json()["customer_id"] == users["customer"]
            assert order.json()["subtotal"] == 26000 and order.json()["delivery_fee"] == 0
            assert order.json()["payment_method"] == "manual" and order.json()["payment_status"] == "pending"
            assert len(order.json()["events"]) == 1
            assert client.get(f"/api/v1/orders/{order.json()['id']}", headers=outsider_auth).status_code == 403
            repeated = client.post("/api/v1/orders", headers=order_headers, json={
                "seller_id": users["seller"], "items": [{"product_id": product_id, "variant_id": variant.json()["id"], "quantity": 2}],
                "delivery_address": "1 Customer Test Road, Lagos", "delivery_fee": 1000, "customer_note": "Fixture order",
            })
            assert repeated.status_code == 201 and repeated.json()["id"] == order.json()["id"]
            changed_reuse = client.post("/api/v1/orders", headers=order_headers, json={
                "seller_id": users["seller"], "items": [{"product_id": product_id, "variant_id": variant.json()["id"], "quantity": 1}],
                "delivery_address": "1 Customer Test Road, Lagos",
            })
            assert changed_reuse.status_code == 409
            accepted = client.patch(f"/api/v1/orders/{order.json()['id']}/status", headers=seller_auth, json={"status": "accepted"})
            assert accepted.status_code == 200 and accepted.json()["status"] == "accepted"
            assert client.delete(f"/api/v1/cart/items/{item_id}", headers=customer_auth).status_code == 204
            db = session_factory()
            from app.models.seller_marketplace import ProductVariant
            assert db.query(ProductVariant).filter_by(id=variant.json()["id"]).one().stock_quantity == 2
            db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token, hash_password
from app.core import rate_limit
from app.core.admin_permissions import has_admin_permission
from app.admin_portal import _secure_cookie
from app.main import app
from app.models.user import User
from app.models.tailor import Tailor, TailorReview
from app.models.engagement import Subscription, SubscriptionPlan


def test_complete_admin_permission_matrix_and_production_cookie_security(monkeypatch):
    matrix = {
        "super_admin": {"dashboard:read", "analytics:read", "users:manage", "finance:manage", "settings:manage", "admins:manage"},
        "operations_admin": {"dashboard:read", "analytics:read", "users:manage", "finance:manage", "settings:manage", "orders:manage"},
        "finance_admin": {"dashboard:read", "analytics:read", "finance:manage"},
        "marketplace_admin": {"dashboard:read", "marketplace:manage", "orders:manage", "tailors:manage"},
        "customer_support_admin": {"dashboard:read", "users:read", "support:manage", "orders:read"},
        "read_only_auditor": {"dashboard:read", "analytics:read", "finance:read", "settings:read"},
    }
    forbidden = {
        "operations_admin": {"admins:manage"},
        "finance_admin": {"users:read", "orders:manage", "settings:manage", "admins:manage"},
        "marketplace_admin": {"finance:read", "settings:manage", "admins:manage"},
        "customer_support_admin": {"finance:read", "tailors:manage", "admins:manage"},
        "read_only_auditor": {"finance:manage", "users:manage", "tailors:manage", "settings:manage", "admins:manage"},
    }
    for role, allowed in matrix.items():
        user = User(is_admin=True, admin_role=role)
        for permission in allowed:
            assert has_admin_permission(user, permission), (role, permission)
        for permission in forbidden.get(role, set()):
            assert not has_admin_permission(user, permission), (role, permission)
    assert not has_admin_permission(User(is_admin=False, admin_role="super_admin"), "dashboard:read")

    monkeypatch.setattr("app.admin_portal.settings.ENVIRONMENT", "production")
    monkeypatch.setattr("app.admin_portal.settings.RAILWAY_ENVIRONMENT", None)
    monkeypatch.setattr("app.admin_portal.settings.DEBUG", False)
    assert _secure_cookie() is True


def test_admin_portal_pages_and_role_permissions_are_protected():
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
    super_admin = User(phone_number="+2348000099001", password_hash="unused", is_admin=True, admin_role="super_admin")
    auditor = User(phone_number="+2348000099002", password_hash="unused", is_admin=True, admin_role="read_only_auditor", email="auditor@example.test")
    operations = User(phone_number="+2348000099004", password_hash="unused", is_admin=True, admin_role="operations_admin")
    marketplace_admin = User(phone_number="+2348000099005", password_hash="unused", is_admin=True, admin_role="marketplace_admin")
    customer = User(phone_number="+2348000099003", password_hash="unused", email="private@example.test")
    db.add_all([super_admin, auditor, operations, marketplace_admin, customer])
    db.commit()
    ids = super_admin.id, auditor.id, customer.id, operations.id, marketplace_admin.id
    db.close()
    super_headers = {"Authorization": f"Bearer {create_access_token(ids[0])}"}
    auditor_headers = {"Authorization": f"Bearer {create_access_token(ids[1])}"}
    operations_headers = {"Authorization": f"Bearer {create_access_token(ids[3])}"}
    marketplace_headers = {"Authorization": f"Bearer {create_access_token(ids[4])}"}
    try:
        with TestClient(app) as client:
            login_page = client.get("/admin/login")
            assert login_page.status_code == 200
            assert "Content-Security-Policy" in login_page.headers
            assert client.get("/admin/dashboard", follow_redirects=False).headers["location"].startswith("/admin/login")

            assert client.get("/api/v1/admin/admins", headers=super_headers).status_code == 200
            assert client.get("/api/v1/admin/admins", headers=auditor_headers).status_code == 403
            assert client.patch("/api/v1/admin/catalog/products/1", headers=auditor_headers,
                                json={"is_active": False, "reason": "review"}).status_code == 403
            customer_rows = client.get("/api/v1/admin/users", headers=operations_headers)
            assert customer_rows.status_code == 200
            assert all(not row["is_admin"] for row in customer_rows.json())
            assert client.get("/api/v1/admin/subscriptions", headers=operations_headers).status_code == 200
            assert client.patch(f"/api/v1/admin/users/{ids[0]}", headers=operations_headers,
                                json={"is_active": False}).status_code == 403

            profile = client.get(f"/api/v1/admin/users/{ids[2]}/profile", headers=auditor_headers)
            assert profile.status_code == 200
            assert profile.json()["phone_number"] == "[REDACTED]"
            assert profile.json()["email"] == "[REDACTED]"

            dashboard = client.get("/api/v1/admin/dashboard", headers=super_headers)
            assert dashboard.status_code == 200, dashboard.text
            assert dashboard.json()["total_users"] == 5
            assert dashboard.json()["total_orders"] == 0
            analytics = client.get("/api/v1/admin/analytics?start_date=2026-12-08&end_date=2026-12-08", headers=super_headers)
            assert analytics.status_code == 200, analytics.text
            assert analytics.json()["series"]["marketplace_orders"] == [{"date": "2026-12-08", "count": 0}]
            restricted_analytics = client.get("/api/v1/admin/analytics?start_date=2026-12-08&end_date=2026-12-08", headers=marketplace_headers)
            assert restricted_analytics.status_code == 200
            assert restricted_analytics.json()["financial"] is None
            assert restricted_analytics.json()["commission_breakdown_kobo"] is None
            assert restricted_analytics.json()["series"]["commission_accrued_kobo"] is None
            assert client.get("/api/v1/admin/dashboard", headers=marketplace_headers).json()["customer_wallet_liabilities_kobo"] is None

            openapi_paths = client.get("/openapi.json").json()["paths"]
            assert "/admin/login" not in openapi_paths
            assert "/admin/session/login" not in openapi_paths
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_admin_browser_login_refresh_and_logout_use_rotating_http_only_cookie(monkeypatch):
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
    db.add(User(phone_number="+2348000099010", password_hash=hash_password("valid-test-admin-password"),
                is_admin=True, admin_role="super_admin", is_active=True))
    db.commit()
    db.close()
    monkeypatch.setattr(rate_limit.settings, "DEBUG", True)
    monkeypatch.setattr(rate_limit.settings, "RATE_LIMIT_REDIS_URL", None)
    monkeypatch.setattr(rate_limit.settings, "REDIS_URL", None)
    rate_limit._memory_counters.clear()
    try:
        with TestClient(app) as client:
            csrf_response = client.get("/admin/session/csrf")
            csrf = csrf_response.json()["csrf_token"]
            bad_login = client.post("/admin/session/login", headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
                                    json={"phone_number": "+2348000099010", "password": "incorrect-test-password"})
            assert bad_login.status_code == 401
            wrong_origin = client.post("/admin/session/login", headers={"Origin": "https://attacker.example", "X-CSRF-Token": csrf},
                                       json={"phone_number": "+2348000099010", "password": "incorrect-test-password"})
            assert wrong_origin.status_code == 403
            login = client.post("/admin/session/login", headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
                                json={"phone_number": "+2348000099010", "password": "valid-test-admin-password"})
            assert login.status_code == 200, login.text
            assert "refresh_token" not in login.json()
            assert "access_token" in login.json()
            cookie = client.cookies.get("naija_admin_session")
            assert cookie and client.cookies.get("naija_admin_csrf") == login.json()["csrf_token"]
            assert "httponly" in login.headers.get("set-cookie", "").lower()
            assert "samesite=strict" in login.headers.get("set-cookie", "").lower()
            assert client.get("/admin/dashboard").status_code == 200

            old_refresh = cookie
            new_csrf = login.json()["csrf_token"]
            refreshed = client.post("/admin/session/refresh", headers={"Origin": "http://testserver", "X-CSRF-Token": new_csrf})
            assert refreshed.status_code == 200, refreshed.text
            assert client.cookies.get("naija_admin_session") != old_refresh
            next_csrf = refreshed.json()["csrf_token"]

            logged_out = client.post("/admin/session/logout", headers={"Origin": "http://testserver", "X-CSRF-Token": next_csrf})
            assert logged_out.status_code == 200
            assert client.get("/admin/dashboard", follow_redirects=False).status_code == 303
    finally:
        rate_limit._memory_counters.clear()
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_review_moderation_and_subscription_plan_edit_preserve_history():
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
    admin = User(phone_number="+2348000099020", password_hash="unused", is_admin=True, admin_role="super_admin")
    customer = User(phone_number="+2348000099021", password_hash="unused")
    db.add_all([admin, customer]); db.flush()
    tailor = Tailor(user_id=customer.id, business_name="Test Tailor", approval_status="approved", is_active=True)
    plan = SubscriptionPlan(name="Monthly", slug="monthly", price_kobo=1000, billing_interval="monthly", duration_days=30, features=["catalog"])
    db.add_all([tailor, plan]); db.flush()
    review = TailorReview(customer_id=customer.id, tailor_id=tailor.id, rating=5, body="Excellent work", is_visible=True)
    purchase = Subscription(user_id=customer.id, plan_id=plan.id, reference="historical-plan-purchase", status="active", amount_kobo=1000)
    db.add_all([review, purchase]); db.commit()
    admin_id, customer_id, review_id, tailor_id, plan_id, purchase_id = admin.id, customer.id, review.id, tailor.id, plan.id, purchase.id
    db.close()
    admin_headers = {"Authorization": f"Bearer {create_access_token(admin_id)}"}
    customer_headers = {"Authorization": f"Bearer {create_access_token(customer_id)}"}
    try:
        with TestClient(app) as client:
            assert client.get(f"/api/v1/tailors/{tailor_id}/reviews").json()[0]["id"] == review_id
            hidden = client.patch(f"/api/v1/admin/tailor-reviews/{review_id}/visibility", headers=admin_headers,
                                  json={"is_visible": False, "reason": "Contains abusive content"})
            assert hidden.status_code == 200, hidden.text
            assert client.get(f"/api/v1/tailors/{tailor_id}/reviews").json() == []
            assert client.get("/api/v1/admin/tailor-reviews", headers=customer_headers).status_code == 403
            update = client.put(f"/api/v1/subscriptions/plans/{plan_id}", headers=admin_headers,
                                json={"name": "Monthly Plus", "slug": "monthly-plus", "description": "Updated plan", "price_kobo": 2500, "billing_interval": "monthly", "duration_days": 30, "features": ["catalog", "priority"]})
            assert update.status_code == 200, update.text
            assert update.json()["price_kobo"] == 2500
            db = factory()
            snapshot = db.query(Subscription).filter_by(id=purchase_id).one()
            assert snapshot.amount_kobo == 1000
            db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()

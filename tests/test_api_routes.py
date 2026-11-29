import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ.setdefault("JWT_SECRET_KEY", "test-only-not-a-secret")

from app.main import app


def test_openapi_registers_design_and_tailor_discovery_routes():
    paths = app.openapi()["paths"]

    assert "/api/v1/health" in paths
    assert "/api/v1/ai-designs/generate" in paths
    assert "/api/v1/tailors" in paths
    assert "post" in paths["/api/v1/ai-designs/generate"]
    assert paths["/api/v1/ai-designs/history"]["get"]
    assert paths["/api/v1/ai-designs/history/{design_id}"]["patch"]
    assert paths["/api/v1/ai-designs/history/{design_id}"]["delete"]


def test_openapi_registers_marketplace_and_order_workflows():
    paths = app.openapi()["paths"]
    expected_methods = {
        "/api/v1/categories": {"get", "post"},
        "/api/v1/categories/{category_id}": {"put", "delete"},
        "/api/v1/products": {"get", "post"},
        "/api/v1/products/{product_id}": {"get", "put", "delete"},
        "/api/v1/products/{product_id}/images": {"post"},
        "/api/v1/products/{product_id}/images/upload": {"post"},
        "/api/v1/products/{product_id}/images/{image_id}": {"delete"},
        "/api/v1/orders": {"get", "post"},
        "/api/v1/orders/customer": {"get"},
        "/api/v1/orders/tailor": {"get"},
        "/api/v1/orders/{order_id}": {"get"},
        "/api/v1/orders/{order_id}/status": {"patch"},
    }
    for path, methods in expected_methods.items():
        assert path in paths
        assert methods <= set(paths[path])

def test_openapi_registers_seller_review_variants_and_dashboard():
    paths = app.openapi()["paths"]
    expected = {
        "/api/v1/seller-applications": {"post"},
        "/api/v1/seller-applications/mine": {"get"},
        "/api/v1/admin/seller-applications": {"get"},
        "/api/v1/admin/seller-applications/{application_id}": {"patch"},
        "/api/v1/seller/products": {"get"},
        "/api/v1/seller/dashboard": {"get"},
        "/api/v1/products/{product_id}/variants": {"get", "post"},
        "/api/v1/products/{product_id}/variants/{variant_id}": {"put", "delete"},
    }
    for path, methods in expected.items():
        assert path in paths
        assert methods <= set(paths[path])

def test_openapi_registers_support_and_subscription_workflows():
    paths = app.openapi()["paths"]
    expected = {
        "/api/v1/support/messages": {"post", "get"},
        "/api/v1/support/messages/{message_id}": {"patch"},
        "/api/v1/subscriptions/plans": {"get", "post"},
        "/api/v1/subscriptions/plans/{plan_id}": {"delete"},
        "/api/v1/subscriptions/purchase": {"post"},
        "/api/v1/subscriptions/me": {"get"},
        "/api/v1/subscriptions/verify/{reference}": {"get"},
    }
    for path, methods in expected.items():
        assert path in paths
        assert methods <= set(paths[path])

def test_openapi_registers_persistent_cart_routes():
    paths = app.openapi()["paths"]
    assert paths["/api/v1/cart"]["get"]
    assert paths["/api/v1/cart"]["delete"]
    assert paths["/api/v1/cart/items"]["post"]
    assert paths["/api/v1/cart/items/{item_id}"]["patch"]
    assert paths["/api/v1/cart/items/{item_id}"]["delete"]

def test_openapi_registers_tailoring_request_and_tailor_approval_routes():
    paths = app.openapi()["paths"]
    assert paths["/api/v1/tailoring-requests"]["get"]
    assert paths["/api/v1/tailoring-requests"]["post"]
    assert paths["/api/v1/tailoring-requests/{request_id}"]["get"]
    assert paths["/api/v1/tailoring-requests/{request_id}/status"]["patch"]
    assert paths["/api/v1/tailors/{tailor_id}/approval"]["patch"]

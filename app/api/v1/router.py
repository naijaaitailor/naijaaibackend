
from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    health,
    users,
    measurements,
    tailors,
    wallets,
    ai_designs,
    marketplace,
    orders,
    support,
    subscriptions,
    cart,
    tailoring_requests,
    messaging,
    admin_dashboard,
    referrals,
    marketplace_checkout,
    family_members,
    tailoring_pricing,
    commissions,
    provider_finance,
)

router = APIRouter()

router.include_router(
    health.router,
    tags=["Health"],
)

router.include_router(
    auth.router,
    prefix="/auth",
    tags=["Authentication"],
)

router.include_router(
    users.router,
    prefix="/users",
    tags=["Users"],
)

router.include_router(
    measurements.router,
    prefix="/measurements",
    tags=["Measurements"],
)

router.include_router(
    family_members.router,
    prefix="/family-members",
    tags=["Family members"],
)

router.include_router(
    tailors.router,
    prefix="/tailors",
    tags=["Tailors"],
)

router.include_router(
    wallets.router,
    prefix="/wallets",
    tags=["Wallet"],
)

router.include_router(
    ai_designs.router,
    prefix="/ai-designs",
    tags=["AI Design Studio"],
)

router.include_router(marketplace.router, tags=["Marketplace"])
router.include_router(orders.router, prefix="/orders", tags=["Orders"])
router.include_router(support.router, prefix="/support", tags=["Support"])
router.include_router(subscriptions.router, prefix="/subscriptions", tags=["Subscriptions"])
router.include_router(cart.router, prefix="/cart", tags=["Cart"])
router.include_router(tailoring_requests.router, prefix="/tailoring-requests", tags=["Tailoring Requests"])
router.include_router(messaging.router, prefix="/messaging", tags=["Messaging"])
router.include_router(admin_dashboard.router, prefix="/admin", tags=["Administrator dashboard"])
router.include_router(referrals.router, prefix="/referrals", tags=["Referrals and rewards"])
router.include_router(marketplace_checkout.router, prefix="/marketplace/checkout", tags=["Marketplace checkout"])
router.include_router(tailoring_pricing.router, prefix="/tailoring-pricing", tags=["Tailoring pricing and quotations"])
router.include_router(commissions.router, prefix="/commissions", tags=["Commissions and provider earnings"])
router.include_router(provider_finance.router, prefix="/provider-finances", tags=["Provider bank accounts"])





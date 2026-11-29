from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.api.v1.endpoints.cart import (CartItemInput, CartQuantityInput, add_cart_item, get_cart, update_cart_item, remove_cart_item)
from app.models.marketplace import Category, Product
from app.models.seller_marketplace import ProductVariant, SellerApplication
from app.models.user import User
from app.models.tailor import Tailor
from app.api.v1.endpoints.tailoring_requests import TailoringRequestCreate, TailoringStatusUpdate, create_request, update_request_status


def test_cart_persistence_stock_and_owner_scoping():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        seller = User(phone_number="+2348000000001")
        customer = User(phone_number="+2348000000002")
        other = User(phone_number="+2348000000003")
        tailor_user = User(phone_number="+2348000000004")
        db.add_all([seller, customer, other, tailor_user]); db.flush()
        db.add(SellerApplication(user_id=seller.id, business_name="Test shop", full_name="Seller", phone_number=seller.phone_number,
            business_address="Test address", state="Lagos", lga="Ikeja", category="Fabric", documents=[], status="approved"))
        category = Category(name="Fabric test", slug="fabric-test"); db.add(category); db.flush()
        product = Product(seller_id=seller.id, category_id=category.id, name="Ankara", slug="ankara-test", price=1000, stock_quantity=10, condition="new", is_active=True)
        db.add(product); db.flush()
        variant = ProductVariant(product_id=product.id, name="Blue · 2 yards", attributes={"colour": "Blue"}, price=1250, stock_quantity=3)
        db.add(variant)
        tailor = Tailor(user_id=tailor_user.id, business_name="Approved Tailor", is_active=True)
        db.add(tailor); db.commit()

        added = add_cart_item(CartItemInput(product_id=product.id, variant_id=variant.id, quantity=2), db, customer)
        assert added["unit_price"] == 1250 and added["quantity"] == 2
        cart = get_cart(db, customer)
        assert cart["subtotal"] == 2500 and len(cart["items"]) == 1
        item_id = added["id"]
        sewing = create_request(TailoringRequestCreate(tailor_id=tailor.id, product_id=product.id, variant_id=variant.id, material_quantity=2, delivery_address="123 Lagos Road"), db, customer)
        assert sewing["status"] == "pending" and sewing["product_id"] == product.id
        processing = update_request_status(sewing["id"], TailoringStatusUpdate(status="accepted"), db, tailor_user)
        assert processing["status"] == "accepted" and len(processing["events"]) == 2
        try:
            update_cart_item(item_id, CartQuantityInput(quantity=4), db, customer)
            assert False, "stock overflow must be rejected"
        except HTTPException as exc:
            assert exc.status_code == 409
        try:
            remove_cart_item(item_id, db, other)
            assert False, "other users must not remove this cart item"
        except HTTPException as exc:
            assert exc.status_code == 404
        update_cart_item(item_id, CartQuantityInput(quantity=3), db, customer)
        remove_cart_item(item_id, db, customer)
        assert get_cart(db, customer)["items"] == []
    finally:
        db.close(); Base.metadata.drop_all(engine); engine.dispose()


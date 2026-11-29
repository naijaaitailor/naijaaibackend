from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.dependencies.auth import get_current_user
from app.models.cart import Cart, CartItem
from app.models.marketplace import Product
from app.models.seller_marketplace import ProductVariant, SellerApplication
from app.models.user import User

router = APIRouter()


class CartItemInput(BaseModel):
    product_id: int
    variant_id: int | None = None
    quantity: int = Field(ge=1, le=100)


class CartQuantityInput(BaseModel):
    quantity: int = Field(ge=1, le=100)


def _cart(db: Session, user_id: int) -> Cart:
    row = db.query(Cart).filter(Cart.user_id == user_id).first()
    if row is None:
        row = Cart(user_id=user_id)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _line_out(db: Session, line: CartItem) -> dict:
    product = db.query(Product).options(joinedload(Product.images)).filter(Product.id == line.product_id).first()
    if product is None:
        return {"id": line.id, "product_id": line.product_id, "variant_id": line.variant_id, "quantity": line.quantity}
    variant = db.query(ProductVariant).filter(ProductVariant.id == line.variant_id).first() if line.variant_id else None
    return {
        "id": line.id,
        "product_id": product.id,
        "variant_id": line.variant_id,
        "quantity": line.quantity,
        "unit_price": float(variant.price if variant and variant.price is not None else product.price),
        "product": {
            "id": product.id, "seller_id": product.seller_id, "name": product.name,
            "price": float(product.price), "currency": product.currency,
            "stock_quantity": product.stock_quantity, "condition": product.condition,
            "images": [{"image_url": image.image_url, "alt_text": image.alt_text} for image in product.images],
        },
        "variant": ({"id": variant.id, "name": variant.name, "price": float(variant.price) if variant.price is not None else None,
                     "stock_quantity": variant.stock_quantity, "image_url": variant.image_url, "attributes": variant.attributes}
                    if variant else None),
    }


@router.get("")
def get_cart(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cart = _cart(db, user.id)
    lines = db.query(CartItem).filter(CartItem.cart_id == cart.id).order_by(CartItem.id).all()
    items = [_line_out(db, line) for line in lines]
    total = sum(row.get("unit_price", 0) * row["quantity"] for row in items)
    return {"id": cart.id, "items": items, "subtotal": round(total, 2), "currency": "NGN"}


@router.post("/items")
def add_cart_item(payload: CartItemInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    product = db.query(Product).filter(Product.id == payload.product_id, Product.is_active.is_(True)).first()
    if not product:
        raise HTTPException(404, "Product not found or unavailable.")
    if not db.query(SellerApplication.id).filter(SellerApplication.user_id == product.seller_id, SellerApplication.status == "approved").first():
        raise HTTPException(409, "This seller is not currently approved.")
    variant = None
    if payload.variant_id is not None:
        variant = db.query(ProductVariant).filter(ProductVariant.id == payload.variant_id, ProductVariant.product_id == product.id).first()
        if not variant:
            raise HTTPException(404, "Product variant not found.")
    stock = variant.stock_quantity if variant else product.stock_quantity
    cart = _cart(db, user.id)
    line = db.query(CartItem).filter(CartItem.cart_id == cart.id, CartItem.product_id == product.id, CartItem.variant_id == payload.variant_id).first()
    quantity = (line.quantity if line else 0) + payload.quantity
    if quantity > stock:
        raise HTTPException(409, "Requested quantity exceeds available stock.")
    if line:
        line.quantity = quantity
    else:
        line = CartItem(cart_id=cart.id, product_id=product.id, variant_id=payload.variant_id, quantity=quantity)
        db.add(line)
    db.commit()
    db.refresh(line)
    return _line_out(db, line)


@router.patch("/items/{item_id}")
def update_cart_item(item_id: int, payload: CartQuantityInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cart = _cart(db, user.id)
    line = db.query(CartItem).filter(CartItem.id == item_id, CartItem.cart_id == cart.id).first()
    if not line:
        raise HTTPException(404, "Cart item not found.")
    product = db.query(Product).filter(Product.id == line.product_id, Product.is_active.is_(True)).first()
    variant = db.query(ProductVariant).filter(ProductVariant.id == line.variant_id, ProductVariant.product_id == line.product_id).first() if line.variant_id else None
    stock = variant.stock_quantity if variant else product.stock_quantity if product else 0
    if payload.quantity > stock:
        raise HTTPException(409, "Requested quantity exceeds available stock.")
    line.quantity = payload.quantity
    db.commit()
    return _line_out(db, line)


@router.delete("/items/{item_id}", status_code=204)
def remove_cart_item(item_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cart = _cart(db, user.id)
    line = db.query(CartItem).filter(CartItem.id == item_id, CartItem.cart_id == cart.id).first()
    if not line:
        raise HTTPException(404, "Cart item not found.")
    db.delete(line)
    db.commit()


@router.delete("", status_code=204)
def clear_cart(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cart = _cart(db, user.id)
    db.query(CartItem).filter(CartItem.cart_id == cart.id).delete(synchronize_session=False)
    db.commit()

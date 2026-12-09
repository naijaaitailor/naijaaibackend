import re
import uuid
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi import UploadFile, File, Form
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.exc import IntegrityError
from app.core.database import get_db
from app.core.admin_permissions import require_admin
from app.dependencies.auth import get_current_user
from app.models.marketplace import Category, Product, ProductImage
from app.models.user import User
from app.models.seller_marketplace import ProductVariant, SellerApplication, SellerAuditLog
from app.schemas.marketplace import CategoryCreate, CategoryOut, ProductCreate, ProductUpdate, ProductOut, ImageCreate, ImageOut
from app.core.config import settings
from app.services.platform_service import audit_admin_action
from PIL import Image, UnidentifiedImageError
from io import BytesIO
from pydantic import BaseModel, Field

router = APIRouter()

class SellerApplicationIn(BaseModel):
    business_name: str = Field(min_length=2, max_length=180)
    full_name: str = Field(min_length=2, max_length=180)
    email: str | None = None
    phone_number: str = Field(min_length=7, max_length=20)
    description: str | None = Field(default=None, max_length=3000)
    business_address: str = Field(min_length=5, max_length=1000)
    state: str = Field(min_length=2, max_length=100)
    lga: str = Field(min_length=2, max_length=100)
    category: str = Field(min_length=2, max_length=100)
    logo_url: str | None = None
    documents: list[str] = Field(default_factory=list, max_length=10)

class SellerReviewIn(BaseModel):
    status: str = Field(pattern="^(approved|rejected|suspended)$")
    reason: str | None = Field(default=None, max_length=2000)

class VariantIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    sku: str | None = Field(default=None, max_length=100)
    attributes: dict[str, str] = Field(default_factory=dict)
    price: float | None = Field(default=None, gt=0)
    stock_quantity: int = Field(ge=0)
    image_url: str | None = None

def require_approved_seller(db: Session, user: User) -> None:
    if user.is_admin:
        require_admin(user, "marketplace:manage")
        return
    if not user.is_admin and not db.query(SellerApplication.id).filter(SellerApplication.user_id == user.id, SellerApplication.status == "approved").first():
        raise HTTPException(403, "An approved seller account is required.")

@router.post("/seller-applications", status_code=201)
def apply_as_seller(payload: SellerApplicationIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    existing = db.query(SellerApplication).filter(SellerApplication.user_id == user.id, SellerApplication.status.in_(["pending", "approved", "suspended"])).first()
    if existing:
        raise HTTPException(409, "An active seller application already exists.")
    row = SellerApplication(user_id=user.id, **payload.model_dump(), status="pending")
    db.add(row); db.commit(); db.refresh(row)
    return row

@router.get("/seller-applications/mine")
def my_seller_application(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.query(SellerApplication).filter(SellerApplication.user_id == user.id).order_by(SellerApplication.id.desc()).first()

@router.get("/admin/seller-applications")
def admin_seller_applications(status_filter: str | None = Query(None, alias="status"), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "marketplace:read")
    query = db.query(SellerApplication)
    if status_filter: query = query.filter(SellerApplication.status == status_filter)
    return query.order_by(SellerApplication.created_at.desc()).offset(offset).limit(limit).all()

@router.patch("/admin/seller-applications/{application_id}")
def review_seller_application(application_id: int, payload: SellerReviewIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "marketplace:manage")
    row = db.query(SellerApplication).filter(SellerApplication.id == application_id).with_for_update().first()
    if not row: raise HTTPException(404, "Seller application not found.")
    row.status = payload.status; row.review_reason = payload.reason
    if payload.status == "approved":
        seller = db.query(User).filter(User.id == row.user_id).first(); seller.role_tailor = True
    db.add(SellerAuditLog(admin_id=user.id, seller_application_id=row.id, action=payload.status, note=payload.reason))
    audit_admin_action(db, user.id, f"seller_application.{payload.status}", "seller_application", row.id, {"reason": payload.reason})
    db.commit(); db.refresh(row); return row

@router.get("/seller/products", response_model=list[ProductOut])
def seller_products(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    approved = db.query(SellerApplication.id).filter(SellerApplication.user_id == user.id, SellerApplication.status == "approved").first()
    if not approved: raise HTTPException(403, "An approved seller account is required.")
    return db.query(Product).options(joinedload(Product.images)).filter(Product.seller_id == user.id).order_by(Product.created_at.desc()).all()

@router.get("/seller/dashboard")
def seller_dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    approved = db.query(SellerApplication.id).filter(SellerApplication.user_id == user.id, SellerApplication.status == "approved").first()
    if not approved: raise HTTPException(403, "An approved seller account is required.")
    products = db.query(Product).filter(Product.seller_id == user.id)
    from app.models.marketplace import Order
    orders = db.query(Order).filter(Order.seller_id == user.id)
    return {"product_count": products.count(), "active_product_count": products.filter(Product.is_active.is_(True)).count(), "order_count": orders.count(), "sales_total": float(sum(float(o.total) for o in orders.filter(Order.status.in_(["delivered"])).all()))}

@router.get("/products/{product_id}/variants")
def list_product_variants(product_id: int, db: Session = Depends(get_db)):
    return db.query(ProductVariant).filter(ProductVariant.product_id == product_id).order_by(ProductVariant.id).all()

@router.post("/products/{product_id}/variants", status_code=201)
def add_product_variant(product_id: int, payload: VariantIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product: raise HTTPException(404, "Product not found.")
    if product.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can manage variants.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    row = ProductVariant(product_id=product_id, **payload.model_dump()); db.add(row)
    try: db.commit(); db.refresh(row)
    except IntegrityError as exc: db.rollback(); raise HTTPException(409, "Variant SKU already exists.") from exc
    return row

@router.put("/products/{product_id}/variants/{variant_id}")
def update_product_variant(product_id: int, variant_id: int, payload: VariantIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(ProductVariant).join(Product).filter(ProductVariant.id == variant_id, ProductVariant.product_id == product_id).first()
    if not row: raise HTTPException(404, "Variant not found.")
    if row.product.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can manage variants.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    for key, value in payload.model_dump().items(): setattr(row, key, value)
    db.commit(); db.refresh(row); return row

@router.delete("/products/{product_id}/variants/{variant_id}", status_code=204)
def delete_product_variant(product_id: int, variant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(ProductVariant).join(Product).filter(ProductVariant.id == variant_id, ProductVariant.product_id == product_id).first()
    if not row: raise HTTPException(404, "Variant not found.")
    if row.product.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can manage variants.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    product = row.product
    db.delete(row)
    db.flush()
    if not product.images:
        product.is_active = False
    db.commit()

def slugify(value: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", value.lower())).strip("-")

@router.get("/categories", response_model=list[CategoryOut])
def list_categories(db: Session = Depends(get_db)):
    return db.query(Category).filter(Category.is_active.is_(True)).order_by(Category.name).all()

@router.post("/categories", response_model=CategoryOut, status_code=201)
def create_category(payload: CategoryCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "marketplace:manage")
    row = Category(**payload.model_dump())
    db.add(row)
    db.flush()
    audit_admin_action(db, user.id, "category.created", "category", row.id, {"slug": row.slug})
    try:
        db.commit(); db.refresh(row)
    except IntegrityError as exc:
        db.rollback(); raise HTTPException(409, "Category name or slug already exists.") from exc
    return row

@router.put("/categories/{category_id}", response_model=CategoryOut)
def update_category(category_id: int, payload: CategoryCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "marketplace:manage")
    row = db.query(Category).filter(Category.id == category_id).first()
    if not row: raise HTTPException(404, "Category not found.")
    previous = {"name": row.name, "slug": row.slug, "is_active": row.is_active}
    for key, value in payload.model_dump().items(): setattr(row, key, value)
    audit_admin_action(db, user.id, "category.updated", "category", row.id, {"before": previous, "after": {"name": row.name, "slug": row.slug, "is_active": row.is_active}})
    try: db.commit(); db.refresh(row)
    except IntegrityError as exc: db.rollback(); raise HTTPException(409, "Category name or slug already exists.") from exc
    return row

@router.delete("/categories/{category_id}", status_code=204)
def archive_category(category_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_admin(user, "marketplace:manage")
    row = db.query(Category).filter(Category.id == category_id).first()
    if not row: raise HTTPException(404, "Category not found.")
    row.is_active = False
    audit_admin_action(db, user.id, "category.archived", "category", row.id, {"slug": row.slug})
    db.commit()

@router.get("/products", response_model=list[ProductOut])
def list_products(q: str | None = Query(None, max_length=120), category_id: int | None = None,
                  seller_id: int | None = None, min_price: float | None = Query(None, ge=0),
                  max_price: float | None = Query(None, ge=0), condition: str | None = None,
                  offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    approved_sellers = db.query(SellerApplication.user_id).filter(SellerApplication.status == "approved")
    query = db.query(Product).options(joinedload(Product.images)).join(Category).filter(Product.is_active.is_(True), Category.is_active.is_(True), Product.seller_id.in_(approved_sellers))
    if q: query = query.filter(Product.name.ilike(f"%{q.strip()}%") | Product.description.ilike(f"%{q.strip()}%"))
    if category_id: query = query.filter(Product.category_id == category_id)
    if seller_id: query = query.filter(Product.seller_id == seller_id)
    if min_price is not None: query = query.filter(Product.price >= min_price)
    if max_price is not None: query = query.filter(Product.price <= max_price)
    if condition:
        if condition not in ("new", "used"): raise HTTPException(422, "condition must be new or used")
        query = query.filter(Product.condition == condition)
    return query.order_by(Product.created_at.desc()).offset(offset).limit(limit).all()

@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(payload: ProductCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    approved = db.query(SellerApplication).filter(SellerApplication.user_id == user.id, SellerApplication.status == "approved").first()
    if not approved:
        raise HTTPException(403, "An approved seller account is required to list products.")
    if not db.query(Category).filter(Category.id == payload.category_id, Category.is_active.is_(True)).first():
        raise HTTPException(404, "Active category not found.")
    slug = slugify(payload.name)
    if db.query(Product.id).filter(Product.slug == slug).first(): slug = f"{slug}-{user.id}-{abs(hash(payload.name)) % 100000}"
    # Listings stay private until a seller adds at least one product image.
    row = Product(**payload.model_dump(), seller_id=user.id, slug=slug, is_active=False)
    db.add(row); db.commit(); db.refresh(row); return row

@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Session = Depends(get_db)):
    approved_sellers = db.query(SellerApplication.user_id).filter(SellerApplication.status == "approved")
    row = db.query(Product).options(joinedload(Product.images)).filter(Product.id == product_id, Product.is_active.is_(True), Product.seller_id.in_(approved_sellers)).first()
    if not row: raise HTTPException(404, "Product not found.")
    return row

@router.put("/products/{product_id}", response_model=ProductOut)
def update_product(product_id: int, payload: ProductUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(Product).filter(Product.id == product_id).first()
    if not row: raise HTTPException(404, "Product not found.")
    if row.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can update this product.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    changes = payload.model_dump(exclude_unset=True)
    if "category_id" in changes and not db.query(Category).filter(Category.id == changes["category_id"], Category.is_active.is_(True)).first(): raise HTTPException(404, "Active category not found.")
    for key, value in changes.items(): setattr(row, key, value)
    db.commit(); db.refresh(row); return row

@router.delete("/products/{product_id}", status_code=204)
def delete_product(product_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(Product).filter(Product.id == product_id).first()
    if not row: raise HTTPException(404, "Product not found.")
    if row.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can archive this product.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    row.is_active = False
    db.commit()

@router.post("/products/{product_id}/images", response_model=ImageOut, status_code=201)
def add_product_image(product_id: int, payload: ImageCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product: raise HTTPException(404, "Product not found.")
    if product.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can manage product images.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    if payload.is_primary:
        for image in product.images: image.is_primary = False
    row = ProductImage(product_id=product_id, image_url=str(payload.image_url), alt_text=payload.alt_text,
                       position=payload.position, is_primary=payload.is_primary)
    db.add(row); product.is_active = True; db.commit(); db.refresh(row); return row

@router.post("/products/{product_id}/images/upload", response_model=ImageOut, status_code=201)
async def upload_product_image(product_id: int, file: UploadFile = File(...), alt_text: str | None = Form(None),
                               position: int = Form(0, ge=0), is_primary: bool = Form(False),
                               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product: raise HTTPException(404, "Product not found.")
    if product.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can manage product images.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    raw = await file.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024: raise HTTPException(413, "Image exceeds the 10 MB limit.")
    try:
        image = Image.open(BytesIO(raw))
        if image.format not in {"JPEG", "PNG", "WEBP"}: raise HTTPException(415, "Upload a JPEG, PNG, or WebP image.")
        image.verify()
    except (UnidentifiedImageError, OSError): raise HTTPException(415, "Uploaded file is not a valid image.")
    ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[image.format]
    public_root = Path(settings.PUBLIC_MEDIA_STORAGE_DIR).resolve()
    product_root = Path(settings.PRODUCT_MEDIA_STORAGE_DIR).resolve()
    directory = (product_root / str(product_id)).resolve()
    if product_root not in directory.parents or public_root not in directory.parents:
        raise HTTPException(500, "Public product media storage is misconfigured.")
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    (directory / filename).write_bytes(raw)
    if is_primary:
        for existing in product.images: existing.is_primary = False
    relative_media_path = directory.joinpath(filename).relative_to(public_root).as_posix()
    row = ProductImage(product_id=product_id, image_url=f"/media/{relative_media_path}", alt_text=alt_text, position=position, is_primary=is_primary)
    db.add(row); product.is_active = True; db.commit(); db.refresh(row); return row

@router.delete("/products/{product_id}/images/{image_id}", status_code=204)
def delete_product_image(product_id: int, image_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(ProductImage).join(Product).filter(ProductImage.id == image_id, ProductImage.product_id == product_id).first()
    if not row: raise HTTPException(404, "Product image not found.")
    if row.product.seller_id != user.id:
        if not user.is_admin: raise HTTPException(403, "Only the seller can manage product images.")
        require_admin(user, "marketplace:manage")
    require_approved_seller(db, user)
    db.delete(row); db.commit()

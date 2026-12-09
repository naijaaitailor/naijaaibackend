from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import router as api_router
from app.admin_portal import router as admin_portal_router
from app.core.config import settings
from app.core.logging import setup_logging
from app.core.rate_limit import rate_limit_middleware

setup_logging()

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Backend API for the Naija AI Tailor application.",
    docs_url="/docs",
    redoc_url="/redoc",
)

origins = (
    ["*"]
    if settings.CORS_ORIGINS == "*"
    else [
        origin.strip()
        for origin in settings.CORS_ORIGINS.split(",")
        if origin.strip()
    ]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.middleware("http")(rate_limit_middleware)

app.include_router(
    api_router,
    prefix=settings.API_V1_PREFIX,
)
app.include_router(admin_portal_router)
app.mount(
    "/admin-assets",
    StaticFiles(directory=Path(__file__).parent / "static" / "admin"),
    name="admin-assets",
)

media_dir = Path(settings.PUBLIC_MEDIA_STORAGE_DIR).resolve()
media_dir.mkdir(parents=True, exist_ok=True)


@app.get("/media/{asset_path:path}", include_in_schema=False)
def public_media(asset_path: str):
    """Serve intentionally public assets while denying every private subtree."""
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    normalized = asset_path.replace("\\", "/").lstrip("/")
    if not normalized or normalized == "ai-designs" or normalized.startswith("ai-designs/"):
        raise HTTPException(status_code=404, detail="Media not found.")
    root = media_dir
    target = (root / normalized).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Media not found.")
    return FileResponse(target, headers={
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "public, max-age=3600",
    })


@app.get("/")
def root():
    return {
        "name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "docs": "/docs",
    }

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "naija-ai-tailor-api",
        "version": "1.0.0",
    }

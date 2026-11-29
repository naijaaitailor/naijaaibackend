import hashlib
import hmac
from typing import Any

import httpx
from fastapi import HTTPException, status

from app.core.config import settings


def require_paystack_key() -> str:
    key = settings.PAYSTACK_SECRET_KEY
    if not key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Paystack is not configured.")
    return key


def paystack_request(method: str, path: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    key = require_paystack_key()
    try:
        response = httpx.request(
            method,
            f"{settings.PAYSTACK_BASE_URL.rstrip('/')}/{path.lstrip('/')}",
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            timeout=20.0,
        )
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Paystack rejected or could not complete the request.") from exc
    except (httpx.RequestError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Unable to communicate with Paystack.") from exc
    if not isinstance(data, dict) or not data.get("status"):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Paystack returned an unsuccessful response.")
    result = data.get("data") or {}
    if not isinstance(result, dict):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Paystack returned an invalid response.")
    return result


def verify_paystack_signature(raw_body: bytes, signature: str) -> bool:
    if not signature:
        return False
    key = require_paystack_key()
    expected = hmac.new(key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(signature, expected)

import hashlib
import hmac
import re
import time
from typing import Any

import httpx
from fastapi import HTTPException, status

from app.core.config import settings


def require_paystack_key() -> str:
    key = settings.PAYSTACK_SECRET_KEY
    if not key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Paystack is not configured.")
    return key


def paystack_request_data(method: str, path: str, *, payload: dict[str, Any] | None = None) -> Any:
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
    return data.get("data")


def paystack_request(method: str, path: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    result = paystack_request_data(method, path, payload=payload)
    if not isinstance(result, dict):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Paystack returned an invalid response.")
    return result


def verify_paystack_signature(raw_body: bytes, signature: str, *, legacy_signature: str | None = None,
                              now: int | None = None) -> bool:
    """Verify current timestamped Paystack-Signature or legacy x-paystack-signature."""
    timestamp = None
    candidates = []
    for part in signature.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            continue
        if key == "t":
            if timestamp is not None or not value.isdigit():
                return False
            timestamp = int(value)
        elif key == "v1":
            kid, colon, digest = value.partition(":")
            if colon and kid.startswith("whk_") and re.fullmatch(r"[0-9a-f]{128}", digest):
                candidates.append((kid, digest))
    if timestamp is not None:
        if not candidates:
            return False
        current = int(time.time()) if now is None else int(now)
        if abs(current - timestamp) > settings.PAYSTACK_WEBHOOK_TOLERANCE_SECONDS:
            return False
        secret_map = {}
        for item in (settings.PAYSTACK_WEBHOOK_SECRETS or "").split(","):
            kid, sep, secret = item.strip().partition("=")
            if sep and kid.startswith("whk_") and secret.startswith("whsec_"):
                secret_map[kid] = secret
        message = str(timestamp).encode() + b"." + raw_body
        for kid, digest in candidates:
            secret = secret_map.get(kid)
            if not secret:
                continue
            expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha512).hexdigest()
            if hmac.compare_digest(expected, digest):
                return True
        return False
    # Paystack continues to send this legacy, unsigned-timestamp format while a
    # secret key is active. Keep accepting it during migration until deployed
    # webhooks are confirmed to carry Paystack-Signature.
    provided = legacy_signature or signature
    if not re.fullmatch(r"[0-9a-f]{128}", provided or ""):
        return False
    key = settings.PAYSTACK_SECRET_KEY
    if not key:
        return False
    expected = hmac.new(key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(provided, expected)

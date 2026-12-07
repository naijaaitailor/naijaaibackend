import ipaddress
import logging
import os
import secrets
import socket
from pathlib import Path
from urllib.parse import urlparse

import httpx

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.engagement import AIDesign, AIGarmentVideoJob
from app.services.ai_video_provider import VideoProviderUnavailable, configured_provider

logger = logging.getLogger(__name__)


def _store_provider_video(row: AIGarmentVideoJob, remote_url: str) -> str | None:
    """Download a provider result into private storage; never persist a bearer URL."""
    parsed = urlparse(remote_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    try:
        addresses = {ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)}
        if not addresses or any(not address.is_global for address in addresses):
            return None
    except (OSError, ValueError):
        return None

    root = Path(settings.AI_VIDEO_STORAGE_DIR).resolve()
    directory = (root / str(row.user_id)).resolve()
    target = (directory / f"{row.job_reference}.mp4").resolve()
    if root not in directory.parents or directory not in target.parents:
        logger.error("AI video private storage path rejected")
        return None
    directory.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".mp4.part")
    total = 0
    try:
        with httpx.stream("GET", remote_url, timeout=60.0, follow_redirects=False) as response:
            if response.status_code != 200:
                return None
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            if content_type not in {"video/mp4", "application/octet-stream"}:
                return None
            try:
                declared_size = int(response.headers.get("content-length", "0"))
            except ValueError:
                declared_size = 0
            if declared_size > settings.AI_VIDEO_MAX_BYTES:
                return None
            with temporary.open("wb") as output:
                for chunk in response.iter_bytes(64 * 1024):
                    total += len(chunk)
                    if total > settings.AI_VIDEO_MAX_BYTES:
                        raise ValueError("provider video exceeds configured size limit")
                    output.write(chunk)
        if total == 0:
            return None
        with temporary.open("rb") as completed:
            header = completed.read(12)
        if len(header) < 12 or header[4:8] != b"ftyp":
            return None
        os.replace(temporary, target)
        return f"private-video://{row.user_id}/{target.name}"
    except (httpx.HTTPError, OSError, ValueError):
        logger.warning("AI video could not be saved to private storage")
        return None
    finally:
        temporary.unlink(missing_ok=True)


def create_rotation_job(db: Session, *, user_id: int, design_id: int) -> AIGarmentVideoJob:
    design = db.query(AIDesign).filter_by(id=design_id, user_id=user_id).first()
    if design is None:
        raise HTTPException(404, "Saved design not found.")
    provider = configured_provider()
    enabled = settings.AI_VIDEO_ENABLED and provider is not None
    row = AIGarmentVideoJob(
        job_reference="NATVID_" + secrets.token_urlsafe(20), user_id=user_id,
        design_id=design.id, status="submitting" if enabled else "disabled",
        progress=0, provider=settings.AI_VIDEO_PROVIDER if enabled else None,
        failure_code=None if enabled else "provider_unavailable",
        failure_message=None if enabled else "No supported image-to-video provider is configured. Video generation is currently unavailable.",
    )
    db.add(row); db.commit(); db.refresh(row)
    if enabled and provider is not None:
        try:
            row.provider_job_id = provider.start_rotation(
                image_url=design.image_url, idempotency_key=row.job_reference)
            row.status = "queued"
            row.progress = 1
        except VideoProviderUnavailable as exc:
            # Do not automatically retry a task-create POST: its response can
            # time out after the provider has accepted and charged the task.
            row.status = "submission_unknown"
            row.failure_code = "provider_response_unknown"
            row.failure_message = str(exc)[:500]
        except Exception:
            row.status = "submission_unknown"
            row.failure_code = "provider_response_unknown"
            row.failure_message = "Provider submission outcome is unknown; automatic retry is disabled."
        db.commit()
        db.refresh(row)
    return row


def refresh_rotation_job(db: Session, row: AIGarmentVideoJob) -> AIGarmentVideoJob:
    provider = configured_provider()
    if row.provider_job_id and row.status in {"queued", "processing"} and provider is not None:
        try:
            result = provider.job_status(row.provider_job_id)
        except VideoProviderUnavailable:
            # A GET status lookup is safe to retry later; retain the last known state.
            return row
        row.status = str(result.get("status") or row.status)
        row.progress = max(0, min(100, int(result.get("progress") or row.progress)))
        remote_video_url = result.get("video_url")
        if remote_video_url and row.status == "succeeded":
            row.result_video_url = _store_provider_video(row, str(remote_video_url))
            if row.result_video_url is None:
                row.failure_code = "private_storage_unavailable"
                row.failure_message = "The generated video is not available because it could not be saved securely."
        row.failure_code = result.get("failure_code") or row.failure_code
        row.failure_message = result.get("failure_message") or row.failure_message
        db.commit()
        db.refresh(row)
    return row


def video_job_payload(row: AIGarmentVideoJob) -> dict:
    estimated_usd = round(settings.AI_VIDEO_COST_PER_SECOND_USD * settings.AI_VIDEO_DURATION_SECONDS, 2)
    return {"id": row.id, "job_reference": row.job_reference, "design_id": row.design_id,
        "status": row.status, "progress": row.progress, "provider": row.provider,
        # Provider URLs are bearer capabilities and must never be returned in
        # JSON. Media is available only through the owner-authenticated API.
        "video_url": f"{settings.API_V1_PREFIX}/ai-designs/video/jobs/{row.id}/media"
            if (row.result_video_url or "").startswith("private-video://") else None,
        "failure_code": row.failure_code,
        "message": row.failure_message, "created_at": row.created_at,
        "estimated_cost_usd": estimated_usd if row.provider else None,
        "disclaimer": "The generated clip is an AI interpretation; fabric details and garment rotation are not guaranteed."}

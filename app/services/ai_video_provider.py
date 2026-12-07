from typing import Protocol

import httpx

from app.core.config import settings


class AIVideoProvider(Protocol):
    """Contract for asynchronous image-to-video vendors."""
    def start_rotation(self, *, image_url: str, idempotency_key: str) -> str: ...
    def job_status(self, provider_job_id: str) -> dict: ...


class VideoProviderUnavailable(RuntimeError):
    pass


class RunwayGen4TurboProvider:
    """Disabled-by-default adapter for Runway's documented image-to-video task API."""

    def __init__(self, *, api_key: str, base_url: str = "https://api.dev.runwayml.com",
                 timeout_seconds: float = 20.0, duration_seconds: int = 5):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._duration = duration_seconds

    def _request(self, method: str, path: str, *, payload: dict | None = None) -> dict:
        try:
            response = httpx.request(method, f"{self._base_url}{path}",
                headers={"Authorization": f"Bearer {self._api_key}",
                         "X-Runway-Version": "2024-11-06"},
                json=payload, timeout=self._timeout)
            response.raise_for_status()
            result = response.json()
        except httpx.HTTPStatusError as exc:
            raise VideoProviderUnavailable(f"Runway returned HTTP {exc.response.status_code}.") from exc
        except (httpx.RequestError, ValueError) as exc:
            raise VideoProviderUnavailable("Runway request failed or timed out.") from exc
        if not isinstance(result, dict):
            raise VideoProviderUnavailable("Runway returned an invalid task response.")
        return result

    def start_rotation(self, *, image_url: str, idempotency_key: str) -> str:
        # The upstream API does not document an idempotency header for task
        # creation. Callers persist the local submitting state before this POST
        # and must reconcile uncertain responses rather than resubmit.
        if not image_url.startswith("https://"):
            raise VideoProviderUnavailable("Runway requires an HTTPS accessible image URL.")
        result = self._request("POST", "/v1/image_to_video", payload={
            "model": "gen4_turbo",
            "promptImage": image_url,
            "promptText": (
                "Create a five-second fashion concept video of a model wearing the "
                "garment shown, with a slow, subtle turn to reveal front and side views. "
                "Preserve visible fabric colors and patterns where possible. This is an "
                "AI interpretation; do not invent close-up details absent from the image."
            ),
            "position": "first",
            "ratio": "720:1280",
            "duration": self._duration,
        })
        task_id = result.get("id")
        if not isinstance(task_id, str) or not task_id:
            raise VideoProviderUnavailable("Runway did not return a task identifier.")
        return task_id

    def job_status(self, provider_job_id: str) -> dict:
        result = self._request("GET", f"/v1/tasks/{provider_job_id}")
        state = str(result.get("status") or "").upper()
        mapping = {
            "PENDING": "queued", "THROTTLED": "queued", "RUNNING": "processing",
            "SUCCEEDED": "succeeded", "FAILED": "failed", "CANCELED": "failed",
        }
        output = result.get("output")
        video_url = output[0] if state == "SUCCEEDED" and isinstance(output, list) and output else None
        error = result.get("failure") or result.get("failureCode")
        return {"status": mapping.get(state, "processing"), "progress": 100 if state == "SUCCEEDED" else 5,
                "video_url": video_url if isinstance(video_url, str) else None,
                "failure_code": "provider_failed" if state in {"FAILED", "CANCELED"} else None,
                "failure_message": str(error)[:500] if error else None}


def configured_provider() -> AIVideoProvider | None:
    # Require both app-level enablement and a separate explicit activation
    # approval. This candidate is not usable in the current default config.
    if not (settings.AI_VIDEO_ENABLED and settings.AI_VIDEO_ACTIVATION_APPROVED
            and settings.AI_VIDEO_PROVIDER == "runway" and settings.RUNWAY_API_KEY):
        return None
    if settings.AI_VIDEO_MODEL not in (None, "gen4_turbo"):
        return None
    return RunwayGen4TurboProvider(api_key=settings.RUNWAY_API_KEY,
        base_url=settings.RUNWAY_API_BASE_URL,
        duration_seconds=settings.AI_VIDEO_DURATION_SECONDS)

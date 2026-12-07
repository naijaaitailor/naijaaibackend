# Railway persistent media storage

The API stores public product images separately from private customer and provider media. A Railway volume must be mounted before enabling uploads. The paths below are the application paths to configure as Railway service variables; they do not create a volume or change a deployment.

## Volume mount and variables

Attach a persistent volume to the API service at `/data`. Configure:

```text
PUBLIC_MEDIA_STORAGE_DIR=/data/media
PRODUCT_MEDIA_STORAGE_DIR=/data/media/products
AI_DESIGN_STORAGE_DIR=/data/private/ai-designs
AI_VIDEO_STORAGE_DIR=/data/private/ai-videos
FAMILY_MEMBER_STORAGE_DIR=/data/private/family-profile-photos
PRIVATE_MESSAGE_STORAGE_DIR=/data/private/message-attachments
TAILOR_PORTFOLIO_STORAGE_DIR=/data/private/tailor-portfolios
```

The app creates configured subdirectories as content is uploaded. The mount must be writable by the API process. Keep all private directories outside `PUBLIC_MEDIA_STORAGE_DIR`; only product images and approved public media belong beneath the public root. Back up the volume independently from PostgreSQL and test file restoration.

Railway volumes are attached to a service instance. Keep one API replica when using local filesystem media. If the API needs multiple replicas, move these media classes to shared object storage before scaling; Redis-backed rate limits do not make local files shared.

## Security behavior

- `/media/...` serves public assets, rejects traversal, and blocks the legacy `/media/ai-designs/...` subtree.
- AI design images and source images are served by owner-authenticated routes. A user can explicitly create a signed design link that expires after `AI_DESIGN_SHARE_TTL_SECONDS` (one hour by default); anyone holding that link can view that one image until expiry.
- The API redacts signed-share query parameters from Uvicorn access logs. Configure any upstream proxy/CDN access logs to omit query strings on `/api/v1/ai-designs/shared/*` as well.
- Family photos and chat attachments remain behind their existing owner/participant authorization checks.
- Approved portfolio image URLs remain available only for approved, non-archived portfolio entries.
- Generated video provider URLs are not returned to clients. Successful results are copied to `AI_VIDEO_STORAGE_DIR` after HTTPS/public-address checks and are retrieved through an owner-authenticated API route.

Do not rotate `JWT_SECRET_KEY` or `BANK_ACCOUNT_ENCRYPTION_KEY` during migration. Existing bank ciphertext may use the historical JWT-derived key; the service can read that legacy format while new bank details use the dedicated key. A later re-encryption requires a verified database backup, a stable key, and an explicitly approved migration plan.

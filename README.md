# Muhib Clips API

Link resolver for Muhib Clips: paste a YouTube / Instagram / Facebook / TikTok
link, get the video file back for clipping. Public videos only, max 2 hours,
max 400 MB. Only clip videos you own or have permission to use.

Endpoints: `GET /health`, `POST /info {url}`, `POST /download {url, quality}`.

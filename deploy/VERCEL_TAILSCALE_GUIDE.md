# Deployment Guide: Vercel Hobby (Public Frontend) + Tailscale Funnel (API) + Private Tailscale

This setup puts the **Next.js frontend** on Vercel Hobby (fast global HTTPS, zero TLS cert setup on phones) while keeping the **FastAPI backend + SQLite database** on your own machine, exposed to Vercel via **Tailscale Funnel** — plus **private tailnet-only access** for your own devices.

---

## Architecture

```
Public Staff / Phones
  └── https://<your-app>.vercel.app  (Vercel Hobby, Root Dir: frontend/)
        └── Next.js rewrite /api/v1/*  ──►  https://<machine>.<tailnet>.ts.net/api/v1/*
                                                  └── Tailscale Funnel (port 443 -> 127.0.0.1:8000)
                                                        └── allied-backend-1 (FastAPI + SQLite)

Your Own Devices (Private Tailnet)
  └── https://<machine>.<tailnet>.ts.net:8443  (Tailscale Serve, tailnet-only -> 127.0.0.1:3010)
        └── allied-frontend-1 (direct local container, never public)
```

---

## Step 1 — Pre-Flight Security Checklist (Before Turning On Funnel)

Because Tailscale Funnel exposes port `8000` to the public internet, confirm these in `.env` **before** running `tailscale funnel`:

1. **Real secrets & production mode**: Set strong, unique `ADMIN_PASSWORD`, `JWT_SECRET_KEY` (≥ 32 chars), and `SECRET_KEY`, then set `APP_ENV=production` (the app refuses to start with default secrets in production mode).
2. **Keep monday safe**: Leave `MONDAY_READ_ONLY=True` and `MONDAY_SIMULATION_MODE=True` until you are ready to write to a named board.
3. **App URL & CORS**:
   - `APP_BASE_URL=https://<your-app>.vercel.app` (so alert emails and approve-from-phone links point to Vercel).
   - `CORS_ORIGINS=https://<your-app>.vercel.app` (if any client calls the Funnel URL directly).
4. **Back up first** before restarting/rebuilding Docker:
   ```bash
   docker compose exec -T backend python -c "from app.services import backups; print(backups.run())"
   ```

---

## Step 2 — Expose `api-gateway` (Backend :8000) via Tailscale Funnel

1. In the **Tailscale Admin Console**:
   - Enable **MagicDNS** and **HTTPS Certificates** under *DNS*.
   - Enable **Funnel** in your tailnet ACLs (`nodeAttrs` → `"funnel"`).
2. On the host machine running Docker (`allied-backend-1` bound to `127.0.0.1:8000`):
   ```bash
   tailscale funnel --bg 8000
   tailscale funnel status
   ```
3. Verify the public API health endpoint from any browser:
   ```
   https://<machine>.<tailnet>.ts.net/api/v1/health/live
   ```
   It should return `{"status":"ok"}`.

---

## Step 3 — Deploy the Public Frontend on Vercel Hobby

`frontend/next.config.mjs` already rewrites `/api/v1/:path*` to `process.env.NEXT_PUBLIC_API_URL`, so browsers talk same-origin to Vercel.

1. Connect the repo in **Vercel** (or run `vercel` inside `frontend/`):
   - **Framework Preset**: Next.js
   - **Root Directory**: `frontend`
   - **Environment Variable** (Production & Preview):
     - `NEXT_PUBLIC_API_URL` = `https://<machine>.<tailnet>.ts.net` *(no trailing slash)*
2. Deploy (`vercel --prod` or push to your connected branch).
3. Open `https://<your-app>.vercel.app`, sign in, and confirm `/api/v1/health/live` and `/inbox` load cleanly.

> **Vercel Hobby note**: Hobby plan proxy/function timeouts are shorter than Docker's 300s local `proxyTimeout`. Long-running multi-page OCR or drawing comparisons may approach Hobby timeout limits; if needed, run heavy scans from your private Tailscale URL below.

---

## Step 4 — Private Tailscale Access for Your Own Devices

Keep a **private, tailnet-only** HTTPS entry point to your local Docker frontend (`127.0.0.1:3010`) so your own laptop/phone can reach the app directly (even if Vercel is paused, or for long-running local AI/OCR jobs):

```bash
# Tailnet-only (NOT public Funnel) on port 8443:
tailscale serve --bg --https=8443 http://127.0.0.1:3010
tailscale serve status
```

On any device signed into your Tailscale network:
- **Private Frontend**: `https://<machine>.<tailnet>.ts.net:8443`
- **Public Frontend (staff)**: `https://<your-app>.vercel.app`
- **To turn off public API access anytime**: `tailscale funnel --https=443 off`

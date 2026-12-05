# Deploying Transform2Shape

## 0. Vercel Services (Recommended — Single Project)

[`vercel.json`](./vercel.json) configures Transform2Shape as a multi-service Vercel project:
- **`app`** (`root: "."`, `framework: "nextjs"`): Next.js frontend with a `BACKEND_URL` service binding to `backend`.
- **`backend`** (`root: "backend"`, `framework: "fastapi"`, `entrypoint: "main:app"`): FastAPI backend mounted at both `/` and `/api`.
- **Rewrites:** `/api/(.*)` routes directly to `backend`; `/(.*)` routes to `app`. An internal proxy at [`app/api/[...path]/route.ts`](./app/api/%5B...path%5D/route.ts) also forwards `/api/*` via `process.env.BACKEND_URL` if `backend` is kept internal.

Test both services together locally with:
```powershell
vercel dev
```

Leave `NEXT_PUBLIC_API_BASE_URL` **unset** in Vercel Services mode so browser requests stay same-origin under `/api`. Only set `PROVIDER` and your provider tokens (`HF_SPACE_ID`, `HF_TOKEN`, `HF_SPACE_ID_BACKUP`, `HF_TOKEN_BACKUP`, or `FAL_KEY`) in **Vercel → Project Settings → Environment Variables**.

---

## Standalone Frontend + External Backend (Tunnel or Separate Host)

If you deploy the frontend standalone (without `vercel.json` Services) pointing at an external backend URL, set `NEXT_PUBLIC_API_BASE_URL` on Vercel and `CORS_ORIGINS` on your backend host.

---

## 1. Environment Variables Reference

### Frontend (Vercel)
Set in **Vercel → Project Settings → Environment Variables**, then **redeploy** (Next.js inlines `NEXT_PUBLIC_*` variables at build time):

| Variable | Required | Example / Default | Notes |
| :--- | :--- | :--- | :--- |
| `NEXT_PUBLIC_API_BASE_URL` | **Yes** (prod) | `https://your-backend.onrender.com` | Public HTTPS URL of your backend (no trailing slash). Defaults to `http://127.0.0.1:8000` locally. |

### Backend Host (`backend/.env` or Host Dashboard)

| Variable | Required | Default | Notes |
| :--- | :--- | :--- | :--- |
| `PORT` | Auto on most hosts | `8000` | Port uvicorn listens on. |
| `HOST` | No | `0.0.0.0` | Bind interface. |
| `CORS_ORIGINS` | **Yes** (prod) | `http://localhost:3000,http://127.0.0.1:3000` | Comma-separated allowed origins — include your exact Vercel URL (e.g. `https://t2s-app.vercel.app`). |
| `CORS_ORIGIN_REGEX` | No | *(empty)* | Optional regex for Vercel preview URLs (e.g. `^https://.*\.vercel\.app$`). |
| `PROVIDER` | **Yes** | `fal_trellis` | `hf_space` or `fal_trellis`. |
| `HF_SPACE_ID` | If `PROVIDER=hf_space` | `""` | Primary Hugging Face Space (e.g. `stabilityai/stable-fast-3d`). |
| `HF_TOKEN` | If `PROVIDER=hf_space` | `""` | Hugging Face token with Space access. |
| `HF_SPACE_ID_BACKUP` | No | `""` | Fallback Space if primary fails (e.g. `TencentARC/InstantMesh`). |
| `HF_TOKEN_BACKUP` | No | `""` | Optional separate token for backup Space (falls back to `HF_TOKEN`). |
| `HF_TIMEOUT_SECONDS` | No | `300` | Max seconds to wait per Space before falling back / failing. |
| `FAL_KEY` | If `PROVIDER=fal_trellis` | `""` | fal.ai API key. |
| `FAL_MODEL` | If `PROVIDER=fal_trellis` | `fal-ai/trellis` | fal.ai image-to-3D endpoint. |
| `STORAGE_DIR` | No | `storage` | Directory for uploads, GLBs, STLs, and cache. |
| `MAX_UPLOAD_BYTES` | No | `10485760` | Max upload size in bytes (`10 MB`). |

---

## 2. Option A — Quick Tunnel (Expose Local Backend to Vercel)

Use this for fast demos without deploying the backend:

1. **Start the backend locally** (from `backend/`):
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
   ```
2. **Start an HTTPS tunnel** (in a second terminal):
   - **Cloudflare Tunnel (no account needed):**
     ```powershell
     cloudflared tunnel --url http://127.0.0.1:8000
     ```
   - **Or ngrok:**
     ```powershell
     ngrok http 8000
     ```
   Copy the generated `https://...` forwarding URL.
3. **Allow your Vercel origin in `backend/.env`**, then restart uvicorn:
   ```env
   CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,https://your-app.vercel.app
   ```
4. **Configure Vercel:**
   - Add `NEXT_PUBLIC_API_BASE_URL` = the `https://...` tunnel URL.
   - Trigger a **Redeploy** in Vercel so the client bundle picks up the URL.
5. Verify `<tunnel-url>/health` returns HTTP `200`, then open your Vercel `/studio` page.

---

## 3. Option B — Hosted Backend (Docker on Render / Railway / Fly.io / Cloud Run)

`backend/Dockerfile` reads `PORT` automatically (`uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}`).

1. **Create a new Web Service** connected to your GitHub repo (`SanjeevRahulS/T2S`):
   - **Root Directory:** `backend`
   - **Runtime:** Docker (uses `backend/Dockerfile`)
   - **Alternative non-Docker Python host settings:**
     - **Build Command:** `pip install -r requirements.txt`
     - **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path:** `/health`
2. **Set the backend environment variables** in the host dashboard (at minimum: `PROVIDER`, provider credentials like `HF_SPACE_ID`/`HF_TOKEN` or `FAL_KEY`, and `CORS_ORIGINS=https://your-app.vercel.app,http://localhost:3000`).
3. **Deploy the backend** and confirm `https://<your-backend-host>/health` returns `{"status":"ok",...}`.
4. **Update Vercel:**
   - Set `NEXT_PUBLIC_API_BASE_URL=https://<your-backend-host>`.
   - **Redeploy** the Vercel project.
5. Open `https://your-app.vercel.app/studio` — the status indicator should switch to **Backend online**.

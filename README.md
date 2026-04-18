# Trade Opportunities API

FastAPI service that analyzes Indian market sectors and returns a structured
Markdown trade-opportunity report using DuckDuckGo data collection and Gemini AI.

## Assignment Coverage

- FastAPI async API with OpenAPI docs
- Main endpoint: `GET /analyze/{sector}`
- In-memory session tracking and usage metadata
- API key authentication (guest registration + default demo key)
- Rate limiting per API key + session window
- Input validation and allowed-sector whitelist
- DuckDuckGo-based market context gathering with fallback
- Gemini-based structured Markdown report generation
- Error handling for external dependency failures

## Setup

### 1. Create and activate virtual environment

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Linux/macOS:

```bash
python -m venv .venv
source .venv/bin/activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Linux/macOS:

```bash
cp .env.example .env
```

Edit `.env` and set:

```env
GEMINI_API_KEY=your_actual_gemini_api_key
RATE_LIMIT_REQUESTS=10
RATE_WINDOW_SECONDS=60
```

Get Gemini key: https://aistudio.google.com/app/apikey

### 4. Run the server

```powershell
& ".\.venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8001 --reload
```

Swagger UI: http://127.0.0.1:8001/docs

## Usage Flow (Swagger)

1. Call `POST /auth/register` to generate an API key.
2. Click `Authorize` in Swagger and enter `Bearer <api_key>`.
3. Call `GET /analyze/{sector}` with `technology`, `pharmaceuticals`, or any supported sector.

Tip: default testing key is `demo-key-12345`.

## Main Endpoint

### `GET /analyze/{sector}`

Query:
- `force_refresh` (optional bool) to bypass 1-hour cache.

Headers:
- `Authorization: Bearer <api_key>`
- Optional `X-Session-Id: <your-session-id>` for sticky session identity.

Returns:
- `text/markdown` structured report.

## Example Requests

Generate API key:

```bash
curl -X POST http://127.0.0.1:8001/auth/register
```

Analyze sector:

```bash
curl -H "Authorization: Bearer demo-key-12345" \
     "http://127.0.0.1:8001/analyze/technology?force_refresh=true"
```

Save as markdown file:

```bash
curl -H "Authorization: Bearer demo-key-12345" \
     "http://127.0.0.1:8001/analyze/pharmaceuticals" > pharmaceuticals_report.md
```

## Additional Endpoints

- `GET /` - Redirects to custom docs UI
- `GET /health` - Service health timestamp
- `POST /auth/register` - Issue guest API key
- `GET /sectors` - List supported sectors
- `GET /cache/status` - Cache metadata (requires auth)
- `GET /session/me` - Current session usage metadata

## Security and Reliability Notes

- Auth required for analysis endpoint.
- Rate limit uses rolling window (`RATE_LIMIT_REQUESTS` / `RATE_WINDOW_SECONDS`).
- Sector input is regex-validated and whitelist-validated.
- If `GEMINI_API_KEY` is missing, `/analyze` returns `503` with a clear message.
- If Gemini request fails upstream, endpoint returns `502` with details.

## Project Files

- `main.py` - API routes, auth, rate limiting, session tracking, analysis orchestration
- `config.py` - environment-backed settings
- `requirements.txt` - Python dependencies
- `.env.example` - template environment values

## Deploy on Vercel

This project is configured for Vercel with `vercel.json`.

### 1. Push code to GitHub

Commit and push this folder to a GitHub repository.

### 2. Import project in Vercel

1. Go to Vercel dashboard.
2. Click **Add New Project**.
3. Import your GitHub repository.

### 3. Configure environment variables in Vercel

In **Project Settings -> Environment Variables**, add:

- `GEMINI_API_KEY`
- `RATE_LIMIT_REQUESTS` (optional, default `10`)
- `RATE_WINDOW_SECONDS` (optional, default `60`)

### 4. Deploy

Click **Deploy**.

Vercel will use:

- `main.py` as the Python serverless entrypoint
- `ui/docs.html` for the custom docs page
- `requirements.txt` for dependencies

### 5. Test after deploy

- `GET /health`
- `GET /docs`
- `POST /auth/register`
- `GET /analyze/technology` with `Authorization: Bearer <key>`

## Notes for Vercel Runtime

- Storage is in-memory, so cache/session/API keys reset on cold starts and across instances.
- For production persistence, you would need external storage (Redis/DB), but current assignment explicitly uses in-memory storage.

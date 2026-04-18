"""Trade Opportunities API service."""

import logging
from pathlib import Path
import re
import secrets
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

import google.generativeai as genai
import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from config import settings

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Trade Opportunities API",
    description="Analyzes Indian market sectors and returns structured trade opportunity reports.",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# ── In-memory stores ──────────────────────────────────────────────────────────
# Valid API keys  { key: { "created_at": datetime, "owner": str } }
API_KEYS: dict[str, dict] = {}

# Rate limiting   { key: [timestamp, ...] }
REQUEST_LOG: dict[str, list] = defaultdict(list)

# Session tracking { session_id: {"created_at": dt, "last_seen": dt, "request_count": int} }
SESSIONS: dict[str, dict] = {}

# Session cache   { "sector_key": { "report": str, "cached_at": datetime } }
REPORT_CACHE: dict[str, dict] = {}

# ── Bootstrap a default API key ───────────────────────────────────────────────
_DEFAULT_KEY = "demo-key-12345"
API_KEYS[_DEFAULT_KEY] = {"created_at": datetime.utcnow(), "owner": "demo-user"}
logger.info("Default API key registered: %s", _DEFAULT_KEY)

# ── Gemini setup ──────────────────────────────────────────────────────────────
genai.configure(api_key=settings.GEMINI_API_KEY)
gemini_model = genai.GenerativeModel("gemini-1.5-flash")

# ── Security ──────────────────────────────────────────────────────────────────
security = HTTPBearer()

ALLOWED_SECTORS = {
    "pharmaceuticals", "technology", "agriculture", "textiles",
    "automotive", "energy", "finance", "manufacturing", "real estate",
    "education", "healthcare", "chemicals", "steel", "it", "fmcg",
}


class HealthResponse(BaseModel):
    status: str
    message: str | None = None
    timestamp: str | None = None


class RegisterResponse(BaseModel):
    api_key: str
    message: str


class SectorsResponse(BaseModel):
    sectors: list[str]


def is_gemini_key_configured() -> bool:
    key = settings.GEMINI_API_KEY.strip()
    return bool(key and key != "YOUR_GEMINI_API_KEY_HERE")


DOCS_UI_PATH = Path(__file__).resolve().parent / "ui" / "docs.html"


@app.get("/docs", include_in_schema=False)
async def custom_docs() -> HTMLResponse:
    try:
        docs_html = DOCS_UI_PATH.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail="UI file not found: ui/docs.html") from exc
    return HTMLResponse(docs_html)

@app.middleware("http")
async def session_middleware(request: Request, call_next):
    session_id = request.headers.get("X-Session-Id") or secrets.token_hex(16)
    now = datetime.utcnow()
    current = SESSIONS.get(session_id)
    if current is None:
        SESSIONS[session_id] = {
            "created_at": now,
            "last_seen": now,
            "request_count": 1,
        }
    else:
        current["last_seen"] = now
        current["request_count"] += 1

    request.state.session_id = session_id
    response = await call_next(request)
    response.headers["X-Session-Id"] = session_id
    return response

def validate_api_key(credentials: HTTPAuthorizationCredentials = Depends(security)) -> str:
    token = credentials.credentials
    if token not in API_KEYS:
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")
    return token


def rate_limit(request: Request, api_key: str = Depends(validate_api_key)) -> str:
    now = time.time()
    window_start = now - settings.RATE_WINDOW_SECONDS
    rate_key = f"{api_key}:{request.state.session_id}"
    timestamps = REQUEST_LOG[rate_key]
    # Drop old timestamps
    REQUEST_LOG[rate_key] = [t for t in timestamps if t > window_start]
    if len(REQUEST_LOG[rate_key]) >= settings.RATE_LIMIT_REQUESTS:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded. Max {settings.RATE_LIMIT_REQUESTS} requests per "
            f"{settings.RATE_WINDOW_SECONDS}s per API key + session.",
        )
    REQUEST_LOG[rate_key].append(now)
    return api_key


# ── Data collection via DuckDuckGo ────────────────────────────────────────────
class MarketDataCollector:
    """Collects recent sector market context from DuckDuckGo."""

    SEARCH_URL = "https://html.duckduckgo.com/html/"

    @staticmethod
    async def collect(sector: str) -> str:
        query = f"{sector} India trade market opportunities 2024 2025"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml",
        }
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.post(MarketDataCollector.SEARCH_URL, data={"q": query}, headers=headers)
                resp.raise_for_status()
                text = resp.text

            snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', text, re.DOTALL)
            titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', text, re.DOTALL)

            def strip_tags(value: str) -> str:
                return re.sub(r"<[^>]+>", "", value).strip()

            results = []
            for title, snippet in zip(titles[:8], snippets[:8]):
                clean_title, clean_snippet = strip_tags(title), strip_tags(snippet)
                if clean_title or clean_snippet:
                    results.append(f"- {clean_title}: {clean_snippet}")

            if results:
                logger.info("DuckDuckGo returned %d results for '%s'", len(results), sector)
                return "\n".join(results)

        except Exception as exc:
            logger.warning("DuckDuckGo search failed (%s); using fallback data.", exc)

        return (
            f"The {sector} sector in India is a significant contributor to GDP. "
            "India has growing export markets, government PLI schemes, and increasing FDI. "
            "Key trade partners include the USA, UAE, UK, and ASEAN nations."
        )


# ── AI analysis via Gemini ────────────────────────────────────────────────────
class GeminiAnalyzer:
    """Generates the final markdown report using Gemini."""

    @staticmethod
    async def analyze(sector: str, market_data: str) -> str:
        prompt = f"""
You are a senior trade analyst specializing in Indian markets.

Based on the following market data for the **{sector.upper()}** sector in India, 
write a detailed, structured trade opportunities report in Markdown format.

MARKET DATA:
{market_data}

---

Generate a report with EXACTLY this structure:

# Trade Opportunities Report: {sector.title()} Sector – India
*Generated on: {datetime.utcnow().strftime("%B %d, %Y")}*

## Executive Summary
(2-3 sentence overview)

## Current Market Overview
(Key stats, market size, recent trends)

## Top Trade Opportunities
(List 3-5 specific, actionable opportunities with brief explanations)

## Key Export Markets
(Top countries and why they matter for this sector)

## Import Dependencies & Gaps
(What India imports and potential for import substitution)

## Government Initiatives & Policies
(Relevant PLI schemes, trade agreements, budget allocations)

## Risks & Challenges
(3-4 bullet points on risks)

## Recommendations for Traders & Investors
(3-5 practical recommendations)

## Conclusion
(1 paragraph wrap-up)

---
*Disclaimer: This report is AI-generated and for informational purposes only.*
"""
        response = gemini_model.generate_content(prompt)
        if not response.text:
            raise RuntimeError("Gemini returned an empty response.")
        return response.text


def build_fallback_report(sector: str, market_data: str, reason: str) -> str:
    generated_on = datetime.utcnow().strftime("%B %d, %Y")
    truncated_data = market_data[:2000]
    return f"""# Trade Opportunities Report: {sector.title()} Sector - India
*Generated on: {generated_on}*

## Executive Summary
The {sector} sector shows active trade potential in India based on current web signals and recurring market trends. This fallback report is generated because live AI analysis was temporarily unavailable.

## Current Market Overview
Available market context indicates continued growth momentum supported by policy initiatives, export demand, and private investment.

## Top Trade Opportunities
- Expand export-focused product lines for high-demand international markets.
- Build partnerships with local distributors and logistics providers.
- Invest in quality and compliance to unlock premium export segments.
- Explore import-substitution opportunities in critical supply gaps.

## Key Export Markets
USA, UAE, UK, and ASEAN countries remain relevant destinations for Indian sector exports, depending on product category and regulatory fit.

## Import Dependencies & Gaps
Key opportunities exist where domestic production can replace imported components or finished goods.

## Government Initiatives & Policies
Production-linked incentives (PLI), trade facilitation initiatives, and export promotion programs may improve sector competitiveness.

## Risks & Challenges
- Input cost volatility and global demand swings.
- Regulatory and compliance changes across export markets.
- Supply chain and logistics disruptions.
- Competitive pressure from other manufacturing hubs.

## Recommendations for Traders & Investors
- Prioritize markets with stable demand and favorable trade conditions.
- Build diversified supplier and buyer networks.
- Monitor policy and tariff updates monthly.
- Combine market intelligence with on-ground partner validation.

## Conclusion
The {sector} sector presents practical near-term trade opportunities. Validate assumptions using fresh primary market checks before capital deployment.

---
### Source Notes (DuckDuckGo)
{truncated_data}

---
*Disclaimer: This is a fallback, template-driven report generated when AI analysis is unavailable ({reason}).*
"""


# ── Routes ────────────────────────────────────────────────────────────────────
@app.get("/", tags=["Health"], response_model=HealthResponse)
async def root():
    return {"status": "ok", "message": "Trade Opportunities API is running."}


@app.get("/health", tags=["Health"], response_model=HealthResponse)
async def health():
    return {"status": "healthy", "timestamp": datetime.utcnow().isoformat()}


@app.post("/auth/register", tags=["Auth"], response_model=RegisterResponse)
async def register():
    """Generate a new API key (guest registration)."""
    new_key = f"key-{uuid.uuid4().hex[:20]}"
    API_KEYS[new_key] = {"created_at": datetime.utcnow(), "owner": "guest"}
    return {"api_key": new_key, "message": "Use this key in the Authorization: Bearer <key> header."}


@app.get(
    "/analyze/{sector}",
    tags=["Analysis"],
    response_class=PlainTextResponse,
    summary="Analyze trade opportunities for a sector",
    responses={
        200: {"description": "Markdown report"},
        400: {"description": "Invalid sector"},
        401: {"description": "Unauthorized"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def analyze_sector(
    sector: str,
    api_key: str = Depends(rate_limit),
    force_refresh: bool = False,
):
    """
    Returns a structured Markdown trade-opportunity report for the given Indian market sector.

    - **sector**: e.g. `pharmaceuticals`, `technology`, `agriculture`
    - **force_refresh**: set `true` to bypass the 1-hour cache
    """
    sector = sector.lower().strip()

    # Input validation
    if not re.match(r"^[a-z\s]{2,50}$", sector):
        raise HTTPException(status_code=400, detail="Sector name must be 2–50 alphabetic characters.")
    if sector not in ALLOWED_SECTORS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown sector '{sector}'. Allowed: {sorted(ALLOWED_SECTORS)}",
        )

    cache_key = sector

    # Cache check
    if not force_refresh and cache_key in REPORT_CACHE:
        cached = REPORT_CACHE[cache_key]
        age = datetime.utcnow() - cached["cached_at"]
        if age < timedelta(hours=1):
            logger.info("Cache hit for sector '%s'", sector)
            return PlainTextResponse(cached["report"], media_type="text/markdown")

    logger.info("Generating fresh report for sector '%s' (requested by key %s)", sector, api_key[:8])

    # Step 1 – Collect data
    market_data = await MarketDataCollector.collect(sector)

    # Step 2 – AI analysis
    if is_gemini_key_configured():
        try:
            report = await GeminiAnalyzer.analyze(sector, market_data)
        except Exception as exc:
            logger.error("Gemini API error, falling back to template report: %s", exc)
            report = build_fallback_report(sector, market_data, f"Gemini error: {exc}")
    else:
        logger.warning("Gemini key not configured; returning fallback report.")
        report = build_fallback_report(sector, market_data, "missing GEMINI_API_KEY")

    # Step 3 – Cache result
    REPORT_CACHE[cache_key] = {"report": report, "cached_at": datetime.utcnow()}

    return PlainTextResponse(report, media_type="text/markdown")


@app.get("/sectors", tags=["Meta"], response_model=SectorsResponse)
async def list_sectors():
    """List all supported sectors."""
    return {"sectors": sorted(ALLOWED_SECTORS)}


@app.get("/cache/status", tags=["Meta"])
async def cache_status(api_key: str = Depends(validate_api_key)):
    """View cached sectors and their age."""
    now = datetime.utcnow()
    return {
        sector: {
            "cached_at": data["cached_at"].isoformat(),
            "age_minutes": round((now - data["cached_at"]).seconds / 60, 1),
        }
        for sector, data in REPORT_CACHE.items()
    }


@app.get("/session/me", tags=["Meta"])
async def session_status(request: Request):
    """Inspect current session usage metadata."""
    return {
        "session_id": request.state.session_id,
        "session": SESSIONS.get(request.state.session_id),
    }
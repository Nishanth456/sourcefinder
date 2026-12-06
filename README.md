# Reality Check Engine

Trace any claim through the web back to the earliest verifiable source found, inspect exact verbatim quotes, and flag what changed, rounded, or was misquoted along the way.

Built with **Google Gemini Agent Development Kit (ADK)** for agent orchestration/reasoning and **TinyFish MCP** (`@tiny-fish/mcp` using `search`, `fetch_content`, and optional `run_deep_research_async` / `get_deep_research`) for live web research, paired with **deterministic Python verification** and a **FastAPI + React/TypeScript** UI.

## Best Run Showcase

- **Submitted Claim:** `The S&P 500 crossed 7,000 for the first time in history in April 2026`
- **Verdict:** **Exact claim not confirmed — Best finding:** S&P 500 first crossed 7,000 **intraday** on **January 28, 2026**, and recorded its first **closing** milestone above 7,000 on **April 16, 2026** (`6` dated verified sources, `26` deterministic checks, `5` TinyFish MCP calls).
- **Artifacts:** [trail.json](trail.json) · [trail.html](trail.html)

![Reality Check Engine Screenshot](docs/screenshot.png)

## Project Layout

```text
.
├── src/reality_check/
│   ├── agents/         # Gemini ADK ClaimDecomposeAndPlan, EvidenceExtractor, VerdictAgent
│   ├── api/            # FastAPI routes + SSE event stream
│   ├── mcp/            # TinyFish @tiny-fish/mcp proxy manager & McpToolset adapter
│   ├── models/         # Pydantic domain & API schemas
│   ├── research/       # End-to-end async ResearchPipeline
│   ├── storage/        # SQLite repository (runs, SSE events, raw_pages)
│   ├── verification/   # Deterministic quote, URL, date, and hyperlink checks
│   ├── settings.py     # Environment config & secret redaction
│   └── main.py         # FastAPI app & static frontend mount
├── frontend/           # Vite + React + TypeScript UI
├── tests/              # Deterministic verifier & API contract tests
├── docs/               # Problem statement, implementation plan, screenshot
├── trail.json          # Full structured output from the best run
└── trail.html          # Self-contained HTML trail report from the best run
```

## How to Run Locally

Prerequisites: **Python 3.11+**, **Node.js 22+** (for `@tiny-fish/mcp` and frontend build).

1. **Create virtual environment & install Python dependencies:**
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Configure environment variables (do not commit `.env`):**
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` and set your keys:
   - `GOOGLE_API_KEY=` *(Google AI Studio key)*
   - `GEMINI_MODEL=gemini-3.8-flash`
   - `TINYFISH_API_KEY=` *(TinyFish API key)*

3. **Build the React frontend:**
   ```powershell
   cd frontend
   npm install
   npm run build
   cd ..
   ```

4. **Start the server:**
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn --app-dir src reality_check.main:app --host 127.0.0.1 --port 8000
   ```
   Open `http://127.0.0.1:8000` in your browser, paste a claim, choose **Fast (TinySearch + TinyFetch)** or **Deep (TinyResearch + TinyFetch)**, and click **Trace this claim**.

5. **Run unit & API tests:**
   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

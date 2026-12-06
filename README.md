# Reality Check Engine

Trace a claim through the articles that repeated it and inspect the wording back to the earliest supported source. The product records exact quotes, publisher/date/link metadata, citation paths, verification results, and labels for wording changes.

The project uses **Google Gemini Agent Development Kit (ADK)** for agent orchestration and model reasoning, and the connected **TinyFish plugin** for web search and page retrieval. See [docs/problem-statement.md](docs/problem-statement.md) for the responsibilities, evidence rules, example input/output, and first milestone.

## Project layout

```text
.
├── .env.example
├── .gitignore
├── docs/
│   ├── problem-statement.md
│   └── references/
│       ├── pipeline-steps.jpeg
│       └── problem-statement.jpeg
├── requirements.txt
├── src/
│   └── reality_check/
├── data/       # Local research data; do not commit private run data
└── outputs/    # Local generated results
```

See [docs/problem-statement.md](docs/problem-statement.md) for the full goal, evidence model, six-stage pipeline, constraints, and first milestone.

## Local setup

Python 3.11 or newer is recommended for the current project setup.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Add a Google AI Studio API key to `.env` as `GOOGLE_API_KEY`. Do not commit `.env`. TinyFish is already connected as a plugin in the working environment; the application still needs an explicit, verified integration path from its ADK agent runtime to the TinyFish tools.

## Current status

This repository currently contains the project brief and initial Python environment scaffold. The application pipeline has not been implemented yet.

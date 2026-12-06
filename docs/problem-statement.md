# Reality Check Engine — Problem Statement

## 1. Product in one sentence

**Paste a claim and get an evidence-backed timeline showing where its wording came from, how it spread, and what changed along the way.**

The product should identify the earliest verifiable source it can support, the people or organizations that published it, and later articles that repeat or adapt it. It must show evidence and uncertainty, rather than returning a bare true/false answer or presenting an unverified guess as the original source.

## 2. The problem to solve

Claims are repeated across articles, reports, and posts. The first-hand evidence can become difficult to find as the claim is retold. Wording may be shortened, rounded, broadened, taken out of context, or attributed to the wrong source. A reader currently has to search manually, open many pages, follow citations, compare dates, and decide whether each page really supports the next.

The Reality Check Engine should make that investigation visible and repeatable. For each source it finds, it should show the article's author when available, publisher, date, direct URL, exact relevant wording, and its relationship to earlier evidence. When a source chain cannot be established, it should show the gap and explain what it checked.

## 3. Required technology and operating rules

- **TinyFish is required for web research.** The TinyFish plugin is already connected for this project. Use it to search the public web and fetch/read pages. Do not silently replace its research work with another web-search provider.
- **Google Gemini Agent Development Kit (ADK) is required for agent orchestration and model reasoning.** Use Gemini ADK agents for claim decomposition, research planning/synthesis, and evidence-based wording comparisons.
- TinyFish and Gemini ADK have different jobs: TinyFish supplies web search/page retrieval; Gemini ADK coordinates reasoning over the collected evidence. The application may use ordinary deterministic code for data validation, quote checks, date parsing, ordering, and API/UI plumbing.
- Do not add a second agent framework or a second model provider. Use Gemini through ADK for all LLM reasoning.
- Connect the runtime to TinyFish through the supported plugin/MCP tool interface. Keep this boundary explicit and auditable; do not claim that TinyFish is callable from the Python runtime until the integration is actually implemented and verified.
- Do not invent URLs, authors, dates, quotes, citations, or source relationships. Keep unknown fields unknown and distinguish a search result from a verified page.
- “No original source found” means this run did not establish one. It does not prove that an original source does not exist.
- Preserve the user's submitted wording. A spelling normalization may be used as an additional search query, but it must not overwrite the original input.

## 4. Input and expected output

### Input

The first version accepts one free-form text claim. The user may optionally provide a region, language, date range, or context, but those are not required for the first milestone.

Example input:

> Banglore is the next silicon valley

Preserve that exact string as `original_claim`. The research planner may generate search variants such as “Bangalore is the next Silicon Valley” and “Bengaluru next Silicon Valley”; record these as `search_queries` and never present them as the user's original wording.

### Output

Return a structured research result that can drive both a result summary and a source timeline. It should include:

- the original claim and any generated checkable statements;
- a concise outcome summary and confidence/limitations;
- the earliest source identified, if any, including author, publisher, date, exact quote, URL, and why it qualifies as earliest/primary;
- a chronologically ordered set of later articles that repeat, cite, or adapt the claim;
- each source's exact relevant wording and its relationship to the preceding source;
- TinyFish research activity that can be shown to the user (searches run, pages fetched, and outcomes/errors, to the extent the plugin/runtime exposes them);
- verification status and unresolved gaps.

Do not imply that the earliest page discovered is the first time anyone ever wrote the claim. Use language such as **“earliest source found in this search”** unless independent evidence supports a stronger statement. Publication dates can be missing or updated; show date precision and uncertainty, and order by verified publication date when possible. If dates are equal or unknown, show the ordering basis or group the records without claiming a strict sequence.

## 5. Example experience (illustrative, not research findings)

**User enters:** `Banglore is the next silicon valley`

**The app should show something like this after a real TinyFish run:**

### Claim summary

> We found a set of articles using similar “Bangalore/Bengaluru as the next Silicon Valley” wording. The earliest source we could verify in this run is shown below. This does not establish that it was the first person ever to use the phrase.

The text above is a UI template only. The actual app must fill it from run evidence and must not claim an outcome before research has completed.

### Research activity

Show a compact, user-readable activity panel, for example:

1. **Prepared searches:** Exact phrase; spelling/region variants; claim plus likely source terms.
2. **Searched with TinyFish:** Show the actual query and number of relevant results returned when available.
3. **Opened candidate pages:** Show page title/domain and whether retrieval succeeded.
4. **Followed citations:** Show which article linked to or named which earlier source.
5. **Checked evidence:** Show quote, URL, date, and citation checks with pass/fail/unknown states.
6. **Built timeline:** Explain the ordering basis and identify any missing links.

Only display activity actually reported by TinyFish or recorded by the application. Do not fabricate a detailed tool trace if the integration only returns a final result; in that case show the available research summary and label its level of detail.

### Source timeline

| Order | Source | Published | Exact wording | Relationship/evidence |
| --- | --- | --- | --- | --- |
| Earliest verified in this run | Author — Publisher | Verified date or “date not found” | Verbatim quote from page | Why this is treated as the earliest supported source; link to page |
| Later article | Author — Publisher | Verified date | Verbatim quote from page | Cites, repeats, paraphrases, or attribution unclear; link to prior source if evidence supports it |
| Later article | Author — Publisher | Verified date | Verbatim quote from page | Wording label and evidence for the label |

If no original/primary source is verified, show **“No original source found in this run”**, followed by the earliest relevant article discovered and the research limitation. Do not fill the table with made-up example publishers, authors, dates, or quotations.

## 6. User journey

1. User submits a claim.
2. The app stores the exact input and starts a research run.
3. A Gemini ADK agent decomposes the claim into checkable statements and proposes search variants.
4. The research agent calls TinyFish to search and fetch candidate pages. It records exact wording, authorship, publisher, dates, URLs, and explicit citations where available.
5. The trace stage follows citations backward and searches for the identified earlier source. It distinguishes primary evidence from news coverage and commentary.
6. Deterministic application code checks fetched page content, quote presence, URL status, dates, and citation edges. Failures remain visible.
7. A Gemini ADK agent compares verified wording and proposes a supported relationship label with source references and rationale.
8. The frontend shows the outcome, TinyFish activity available for the run, and a source timeline from earliest supported evidence to later articles.

## 7. Pipeline responsibilities

### Stage 1 — Split the claim

Gemini ADK turns the claim into atomic, independently checkable statements. Keep the original claim unchanged. Preserve spelling variants as separate search queries, not as edits to user data.

### Stage 2 — Build the evidence ledger

Gemini ADK plans the research and uses TinyFish to search and retrieve pages. Create one ledger record per distinct source. Record exact quotes and metadata from fetched content; mark fields that cannot be verified as unknown. Deduplicate URLs while retaining distinct pages/editions when relevant.

### Stage 3 — Trace citations and chronology

Follow explicit references and links from later pages toward earlier sources. Search TinyFish for named studies, reports, data, or phrases when the citation path is incomplete. Prefer primary evidence when it directly supports the claim. Determine the earliest supported source found, not simply the oldest search result. Record why each edge exists: explicit citation, direct hyperlink, matching quote, or inference needing review.

### Stage 4 — Verify deterministically

Ordinary application code checks that a fetched page contains the quote (with narrowly defined whitespace/Unicode normalization), that URLs and dates are usable, and that timeline edges are plausible. Do not use an LLM to assert a quote exists when a deterministic check can compare the text. Preserve failed and uncertain checks.

### Stage 5 — Classify wording changes

Gemini ADK compares the verified text and assigns a label only when the evidence supports it. Every label needs a rationale and references to the exact source records. Otherwise return “unresolved” or “no original source found.”

### Stage 6 — Present and observe

Show a chronological source timeline with author, publisher, date, quote, link, relationship label, and evidence path. Show the available TinyFish activity as a clear research log. Record Gemini ADK model/agent and tool calls for debugging/observability where available; avoid logging secrets and unnecessary personal data. Langfuse is optional unless separately approved as an implementation dependency.

## 8. Evidence data model

Each source record should support these fields:

| Field | Meaning |
| --- | --- |
| `source_id` | Stable ID within a research run |
| `title` | Page title, if retrieved |
| `author` | Named author(s), or unknown |
| `publisher` | Publication or organization |
| `published_at` | Publication date and precision; unknown if unavailable |
| `url` | Direct page URL |
| `exact_quote` | Verbatim passage relevant to the claim |
| `claim_statement_id` | Checkable statement this page relates to |
| `source_type` | Primary evidence, reporting, commentary, or unknown |
| `cites_source_id` / `cited_url` | Source explicitly attributed or linked by this page |
| `relationship_basis` | Citation, hyperlink, wording match, or qualified inference |
| `verification_status` | Quote/page/date/citation checks: pass, fail, or unknown |
| `relationship_label` | Rounded, changed, misquoted, repeated, or unresolved |
| `reasoning_note` | Short explanation tied to evidence |

A run should also retain `original_claim`, `search_queries`, TinyFish activity/results available from the integration, decomposed statements, source records, verification checks, and final summary. Separate tool observations from Gemini-generated synthesis.

## 9. Relationship labels

- **Rounded:** A number or precision was simplified while the underlying meaning is supported; state exactly what was rounded.
- **Changed:** Scope, meaning, or wording materially shifted from the cited evidence.
- **Misquoted:** A page attributes wording to a source that does not say that, or the quote fails verification.
- **Repeated:** Substantially the same claim appears again with a supported attribution or source connection.
- **No original source found:** No verifiable original/primary source was established during this run. This is a run outcome, not a claim of nonexistence.
- **Unresolved:** Available evidence is insufficient to determine the relationship.

The initial visual can emphasize rounded, changed, misquoted, and no original source found, as in the reference image. “Repeated” and “unresolved” are useful internal/output states so the timeline does not mislabel every unaltered article or force unsupported conclusions.

## 10. Functional requirements

- Accept one free-form claim and preserve it exactly.
- Generate and record claim breakdowns and search variants.
- Use TinyFish for web search and page fetching.
- Use Gemini ADK for agent orchestration and model reasoning.
- Capture publisher, author, date, URL, exact quote, and citation attribution for every displayed source where available.
- Follow source references backward and identify the earliest verifiable source found, with a stated basis.
- Verify key evidence in deterministic code and expose failed/unknown checks.
- Show later articles in date order when dates are verified; explain or avoid strict ordering when dates are missing/ambiguous.
- Show the TinyFish research steps/results that the integration exposes, without inventing hidden activity.
- Show a cited explanation and calibrated outcome, including when no original source is found.

## 11. Quality and safety requirements

- **Traceability:** Every conclusion links to one or more source records and exact evidence.
- **Quote fidelity:** Quotes are taken from fetched pages and kept separate from summaries.
- **Chronology:** Never guess dates or mistake page update dates for original publication dates without disclosure.
- **Source provenance:** Distinguish primary evidence, reporting, commentary, and unattributed repetition.
- **Calibration:** “Earliest found” is not “first ever”; “not found” is not “does not exist.”
- **Reproducibility:** Store the inputs, research activity available, ledger, checks, and final result for a run.
- **Failure tolerance:** Search limits, blocked pages, paywalls, missing dates, and broken citations appear as gaps.
- **Privacy/security:** Keep API credentials in environment variables, never commit `.env`, and avoid exposing secrets in logs.

## 12. First implementation milestone

Build a single-claim prototype that returns structured JSON before polishing the interface:

1. Claim input and exact input preservation.
2. Gemini ADK claim-splitting and query-planning agent.
3. Working integration from the ADK agent to the connected TinyFish plugin for search and page fetch.
4. Evidence ledger and source/citation graph.
5. Deterministic quote, URL, and date checks.
6. Evidence-linked verdict and explicit missing-source outcome.
7. Minimal frontend with claim summary, available TinyFish activity, and chronological source cards/timeline.

Use “Banglore is the next silicon valley” as an end-to-end example query. The implementation must perform a live research run before stating any real source, author, date, wording, or copying relationship for this claim.

## 13. Out of scope / decisions to make later

- Multi-claim batch research and scheduled monitoring.
- Definitive proof of the first-ever use of a phrase across the entire web.
- Guaranteed access to paywalled, deleted, or non-indexed pages.
- User accounts, sharing, exports, and long-term retention policies.
- Final deployment target, UI framework, language/region coverage, and performance/cost targets.
- Citation semantics for cases where articles syndicate, republish, or update old pages.

## 14. Success criteria

For a submitted claim, the prototype returns an inspectable result with: (a) the preserved input and checkable statements, (b) a TinyFish-backed evidence ledger with quotes and links, (c) an earliest source found or an explicit gap, (d) later sources ordered by verified date where possible, (e) deterministic verification results, (f) evidence-backed wording labels, and (g) a frontend view of the research activity available from TinyFish and the source timeline.

## Reference material

- [Problem statement image](references/problem-statement.jpeg)
- [Six-step pipeline image](references/pipeline-steps.jpeg)

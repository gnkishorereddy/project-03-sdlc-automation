# AI-Powered SDLC Automation System (Module 18)

## Reviewed execution quick start

This repository is a local, classroom-friendly requirements-first SDLC workbench. It does not
require PostgreSQL, Redis, Celery, a cloud vector database or container orchestration for the
normal workflow.

### 1. Install and configure

Windows PowerShell:

```powershell
cd C:\Users\Sunny\project-03-sdlc-automation
uv venv --python 3.11
uv pip install --python .venv\Scripts\python.exe --torch-backend cpu -r requirements.txt
Copy-Item .env.example .env
```

Keep only `LLM_PROVIDER` and provider/integration credentials in `.env`.
Edit `sdlc/config.py` for model names, storage, embeddings, retrieval, OCR,
timeouts and integration targets. Restart the API after changing settings.
The mock provider works without an LLM key. Local MiniLM embeddings download public weights
on the first operation that needs embeddings, such as document indexing or vector search.
The server and health endpoint can start without loading the model weights. The loaded
model is shared across workspaces in the same server process.

Build React from the repository root before starting the API (also after UI changes).

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

### Storage and upgrade

Accounts and original uploads live in `data/`. Generated workflows, code, exports
and retrieval workspaces live in `output/`. To organize an existing checkout, stop
the API and run `.venv\Scripts\python.exe cli.py organize-storage`. If upgrading from the
oldest layout with the entire workspace under `data/`, run `cli.py migrate-output` first.
The migration keeps project and run IDs, source versions, and approval history. It refuses
to overwrite existing files. When `DATA_DIR` points to a custom output root, original inputs
and accounts live in its `data/` subdirectory. This keeps the Docker named volume intact.

Chroma stores its SQLite catalog and vector segment files on disk in `index/chroma/`
inside each workspace. The first open migrates a prior index snapshot to Chroma without
requiring document uploads. Accounts use SQLite. Approvals and workflow snapshots use JSON.
[Chroma storage layout](https://cookbook.chromadb.dev/core/storage-layout/)

### 2. Run the API and workbench

```powershell
.venv\Scripts\python.exe -m uvicorn sdlc.api:app --host 127.0.0.1 --port 8000
```

Open:

- API documentation: http://127.0.0.1:8000/docs
- React workbench: http://127.0.0.1:8000/
- React workbench alias: http://127.0.0.1:8000/workbench/

### Classroom sign-in

Create your account in the React workbench. No login settings are needed in `.env`.
Mock mode works offline with cached embeddings. For live generation set `LLM_PROVIDER=anthropic`
with `ANTHROPIC_API_KEY`, or `LLM_PROVIDER=openai` with `OPENAI_API_KEY`. Both LangChain provider
integrations are installed by `requirements.txt`. For an existing checkout, rerun the install
command and restart the API. Existing projects and retrieval snapshots can be reused.
Keep the server on localhost and change the public defaults before sharing access.

Choose **Sign up** to create an account and sign in immediately.
Use 3–32 letters, digits, dots, underscores or hyphens for the username and an
8–128 character password. Confirm the password in the UI. The API accepts
`POST /auth/signup` with `username` and `password` and returns a bearer token.
Registration is open to anyone who can reach the API, including access to all shared projects.

The first successful signup creates `data/users.sqlite3` in the default local layout.
The `users` table stores usernames, a random salt per account and PBKDF2-HMAC-SHA256
password hashes (600,000 iterations). The first login or signup after an upgrade imports
existing `users.json` accounts and removes the legacy file after the SQLite transaction commits.
Keep .env and user files private. All signed-in users share projects and permissions.
The CLI operates directly on local files and relies on OS access controls.

For API exercises, send JSON to `POST /auth/login` with `username` and `password`.
Copy the returned `access_token` into Swagger's **Authorize** dialog or send
`Authorization: Bearer <access_token>` with requests. Try `GET /auth/me`, then
`GET /projects`, then `POST /auth/logout`. Reusing that token returns HTTP 401.
Health, documentation, login and frontend assets remain public.

React keeps its JWT in tab session storage and checks the current user on reload.
Sessions expire after eight hours. The signing key and logout revocations live in the
local account SQLite database, so restarting the API preserves active sessions.
Upgrading from the older in-memory key requires one fresh sign-in.

### Greenfield delivery and incidents

1. Upload a BRD or PRD and extract the requirements. Approve the linked requirements, then
   create and approve the story or task you want to develop. Other requirements can stay in draft.
2. In **Delivery**, generate **Technical design** from a full-document extraction. Leave
   the Requirements query blank for the BRD/PRD selection you want to design. The technical design
   covers interfaces, data and storage, business rules, errors and operations, and a verification plan.
   Design generation can start before requirements or stories are approved. Every extracted requirement
   maps to an implementation approach and files in the Python plan,
   including requirements without a story. Expand each architecture, workflow or additional design
   diagram to preview it and select **Download PNG**. Mock mode provides simulated diagrams and a
   simulated design. Regenerate older designs to produce structured details and diagrams.
3. Approve the shared design once. Choose an approved story or task and optionally record its assignee.
   The picker shows whether development is pending, awaiting approval, approved, or rejected.
   Generate **Development** for the selected item. The Developer Agent uses the linked requirements,
   applicable files from the shared design, and the story's acceptance criteria or the task's description.
   The supported
   structure is Python 3.11, standard-library code, an `app.py` entry point with `main()`
   and a `raise SystemExit(main())` guard, and up to seven
   optional flat modules named in the approved plan. Edit, reject or regenerate files before approving.
   Preview source and new-file diffs in Delivery. The run stores each story's stages and code in
   `delivery.stories/` and `code/stories/<story-id>/`, and each task's in `delivery.tasks/` and `code/tasks/<task-id>/`.
   Expand **Project code** in Delivery to browse source and test files by story or task.
   Files with the same name stay with their respective work item and can be integrated through GitHub review.
   Use the ZIP download to get the selected item's source and generated tests.
   To work on your own copy, extract the ZIP into a separate folder.
4. Generate and approve **Code review**. With a live provider the review checks the generated
   application against the approved architecture, requirements and criteria.
5. Generate **Test automation**, inspect the unittest scripts and traceability, and run the tests.
   Task test scripts trace directly to the task's linked requirements.
   Successful execution and human approval are both required. Editing, regenerating or rejecting
   an earlier stage invalidates later stages for that work item. Changing the shared design invalidates
   dependent work. Approving another item preserves the existing items' stages.
   If the tests fail, inspect the logs. Regenerate tests to include the previous failure in the
   agent's context, or revise Development if the application needs a fix.
6. Choose **Mock** or **Real GitHub**, then create a draft PR for the selected story or task. The team can
   review and integrate the bundles separately. Mock mode persists branches,
   commits and draft PR records with simulated checks under the project's `github/` directory.
   Real mode uses the existing GitHub REST integration and uploads reviewed files into
   `generated/<bundle-id>/`. Identical files for the same story reuse their publication in the same
   destination. Both modes create draft PRs. Merging is a separate action outside this app.

Mock generation and mock GitHub work without API credentials. Mock generation creates a clearly
labeled simulation that displays the uploaded BRD's approved requirement records. Its smoke tests
demonstrate the workflow and traceability. Use OpenAI or Anthropic to generate domain behavior.
Older sample-based delivery stages are archived when first opened. Regenerate Technical design
from the full requirement extraction to continue the greenfield workflow.
For real GitHub set `GITHUB_REPOSITORY` (owner/repo) and `GITHUB_BASE_BRANCH` in `sdlc/config.py`.
Set `GITHUB_TOKEN` in `.env` with Contents and Pull requests write access to that repository.
The classroom app shares projects among signed-in users. Enable real publishing only in a trusted
classroom workspace.

Test execution needs a local Docker engine running Linux containers and the preloaded
`python:3.11-slim` image. After the one-time image pull, execution is offline. The runner passes
only bundle files through a read-only mount and applies a non-root user, network isolation,
resource limits and a wall-clock timeout. Tests run in a bounded, writable temporary directory
inside the container and can invoke the read-only application by relative filename there.
An unavailable runner or failed tests block approval.
Generated tests target Python's standard library and `unittest`. No host execution fallback is provided.

```powershell
docker pull python:3.11-slim
npm.cmd --prefix frontend run build
$env:SDLC_TEST_DOCKER = "1"
.venv\Scripts\python.exe -m pytest -q --basetemp=.pytest-tmp-local tests
.venv\Scripts\python.exe -m uvicorn sdlc.api:app --host 127.0.0.1 --port 8000
```

The GitHub Actions workflow runs the app suite and real-container classroom test, checks any
published bundles in the same restricted runner, builds React and packages the application.
Live deployment remains separately configured. The incidents API records manual severity,
status and the authenticated activity timeline at `/projects/{project}/incidents`.

### 3. Complete offline workflow

1. Upload a BRD/PRD/Test document through the UI, or use the CLI:
   ```powershell
   .venv\Scripts\python.exe cli.py ingest sample_docs/sample_brd.md --type BRD
   ```
2. Generate a complete-document review snapshot:
   ```powershell
   .venv\Scripts\python.exe cli.py generate --mode document --doc sample_brd.md --max-stories 20
   ```
3. Review requirements, stories and test cases.
4. Approve upstream requirements, then approved stories, then approved test cases.
5. Publish from **Integrations** in mock mode. Project-scoped mock Jira writes story-shaped records to
   the project's `workspace/exports/jira/`; mock TestRail writes case-shaped records to
   `workspace/exports/testrail/`.

Source changes invalidate downstream approval and prevent publishing until a new reviewed
run is generated. Editing a snapshot increments its revision and clears stale approvals.

## Docker alternative

```powershell
docker compose up --build
```

Docker builds the React workbench and serves it alongside the API on port 8000.
The existing `sdlc-data` Docker volume is mounted at `/app/output`.
Open http://127.0.0.1:8000/workbench/.

## Mock versus real integrations

| Target | Mock behavior | Real behavior |
| --- | --- | --- |
| Jira | Writes local JSON under the project's `workspace/exports/jira/` | REST `POST /rest/api/3/issue` creates Jira Story issues |
| TestRail | Writes local JSON under the project's `workspace/exports/testrail/` | REST `POST /index.php?/api/v2/add_case/{section}` creates cases |
| Generic `mock` | Legacy combined JSON export; retained for API compatibility | Not applicable |

Mock publishing only demonstrates payloads and local audit persistence. It does not test
network authentication, Jira/TestRail permissions, webhook delivery or remote cleanup.

Set `JIRA_BASE_URL` and `JIRA_PROJECT_KEY` in `sdlc/config.py` under
`_integration_defaults`. Add Jira credentials to `.env`.

```dotenv
JIRA_EMAIL=your-account@example.com
JIRA_API_TOKEN=...
```

Set `TESTRAIL_BASE_URL` and `TESTRAIL_SECTION_ID` in the same config dictionary.
Add TestRail credentials to `.env`.

```dotenv
TESTRAIL_USER=your-account@example.com
TESTRAIL_API_KEY=...
```

Use sandbox projects only. Missing real credentials produce an explicit configuration error;
the system does not silently fall back to mock publishing. Uncertain remote outcomes are
saved as pending/uncertain and require reconciliation after the operator verifies the target.

## Sample inputs and verification

- `sample_docs/sample_brd.md` - normal extraction and generation example.
- `sample_docs/requirements_review.md` - ambiguity, duplicate, incomplete and conflicting
  requirement exercise.
- `sample_docs/requirements_table.xlsx` - spreadsheet ingestion example.

Run the complete offline test suite:

```powershell
.venv\Scripts\python.exe -m pytest -q --basetemp=.pytest-tmp-local
```

Run the frontend production build:

```powershell
Set-Location frontend
npm.cmd run build
```

Upload BRD/PRD/Test documents and extract **original requirements + review findings** before
creating **User Stories + Acceptance Criteria + Test Cases**. Requirements retain stable ids,
source document/section/page/chunk metadata, and supporting evidence. The implementation uses
specialized Python agents with LangChain and LangGraph, a local RAG store, FastAPI, a CLI and
the React workbench.

## Architecture
```text
PDF / DOCX / Markdown / TXT / Excel -> structured blocks -> requirement-aware chunks
   optional scanned-page OCR -> compatible embeddings -> atomic versioned local index
                                                                         |
                query: BM25 + vector -> RRF -> optional reranker -> budgeted context
                document mode: all selected active-version chunks, without top-K selection
                                                                         |
RequirementExtractionAgent -> grounded original requirements -> classification + review findings
                                                                         |
                         requirements -> UserStoryAgent -> TestCaseAgent
                                                                         |
                 validated mapping coverage <-> bounded RefinementAgent rounds
                                                                         |
RunResult JSON: requirements + findings + stories + criteria + tests + requirement traceability
                                                                         |
                 CSV export / Jira stories / TestRail cases / explicit mock connector
```
LangGraph keeps the report, stories, test cases and shared short-term memory in per-run state.
The generation graph starts from either document extraction or a saved requirement-only snapshot.
Both paths generate stories and test cases, run bounded coverage refinement and save the run.
Long-term memory recalls feedback and team conventions.

Delivery uses a separate LangGraph workflow from the same API used by React. Each request
checks the current saved revision and upstream approvals before it can generate, edit, record a
decision, execute isolated tests or publish a draft pull request. Project JSON holds the workflow
state between human actions and server restarts. The graphs run in the API process.

LangChain formats agent and provider prompts, calls OpenAI and Anthropic chat models, and runs the
ranking and context-packing steps for query retrieval. The Sentence Transformers adapter
implements the LangChain embeddings interface and retains its existing windowed pooling. In-memory
Chroma, BM25, reranking and source citations continue to use the existing project settings.

Key design choices
- **Traceability:** LLM cites `S1..Sn`; labels are mapped back to chunk ids, hallucinated citations are dropped; stories without a valid source are discarded.
- **Coverage gate:** every acceptance criterion must be covered by ≥1 test; gaps are fed to the RefinementAgent.
- **Context control:** source context respects token and character budgets; full model prompts reserve output tokens and fail explicitly rather than truncating requirements.
- **Swappable parts:** LLM (`mock|anthropic|openai`) and local Sentence Transformers model.
  Chroma handles dense retrieval.

## Quick start (PowerShell)
```powershell
uv venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
Copy-Item .env.example .env   # mock runs offline; configure a real provider explicitly when ready
.venv\Scripts\Activate.ps1

python cli.py ingest sample_docs/sample_brd.md
python cli.py generate "loan application validation"    # existing query command still works
python cli.py extract --doc sample_brd.md                 # complete extraction + analysis
python cli.py generate --mode document --doc sample_brd.md --max-stories 20
pytest -q --basetemp=.pytest-tmp-local

uvicorn sdlc.api:app --reload    # API docs: http://localhost:8000/docs
```

Docker Compose builds and serves the API and React workbench together on port 8000.
Rebuild existing indexes when switching to MiniLM or changing the embedding model.

## Status / honest notes
- The offline regression suite uses **MockLLM** and scripted responses. It checks the pipeline and failure handling, not real-model output quality.
- Jira/TestRail connectors follow the public REST APIs but were **not run against live instances**; try a sandbox project first. The explicit `mock` target writes generic records to `output/exports/`; project publishing writes Jira and TestRail records under each project's `workspace/exports/`. Unsupported integrations and missing real configuration raise explicit errors.
- Default embeddings are 384-dimensional MiniLM vectors computed locally on CPU.
- Classroom authentication assumes localhost and a shared workspace.

## Layout
`sdlc/ingestion` parsing+chunking · `sdlc/rag` embeddings, store, retriever · `sdlc/agents` agents+coordinator ·
`sdlc/memory.py` · `sdlc/integrations` · `sdlc/api.py` · `frontend/` · `cli.py` · `tests/`

## Core correctness rules

### Coverage and refinement

`coverage.percent` and `criteria_covered` remain compatible with existing API consumers.
They describe **validated mapped coverage**, also exposed as `mapped_percent`, with
`coverage_type="validated_mapping"`. Empty steps/outcomes, invalid criterion indexes
(including booleans), missing/unrelated source ids, and orphaned story ids do not count.
Duplicate mappings count once. A per-criterion lexical check excludes plainly unrelated
steps/outcomes; the title alone cannot establish relevance.

`semantic_verification={"status":"not_performed","percent":null}` is explicit. Lexical
overlap can produce false positives and miss paraphrases. A 100% mapping score does not
prove semantic correctness, full document coverage, boundary coverage, or passing tests.
Review the generated stories and tests before use.

Refinement preserves every original story, its order, id, sources, priority, requirement links, criterion ids and exact
acceptance-criteria list. It may clarify narrative fields and add tests. Changing,
reordering, adding or deleting criteria is rejected, along with tests attached to that
rejected revision, so existing 0-based mappings remain meaningful. Duplicate/unknown
story revisions cannot remove originals. Invalid response schemas get one retry; if
refinement still fails, the current result is retained with a note and uncovered gaps.

### Document replacement and identifiers

Parsing and chunking finish before replacement starts. Empty documents are rejected.
The store builds a replacement collection in on-disk Chroma. An atomic update of
`index.npz` records the active collection, metadata, archived citations and recovery vectors.
On restart, the store reopens the saved Chroma collection and restores it from the snapshot
if the collection is missing or has a different row count. Parse, embedding, Chroma and
snapshot failures preserve the previous active index.
The in-process lock serializes reads and writes for a single store instance.

Legacy `chunks.json` + `vectors.npy` indexes are accepted only if their vectors can be verified
against the configured encoder. Otherwise run `python cli.py reindex`; dimension alone is not
proof of compatibility. The first successful write creates the new snapshot; subsequent reads
prefer it, even when it is empty. Legacy files are left intact. The local store is intended for **one backend process**; independent CLI
and API writers or multiple API workers are not coordinated. Atomic rename protection
assumes a local filesystem with atomic replacement semantics. Changing embedding backends
requires rebuilding the index and long-term-memory embeddings.

Document ids use the SHA-256 of the exact document name. Chunk ids include that document
id, a fresh UUID for each ingestion revision, and the chunk position. Names that previously
collapsed to the same slug now remain distinct; old run citations cannot accidentally
resolve to new revision chunks. Uploading the same exact name still replaces that document.

### Validation and explicit configuration

- Queries: trimmed, nonblank strings, at most 4,000 characters.
- Retrieval `k`: integer from 1 to 50.
- `max_stories`: integer from 1 to 20.
- `max_refine_rounds`: integer from 0 to 4.
- Numeric strings, booleans and fractional numbers are rejected for integer limits.
- Document types: `BRD`, `PRD`, `Test`, `Other`.
- LLM responses: Pydantic schemas validate story/test/refinement envelopes, required fields,
  nonblank text, nonempty criteria/steps/mappings, unique criteria, allowed priorities/types,
  and strict criterion indexes. Schema validation does not establish semantic correctness.
- Supported LLM providers: `mock`, `anthropic`, `openai`. Unknown providers or embedding backends raise errors.
- Supported push targets: `mock`, `jira`, `testrail`. Real targets require their credentials;
  Jira pushes only stories and TestRail pushes only tests. TestRail section defaults to `1`.
- Invalid API requests return 422, invalid initial model output returns 502 after one retry,
  and missing integration configuration returns 400. Run ids accept new UUIDs and legacy
  eight-character hex ids.

### Regression tests

```powershell
uv venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\python.exe -m pytest -q --basetemp=.pytest-tmp-local
```

The suite includes the actual coordinator refinement loop (gap closure, partial story
responses, stalled refinement, exhausted retries and zero rounds), failure injection for
replacement parsing/embedding/snapshot writing/flushing/renaming, persistence reload,
legacy migration, identifier collisions, invalid coverage, API bounds and configuration
errors. All tests run offline; Anthropic/OpenAI, SBERT downloads, live Jira/TestRail and
Docker deployment are not exercised.

## Requirements-first workflow

### 1. Extract and classify original statements

`RequirementExtractionAgent` processes each selected source chunk and validates the response
against Pydantic schemas. Categories are `functional`, `non_functional`, `business_rule`, and
`constraint`. Requirement text must be a verbatim excerpt contained in the supporting evidence,
and the evidence must exist in the source chunk. Unsupported excerpts are discarded with a note.
Extraction preserves source wording; parser/chunker whitespace normalization still applies.

Each requirement contains:

| Field | Meaning |
| --- | --- |
| `id` | `REQ-` + SHA-256 of document id, section title and original statement with normalized whitespace |
| `text` | Original statement, including a source reference such as `FR-1` when present |
| `category` | One of the four requirement categories |
| `sources` | Document id/name/type, section, page, chunk id and verbatim supporting evidence |
| `sources[].section_index`, `start_word` | Source position used to distinguish repeated occurrences from chunk overlap |

Requirement ids remain stable across repeated extraction and re-ingestion when document identity,
section and statement are unchanged. They do not depend on classification, query, model output
order or chunk revision UUID. Renaming a document/section or changing the statement changes its id.
Different documents retain different requirement ids even when their statements match.

Overlap copies of the same statement share one logical requirement record with all evidence
locations. Truly repeated identical statements in one section also retain all source positions
and receive a duplicate finding. Different source reference labels or different document/section
identities remain separate requirements; analysis never silently deletes or reconciles them.
Legacy indexes remain readable, but re-ingestion is needed to add positional metadata for
within-section occurrence detection.

### 2. Review findings without changing requirements

The agent reports `ambiguous`, `incomplete`, `conflicting`, and `duplicate` findings. Each has
its own id, affected requirement ids, description, detector (`rule` or configured `llm`), and
`status="needs_review"`. Unknown requirement references are rejected with a note. Exact duplicate
wording is checked locally; model analysis also reviews semantic issues. The mock uses simple
English patterns, including vague terms, TBDs, opposing obligations and different numeric limits.
Different numeric limits are potential conflicts for review, not proven logical contradictions.

Requirements and findings are separate data. Analysis does not rewrite, complete, remove or resolve
requirements. Analysis reviews bounded batches and every pair of batches, including statements
from different documents. With B batches this takes B*(B+1)/2 model calls, so large document sets
can be slow/costly. `analyze=false` / `--no-analyze` skips analysis during standalone extraction;
`analysis_performed` in the extraction report records that choice.

`sample_docs/requirements_review.md` is a deliberately problematic PRD exercise with all four
categories, duplicate statements, opposing obligations, vague wording and incomplete requirements.
The original `sample_brd.md` remains a working example.

### 3. Generate from requirements and keep explicit links

Generation always extracts and analyzes requirements before invoking the story agent. Story prompts
receive the structured extracted requirements. Unknown requirement ids and unsupported story
citations are rejected. Every criterion has one or more requirement links.

| Relationship | Stored fields |
| --- | --- |
| Requirement -> source evidence | `Requirement.sources` |
| User story -> requirements | `UserStory.requirement_ids` |
| Acceptance criterion -> requirements | `UserStory.criterion_requirement_ids[i]`, matching `acceptance_criteria[i]` |
| Acceptance criterion identity | `UserStory.criterion_ids[i]`, for example `US-001-AC-001` |
| Test case -> story and criteria | `story_id`, existing zero-based `covers`, and explicit `criterion_ids` |
| Test case -> requirements | `requirement_ids`, derived by the server from the criteria the case maps to |

Story, criterion and test ids are scoped to a run; requirement ids are stable across runs.
Refinement cannot change requirement associations, criterion ids, criterion order or original
requirements. It reuses bounded generation groups and allocates unique test ids across groups.
The existing Step 1 preservation and malformed-response safeguards remain in effect.

### 4. Choose complete processing or a query scope

- **Query mode:** the existing query, top-k, metadata filters and retrieved-text budget select
  source chunks. All requirements found in that retrieved scope are retained; the story prompt
  also receives the query. This does not establish whole-document completeness.
- **Document mode:** process every chunk of the selected document/type, or all ingested documents
  when no filter is supplied. There is no retrieval top-k truncation. Extraction and analysis use
  multiple bounded calls; oversized individual requirements are rejected explicitly rather than
  silently truncated. Omit `query` in this mode.

`scope` reports the mode, query/filters, number of processed chunks, number of selected document
chunks and whether all selected chunks were processed. Processing all chunks does not guarantee
that the model identified every requirement. Oversized atomic requirements/table rows fail explicitly instead of being split or dropped.
Complex PDF layouts remain heuristic; scanned pages require explicitly enabled optional OCR.

`max_stories` remains a total run limit (1-20). It does not truncate extracted requirements.
When the first pass leaves room under that limit, the story agent attempts up to two additional
batches containing only requirements without a validated story. Remaining gaps stay in the
saved result and appear on the React **Requirements** page.
Standalone extraction reports can be downloaded, and generation saves the full requirement and
analysis snapshot inside `output/standalone/runs/<run_id>.json` for the standalone CLI and API.

### 5. Read requirement coverage correctly

`RunResult.requirement_coverage` reports:

- `requirements_total`, `requirements_with_stories`, and `requirements_with_tests`.
- `requirements_without_stories` and `requirements_without_tests`, containing requirement ids.
- `story_percent` and `test_percent`, relative to extracted requirements in the reported scope.
- `traceability`, linking each requirement to story ids, criterion ids and valid mapped test ids.
- Per requirement, `tested_criterion_ids` and `all_mapped_criteria_tested` distinguish at least one
  mapped test from tests mapped to every associated generated criterion.

Tests pass the same structural, source, index, explicit-link and lexical relevance gate as the
existing criterion coverage calculation. Orphaned/invalid tests and tampered requirement/criterion
links do not count. A test for one criterion does not automatically cover every requirement of its
story. Both coverage reports explicitly state that semantic verification has not been performed.

### API examples

`POST /requirements/extract` defaults to complete-document processing:

```json
{"mode":"document","doc":"requirements_review.md","analyze":true}
```

For query extraction:

```json
{"mode":"query","query":"guest checkout","k":3,"doc_type":"PRD"}
```

`POST /requirements/analyze` accepts `{"requirements": [...]}` from a saved extraction report
and returns the unchanged requirements plus findings. It also supports analysis of a caller-provided,
schema-valid requirement list; it does not re-ingest or overwrite indexed documents.

`POST /generate` still accepts `{"query":"login","max_stories":6}`. Complete generation uses:

```json
{"mode":"document","doc":"requirements_review.md","max_stories":20,"max_refine_rounds":2}
```

The existing run endpoint returns all new artifacts. CSV export kinds now include `requirements`,
`findings` and `traceability` alongside `stories` and `test_cases`. Existing saved runs without the
new fields remain readable with empty requirement artifacts.

### CLI examples

```powershell
python cli.py ingest sample_docs/requirements_review.md --type PRD
python cli.py extract --doc requirements_review.md | Set-Content -Encoding utf8 requirements.json
python cli.py analyze requirements.json
python cli.py extract "guest checkout" --mode query --k 2 --no-analyze
python cli.py generate --mode document --doc requirements_review.md --max-stories 20
```

### Verification and remaining limits

The automated suite includes Step 1 regressions, all supported parser formats, stable ids,
source grounding, overlap vs repeated occurrences, cross-batch findings, immutable originals,
many-to-many traceability, requirement coverage gaps, batched refinement, saved-run compatibility,
and offline API and CLI flows.

Mock results demonstrate the workflow rather than business-analysis quality. Real-model extraction,
classification and analysis can vary, and different extracted statement boundaries produce different
ids. Findings are review suggestions, not an exhaustive consistency proof. Lexical mapping coverage
is not semantic verification or test execution. Live providers/connectors, SBERT model downloads and
Docker deployment are not exercised. The single-process local-storage and shared-workspace
limitations still apply. The ingestion upgrade adds openpyxl and pdfplumber; semantic models,
OCR bindings and exact token accounting remain optional. No new orchestration framework was added.

## Structured ingestion and hybrid retrieval (Step 3)

### Parsing and source structure

| Format | Preserved structure and locations |
| --- | --- |
| PDF | Visual text order, heuristic headings, ruled tables, page numbers and bounding boxes through pdfplumber |
| DOCX | Paragraph/table order within heading sections, heading paths, paragraph indexes, table/row positions and explicit header/footer source parts; page stays null because DOCX has no reliable layout page numbers |
| Markdown | ATX and setext headings, nested heading paths, tables, fenced code and source line ranges |
| TXT | Numbered/Markdown-style headings, paragraphs and line ranges; UTF-8/BOM/UTF-16 and explicit CP1252 fallback without silently ignoring undecodable bytes |
| XLSX / XLSM | Sheet order/names, rows/columns, cell ranges, table headers and formula strings through openpyxl; formulas/macros are not executed |

Excel support does not include the legacy binary `.xls` format. `MAX_EXCEL_CELLS` bounds the
workbook's populated/formatted grid dimensions; exceeding it raises an error instead of importing
a partial sheet. Clear unnecessary formatting or increase the configured limit for large sheets.
`sample_docs/requirements_table.xlsx` is an example with functional requirements, a business rule,
a non-functional requirement and a technology constraint.

Raster PDF pages with insufficient native text fail explicitly when OCR is disabled. Enable OCR
per upload or through configuration; empty or failed OCR results fail the entire replacement so
previous indexed documents remain intact. OCR retains page number, language, method and evidence.
Blank pages without raster content have no text to index. OCR is not an accuracy guarantee.

```powershell
# Optional Python OCR bindings; install the Tesseract executable separately on the host.
uv pip install --python .venv\Scripts\python.exe pytesseract pypdfium2
python cli.py ingest scanned_brd.pdf --ocr
```

The server reads `OCR_ENABLED`, `OCR_LANGUAGE` and `OCR_DPI`. Multipart `POST /documents` also
accepts an `ocr` boolean override, scoped to that upload. The same endpoint accepts Excel files.
A plain Tesseract executable is not bundled in Docker.

### Requirement-aware chunks

The word count is a packing target, not permission to cut a requirement. Explicit FR/NFR/BR/CON/REQ
statements, multiline continuations, normative business rules and table rows remain whole. Long
tables are grouped by rows with repeated headers. General background prose can use overlapping
windows, including short final fragments. Chunking considers the hard character/token budgets
when packing units. An atomic requirement or table row that cannot fit raises an actionable error;
it is not silently omitted or cut into incomplete requirements.

Chunks carry heading paths, original `source_requirement_ids`, structural source spans, source word
maps, line/table/sheet locations, content hashes, and previous/next chunk links. Source maps let
requirement extraction distinguish repeated table headers and overlapping context from separate
physical requirement occurrences. Normalized quotes are verified against actual chunk spans while
stored supporting evidence retains original line breaks. Original requirement ids are separate from
stable extracted `REQ-...` ids and run-scoped story/criterion/test ids.

Parser changes that alter extracted statement boundaries or canonical table representations can
change extracted requirement ids. Previously saved runs and archived source chunks remain available;
no automatic remapping of old requirement ids is attempted.

### Semantic embeddings and compatibility

The default `sbert` backend uses Hugging Face's `sentence-transformers/all-MiniLM-L6-v2` locally.
The default model revision is pinned. The first load downloads the public weights. Set
`HF_HUB_OFFLINE=1` to use the cached weights with networking disabled. Long inputs are encoded
in tokenizer windows and mean-pooled so the embedding does
not silently drop the end of a long atomic requirement. Heading context is included in embedding
input without changing source evidence.

```powershell
# Stop the API before migrating an existing workspace.
.venv\Scripts\python.exe cli.py reindex --all-projects
```

The active index and long-term feedback memory persist embedding descriptors. Compatibility includes
backend/model identity, dimensions, normalization, text-input policy, and the resolved semantic model
commit or local model-file fingerprint. Equal vector dimensions do not establish compatibility.
Unknown legacy vectors are only adopted after equality against the configured encoder. Mismatches
fail with an explicit reindex instruction.

`python cli.py reindex` rebuilds the root index and feedback embeddings. `--all-projects` also
rebuilds each project workspace. Both retain chunk ids, original text and archived versions.
Stop other index writers first. Index and memory each commit
atomically; the two files do not form one cross-file transaction. If a rebuild is interrupted, rerun
it before restarting the API. Model loading may download weights when a semantic backend or
reranker is explicitly enabled. Pin revisions for reproducible deployments.

The model integrations follow the [SentenceTransformer API](https://sbert.net/docs/package_reference/sentence_transformer/model.html)
and [CrossEncoder API](https://sbert.net/docs/package_reference/cross_encoder/model.html).

### Hybrid ranking, thresholds and neighbors

For each query, filters select eligible active-version chunks before ranking:

1. Compute independent Chroma cosine and BM25 keyword candidate lists. Keyword candidates are
   not constrained to the vector shortlist. Exact original ids such as `FR-5` remain keyword tokens.
2. Fuse ranks with `RRF(chunk) = sum(1 / (RRF_K + rank))`. Raw BM25 magnitudes are never treated
   as comparable to cosine scores. `RETRIEVAL_CANDIDATES` controls the per-channel candidate pool,
   increased to at least the requested K.
3. Apply the normalized fused-rank threshold. Optionally run a local cross-encoder and its own
   score threshold. Optional model failures surface explicitly; no fallback ranking is cached.
4. Pack whole cited chunks within character/token budgets, deduplicating the same physical source
   while preserving distinct documents/versions. An oversized ranked hit does not hide smaller later hits.
5. When requested, append nearby chunks in the same version/document and related section or original
   requirement. They must satisfy source filters and the remaining budget. They are labeled
   `is_neighbor=true`, and are supporting context rather than independently thresholded search hits.

`score` is a normalized RRF rank score, not a calibrated probability. For hybrid search, a chunk
found only in one channel has a lower maximum score than a chunk supported by both. Search responses
include `scores.vector`, `scores.keyword`, channel ranks, `scores.rrf`, normalized relevance, and
optional `scores.rerank`. When reranking is enabled, final order follows the reranker score even
though the top-level `score` remains the RRF-based score. Reranker scores are sigmoid-transformed
single-logit outputs, not calibrated probabilities. Very long cross-encoder inputs remain subject
to that model's maximum sequence length; test the chosen model on your documents.

The default retrieval method is `hybrid`; `keyword` and `vector` are available for comparisons.
`min_score` filters normalized rank relevance, `MIN_VECTOR_SCORE` filters cosine candidates, and
`MIN_RERANK_SCORE` filters reranked results. Defaults are permissive; tune them on labeled data.
`include_neighbors` is opt-in so K retains its existing seed-result meaning. Neighbor expansion
can return more than K chunks while staying within the context budget.

Token counts for BM25 are built in memory when the active chunk snapshot is committed and rebuilt
from that snapshot on load; query scoring still uses the filtered active corpus. This keeps the
lexical index aligned with vector commits without a separate keyword database. Complexity is linear
in the local corpus; this is not a distributed retrieval service.

### Context and complete-document processing

`TOKEN_BACKEND=conservative` counts UTF-8 bytes as a conservative token upper bound. Optional
`tiktoken` uses the configured `TOKENIZER_ENCODING`; that encoding is not automatically correct for
every LLM provider. `CONTEXT_TOKEN_BUDGET` and `CONTEXT_CHAR_BUDGET` cap retrieved source context.
A per-request `token_budget` may lower, but cannot raise, the configured source cap. Full prompts
are also checked against `LLM_CONTEXT_TOKENS` with `LLM_OUTPUT_TOKENS` reserved for output. Exceeding
the model limit produces an explicit error rather than truncating original requirements.

**Complete-document mode bypasses ranked retrieval entirely.** It processes every matching active
chunk from a consistent snapshot, including low-relevance chunks, and never applies top-K, relevance
thresholds, query deduplication or neighbor selection to that enumeration. Extraction/analysis/story
calls are batched, and refinement reuses bounded groups. Oversized source units, malformed model
output or parser/OCR failures are explicit failures; `scope` reports the selected and processed chunk
counts. Processing all chunks still does not prove that a real model extracted every requirement.
The existing total `max_stories` cap and requirement-level gap report remain unchanged.

### Versioned source citations and duplicates

Every successful upload creates a new active version for that exact document name. The atomic NPZ
snapshot commits active chunks, vectors, embedding identity and archived prior chunks together.
Parsing, embedding, writing, flushing or renaming failures leave the previous version/history intact.
Original upload binaries are not archived; version history preserves parsed source chunks and metadata.
Input content is checked for changes during parsing before its content hash is published.

`content_hash` is SHA-256 of source file bytes; `parsed_hash` describes parsed structure/text.
`duplicate_of` reports matching hashes against active and archived versions. Duplicate uploads remain
separate traceable sources; the system does not silently discard or merge documents. Identical
re-uploads also create a version, preserving the previous replacement behavior and source history.

Search and artifact citations preserve document id/name, version/hash, heading/section, page,
original requirement references, and available line, paragraph, table/row, sheet/cell and bounding-box
locations. Requirement evidence is retained inside saved run snapshots. Archived chunks can be
inspected by their exact chunk ids, so an old run citation cannot accidentally resolve to new content.

- `GET /documents/{name}/versions`: list archived and active version summaries.
- `GET /sources/{chunk_id}`: inspect active or archived text and source metadata.
- Retrieval/complete processing operate on active versions. A `version` filter restricts active
  matches; it does not search historical embedding vectors.
- Deleting a document removes its active and archived source chunks. Existing saved run snapshots
  retain their own previously generated requirements/evidence, as before.

The local store still supports one backend writer process. An in-process lock covers concurrent
threads; it does not coordinate independent API workers or simultaneous CLI writers. Version history
increases snapshot size; no automatic retention policy is applied.

### API, CLI and UI examples

`POST /search`:

```json
{"query":"FR-5 loan limits","k":3,"mode":"hybrid","min_score":0.0,
 "requirement_ref":"FR-5","include_neighbors":true,"token_budget":4000,"rerank":false}
```

Filters include exact document name/id/type, section, PDF page, Excel sheet, active version and
original requirement reference. The requirement-reference filter selects chunks containing that id,
so co-located requirements can still be extracted from the returned source context. Query extraction
and generation accept the same controls under `retrieval_mode` (their existing `mode` remains
`query` or `document`). `POST /retrieval/evaluate` accepts `{"k":3,"mode":"all"}` and evaluates the
bundled fixture in an isolated temporary index, leaving uploaded documents untouched.

```powershell
python cli.py ingest sample_docs/requirements_table.xlsx --type PRD
python cli.py search "FR-301" --retrieval-mode hybrid --requirement-ref FR-301
python cli.py search "income proof" --doc sample_brd.md --neighbors --token-budget 4000
python cli.py extract --mode document --doc requirements_table.xlsx
python cli.py versions sample_brd.md
python cli.py evaluate --k 3 --mode all
```

The API and CLI expose retrieval method, thresholds, reranking, neighbor context, source filters,
document versions and sample evaluation. Requirement citations retain version, page, sheet and cell details.

### Configuration reference

See `sdlc/config.py` for the defaults and supported environment overrides.

| Setting | Default / meaning |
| --- | --- |
| `CHUNK_WORDS`, `CHUNK_OVERLAP` | 160 / 30 words; atomic units may exceed the word target |
| `HUGGINGFACE_EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5`; revision is pinned internally |
| `EMBEDDING_BATCH_SIZE` | 32 |
| `RETRIEVAL_MODE`, `RETRIEVAL_CANDIDATES`, `RRF_K` | hybrid / 40 per channel / 60 |
| `MIN_RELEVANCE`, `MIN_VECTOR_SCORE` | 0 / 0 |
| `RERANKER`, `MIN_RERANK_SCORE` | none / 0; optional `cross_encoder` |
| `NEIGHBOR_RADIUS` | 1; only applied when neighbors are requested |
| `TOKEN_BACKEND`, `TOKENIZER_ENCODING` | conservative / cl100k_base for optional tiktoken |
| `CONTEXT_TOKEN_BUDGET`, `CONTEXT_CHAR_BUDGET` | 8000 / 12000 |
| `LLM_CONTEXT_TOKENS`, `LLM_OUTPUT_TOKENS` | 32768 / 4000; configure for the selected model |
| `MAX_EXCEL_CELLS` | 1000000; reject oversized grids without truncation |
| `OCR_ENABLED`, `OCR_LANGUAGE`, `OCR_DPI` | false / eng / 200 |

### Retrieval evaluation results and limits

`evaluation/retrieval_labels.json` contains 14 labeled queries over two small documents. Judgments
resolve original requirement references to current source chunks, so they survive random ingestion
revision ids. The fixture includes exact ids, business rules, numeric limits, paraphrases and a
multi-topic query. It is a classroom diagnostic rather than a production benchmark or held-out study.

Historical baseline: hashing embeddings, no reranker, K=3.

| Method | Recall@3 | Precision@3 | MRR |
| --- | ---: | ---: | ---: |
| Hashing-vector | 0.928571 | 0.333333 | 0.809524 |
| BM25 keyword | 1.000000 | 0.357143 | 1.000000 |
| Hybrid RRF | 1.000000 | 0.357143 | 0.964286 |

Hybrid improves over the hashing-vector baseline here; keyword-only ranks best on this
small lexical fixture. These results do not establish superiority on new documents or measure the
optional learned semantic/reranking models. See `evaluation/results.json` for per-query results,
dataset hash, embedding descriptor and retrieval configuration.

Recall@K is unique relevant chunks retrieved / labeled relevant chunks. Precision@K uses fixed K
as its denominator, including unfilled slots when fewer than K results are returned. MRR averages
the reciprocal of the first relevant rank (0 for a miss). Most queries have one relevant chunk,
so precision at K=3 is naturally near one third. Missing/unresolvable judgments raise errors rather
than disappearing from averages. Neighbor expansion is disabled during evaluation.

All Step 1/2 regressions remain in the suite. Step 3 adds structured table/heading checks,
Excel/OCR paths, no-truncation limits, content/version publication failure injection, archived
citations, model/memory compatibility and reindexing, RRF/BM25, optional-model adapters, token limits,
source filtering, metric definitions, and API/CLI retrieval, version and evaluation flows.

Native Tesseract OCR and downloaded SBERT/cross-encoder weights were not exercised end to end;
optional adapters use deterministic test doubles. PDF reading order, complex/merged/nested tables,
handwriting and OCR quality still need corpus-specific review. DOCX pagination and OCR table layout
are not reconstructed. Hashing embeddings are lexical, and mapped artifact coverage remains distinct
from semantic verification. The local index is single-process,
version history grows with uploads, and large corpora require further performance work. PostgreSQL,
Redis were not introduced; the local React workbench is described below.

## Complete local project workbench

The existing ingestion/RAG stack is reused. The primary application now adds isolated projects,
versioned artifacts, human review, semantic quality review, background jobs and approval-only
publishing. FastAPI and local JSON persistence remain the backend. Dense retrieval uses Chroma's
embedded persistent client with the configured local embeddings and no separate Chroma server.
No PostgreSQL, pgvector, Redis, Celery, external vector database or cloud deployment is required.

### Launch

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
# Build the lightweight React + TypeScript client (Node/npm required):
Set-Location frontend
npm.cmd install
npm.cmd run build
Set-Location ..
.venv\Scripts\python.exe -m uvicorn sdlc.api:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000/workbench/**. The backend serves the built client from the same origin.
For UI development, run `npm.cmd run dev` in `frontend` and open the printed `/workbench/` URL; Vite proxies
API calls to localhost:8000. No frontend state framework or component framework is used.
Legacy API and CLI generation remain available. Direct legacy `/push`
is intentionally disabled with 409: every publish operation must use the project approval gate.

### Knowledge tools in React

- **Documents** uploads PDF, DOCX, Markdown, text or Excel files into the selected project.
  Choose a document type and set scanned-PDF OCR to **Enabled** or **Disabled** for that upload.
  **Disabled** is selected initially. Per-file cards show actual processing stages, elapsed time
  and errors. **Preparing index** covers both vector and keyword indexing.
  **Uploaded documents** opens after a successful upload and shows document types, search readiness, and available actions.
  **Upload history** shows current and previous uploads when a file has been replaced.
  OCR still requires the server-side Tesseract setup.
  Document search on the same page supports vector, keyword and hybrid retrieval. Expand
  **Source filters** to narrow by document or document type, and **Retrieval options** to
  choose a search method and maximum number of results. Expand individual hits for source metadata.
- **Requirements** extracts and analyzes requirements in the background. Requirements, Stories & Tasks,
  and Test Cases show their own processing steps. Task drafts can be reviewed before saving.
  Choose one document
  or **All project documents**, then select **Extract requirements**. Enter an optional query
  to extract from matching passages in the selection. Leave it blank to process complete documents.
  Review the saved requirements, citations and findings. Approve the requirements you want
  to work on, select one or several related requirements, and use **Add story** or
  **Add task**. Each item links every selected requirement. The configured LLM drafts a
  shared task title and implementation details for all selected requirements. Mock mode
  composes this draft offline. Review and edit the draft in **Stories & Tasks** before saving.
  Approve a task and select **Generate tests** on its card. The test agent uses the task description
  and its linked requirements. **View tests** opens that task's test cases, including older cases on a linked story.
  Editing or rejecting a task invalidates its generated tests. Approved story cards can also generate
  tests from their acceptance criteria.
  Progress appears in the relevant tab for extraction, stories and tasks, and test cases.
  **Extract requirements again** creates a new run and keeps the previous run's approval history.
- **Approvals** groups items waiting for approval, approved items, and rejected items. Approved
  items show who approved them, when, and any review note.
- **History** shows project activity across runs, including uploads, extraction, generation, edits,
  approvals, saved tasks, publications and exports. It uses existing job and review records for older
  runs. Past activity can appear only when the app saved a record of it.
- **Exports** downloads requirements, stories, tasks and test cases as CSV from the selected run,
  including saved edits.
- **Settings → Reviewer feedback** saves guidance to project-scoped long-term memory for future runs.
  Requirements and stories have source inspection in their cards.

### Classroom workflow

1. Create a project and upload BRD/PRD documents. Each project has its own index, feedback memory,
   artifact snapshots, review history, jobs and mock integration records.
2. Extract and review requirements in the Requirements page, then generate stories and tests from
   that snapshot. For an all-in-one run, choose full generation. Extraction, analysis and generation
   use the bounded local worker queue. The UI polls job status while work is queued or running and
   refreshes the project on completion. Reloading the page restores the selected project and snapshot.
   Restarted unfinished jobs are marked interrupted.
3. Review original requirements, stories, acceptance criteria and test cases. Approving a story also
   reviews its displayed acceptance criteria. Edit scalar fields/criteria/steps using the editor;
   server-side Pydantic and reference validation still apply.
4. Review coverage gaps in **Requirements**, approve ready items in **Approvals**, and use **History**
   to see what was generated or reviewed.
5. Regenerate selected requirements' downstream artifacts, a selected story, or selected test cases.
   Unselected stories/tests are preserved. Source changes require re-extraction in a new run; an old
   source snapshot is never silently rewritten to match the new document.
6. Approve requirements, then stories/criteria, then tests. Publish approved stories to Jira or
   approved tests to TestRail. Draft/rejected/upstream-unapproved artifacts cannot be published.

An edit to a requirement-only snapshot clears that item's approval and flags its analysis for rerun.
Edits and regeneration on a generated workflow clear approvals and semantic review for the snapshot.
Criteria changes remove stale tests for that story. Approval history and previous snapshots remain
in JSON, with reviewer label, note, time and artifact versions. Optimistic revision checks reject
stale edits. Original document citations cannot be manually changed through the artifact editor.
Manual requirement edits retain the logical id/version and preserve the prior source text in history;
groundedness reporting can decrease when edited text no longer directly matches its supporting quote.

### Projects, persistence and jobs

Project folder names come from the project title. A run folder starts with its UTC
timestamp and source or query name, followed by a short suffix to distinguish runs.
The IDs used by the API stay in the records. Renaming a project in the UI keeps its
existing storage folder stable.

```text
data/
  users.sqlite3
  uploads/<project-name>/<document-name>/vN.ext
output/
  projects/<project-name>/
    project.json
    runs/<date-time>_<source-or-query>-<suffix>/
      workflow.json      requirements, stories, tests, approvals and publish history
      delivery.json      design, code review and test execution results
      code/              generated source and test files
      exports/           CSV and ZIP copies created when downloaded
    activity/            timestamped upload, extraction and generation jobs
    workspace/           Chroma, index snapshots, reviewer memory and mock integration records
  standalone/            standalone API and CLI workspace
  evaluation/            generated evaluation reports
```

Atomic UTF-8 writes use temporary files, flush/fsync and replacement. JSON readers share the same
in-process lock to avoid Windows rename contention. Project mutations are serialized; document/status
reads remain available during generation. Two worker threads and an eight-job capacity bound resource
use. Jobs are local and not a distributed queue. Identifiers cannot escape the project directory.
Project deletion rejects active jobs, validates the resolved directory and removes only that project.
One backend process is still required. Reviewer names are audit labels, **not authenticated identities**.

### API overview

- `GET/POST /projects`, `PATCH/DELETE /projects/{id}`: project management.
- `/projects/{id}/documents`, `/documents/{name}/versions`, `/sources/{chunk_id}`: scoped source management.
- `POST /projects/{id}/documents/jobs`: queue document ingestion; `GET /projects/{id}/jobs` reports
  persisted parsing, chunking, embedding, vector/BM25 indexing, completion or failure events. The
  existing `POST /projects/{id}/documents` remains synchronous for API compatibility.
- `POST /projects/{id}/search`, `/requirements/extract`: existing synchronous retrieval/extraction APIs.
- `POST /projects/{id}/requirements/jobs`: extract and optionally analyze into a new requirement-only snapshot.
- `POST .../runs/{run}/requirements/analysis/jobs`: analyze the saved requirements with the current `revision`.
- `POST .../runs/{run}/tasks/{task}/tests/jobs`: generate tests for an approved task with the current `revision`.
- `POST .../runs/{run}/generate/jobs`: continue a requirement-only snapshot with its current `revision` and story/refinement limits.
  The backend checks source versions and the saved scope at submission and again when the job starts.
- `POST /projects/{id}/jobs`: submit an existing generation request; `GET /jobs` lists progress/results.
- `GET /projects/{id}/runs` and `/runs/{run}`: workflow and artifact snapshots.
- `PUT .../runs/{run}/artifacts/{kind}/{artifact}`: validated edit with `payload`, `revision`, `actor`, `comment`.
- `POST .../runs/{run}/decisions`: `kind`, `artifact_id`, `decision` (approved/rejected/draft), `revision`, `actor`, `comment`.
- `POST .../runs/{run}/review`: semantic/groundedness quality review of the current snapshot.
- `POST .../runs/{run}/regenerate`: `requirement_ids`, `story_ids`, `test_case_ids`, `actor`.
- `GET .../runs/{run}/impact`: changed/deleted source requirements and dependent stories/tests.
- `POST /projects/{id}/feedback`: persist project-scoped review conventions for future agent runs.
- `GET/PUT /projects/{id}/settings`: choose mock or real integration mode; secrets remain in backend environment variables.
- `POST .../runs/{run}/publish`: target jira/testrail and optional explicit mock/real mode.
- `POST .../runs/{run}/publications/reconcile`: verified external id, or explicit `confirmed_absent`, with actor.

### Real and mock REST integrations

Real Jira uses the [Jira Cloud create-issue REST API](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/)
with Story fields, ADF description, source/requirement references and a workflow label. TestRail uses
[add_case](https://support.testrail.com/hc/en-us/articles/7077292642580-Cases) with preconditions,
steps, expected results and story/requirement references. Configure the existing credentials in `.env`.
The project must support the Story issue type and the configured TestRail section/template fields.
No live instance is created or contacted by the offline tests; HTTP contracts use mocked transport.

Mock mode uses the same approval/business workflow and writes per-artifact JSON records with stable
simulated ids. Project publishing writes Jira-shaped records under `exports/jira/` and TestRail-shaped
records under `exports/testrail/`. Publish history records destination, content fingerprint, external id and status.
The workbench deduplicates identical approved content across runs within a project for each
destination. Jira uses the base URL and project key. TestRail uses the base URL and section ID.
Switching back to an earlier destination reuses its matching publication. Credentials are excluded
from publication keys. Each successful item stays recorded even if the next item fails.

Before republishing older real exports, check the remote system. Legacy records lack destination
information, so a previously published item can be created again. Pending or uncertain legacy
records block publishing until reconciled. Existing mock publication keys remain valid.

Intent is saved before each remote call. Timeouts, errors, crashes or lost local acknowledgments can
leave `pending`/`uncertain` records. Such records block automatic retries: inspect the remote system,
then reconcile with its actual id, or explicitly confirm absence to permit another attempt. This
prevents blind duplicate creation but does **not** claim distributed exactly-once delivery. Changed
artifact content can create a new external artifact; existing remote records are not silently updated.

Git ignores `output/` and runtime files under `data/`. Back up both directories for local project
files separately if you need to retain them across checkouts.

### Prompts, state, retries and evaluation

Task instructions are centralized in `sdlc/agents/prompts.py`. The specialized extraction,
story, test, refinement and review agents keep their Pydantic validation, grounding checks and
memory. Agent prompts and real chat models use LangChain. The offline provider still uses
deterministic heuristics for teaching. Malformed output and other provider failures retain one
agent retry. Temporary OpenAI and Anthropic rate limits, including Anthropic overload responses,
allow up to three additional attempts with exponential backoff. A provider's retry delay is
honored within an eight-second wait cap. Longer delays and exhausted retries are reported to
the caller. Billing and quota failures are reported immediately. `LLM_TIMEOUT_SECONDS`
configures individual requests, and the SDKs' automatic retries stay disabled.
[OpenAI error codes](https://developers.openai.com/api/docs/guides/error-codes)
[Anthropic error codes](https://platform.claude.com/docs/en/api/errors)

Workflow metrics record wall-clock latency, call outcomes and input/output token estimates using the
configured tokenizer. Counts are **local estimates**, not provider billing usage. Quality review
reports evidence-based requirement groundedness separately from criterion mapping and model-assisted
semantic judgments. Real-model semantics still need independent human/domain validation.

```powershell
.venv\Scripts\python.exe cli.py evaluate-agents
.venv\Scripts\python.exe cli.py evaluate --k 3 --mode all
.venv\Scripts\python.exe -m pytest -q --basetemp=.pytest-tmp-local
Set-Location frontend
npm.cmd run build
```

The offline agent evaluation uses the actual project generation/review workflow in an isolated
workspace and reports groundedness, coverage gaps, latency and estimated tokens. Regression tests
include project isolation, JSON persistence, approval invalidation, source impact, targeted regeneration,
job completion, no approval bypass, uncertain-publish reconciliation, cross-run deduplication and real
REST payload contracts using mocked transport.

### Remaining limits

This local classroom project uses a shared workspace with JWT sign-in.
It has no identity provider, distributed job queue, cross-process file locking or cloud services.
Approval invalidation is intentionally conservative. Semantic review is model-assisted and mock mode
never claims semantic verification. Native OCR/downloaded optional models and live Jira/TestRail still
need environment-specific smoke tests. React is type-checked and production-built; the verified browser
pass covered project creation, ingestion, generation, approval and mock publishing, while live browser
automation is not part of the pytest suite. The earlier parsing, corpus-scale and version-retention limitations
continue to apply. See `IMPLEMENTATION_PROGRESS.md` for the delivered scope and validation commands.

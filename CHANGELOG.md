# Changelog

All notable changes to **EngramVault** from `v2.0.0` onwards are documented in this file.

---

## [v2.21.0] — 2026-12-18
### Added
- **Native OpenRouter Provider**: Full multi-model gateway support (`OpenRouterProvider`, `https://openrouter.ai/api/v1`) in Settings UI, live model fetcher, and LLM factory.
- **LLM Error Visibility & Billing/Auth Guard (#33)**: Visible amber warning banner in Ask UI whenever the active LLM falls back to the local rule engine (e.g. `HTTP 402: Insufficient Balance`), and automatic stop of Batch Enrich on fatal `401`/`402`/`403` errors without falsely marking conversations as enriched.
- **Query Mode Hover Tooltips (#34)**: Accessible hover/focus popovers (`role="tooltip"`) on `Auto`, `Synthetic`, `Structured`, and `Extractive` buttons explaining response format with bilingual (EN/IT) examples.
- **Documentation**: Complete `CHANGELOG.md` (`v2.0.0` → `v2.21.0`) and *What's New* highlights in `README.md` / `README.it.md`.

## [v2.20.0] — 2026-12-18
### Added
- **Local CPU ONNX FastEmbed Enabled by Default**: Bundles `fastembed` (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 384-dim) in the Docker image with persistent model caching (`FASTEMBED_CACHE_PATH=/app/data/fastembed_cache`).

## [v2.19.3] — 2026-12-18
### Fixed
- Broke circular import between `engramvault.search.embeddings` and `engramvault.knowledge.taxonomy` via lazy cluster loading + standalone subprocess regression test.

## [v2.19.2] — 2026-12-18
### Changed
- **Eliminated all Grade-E Functions (#30, #31, #32)**: Decomposed `detect_contradiction`, `build_agent_search_response`, `HybridSearcher.search_vector`, `parse_gemini`, `detect_provider`, `parse_claude`, `SettingsManager.fetch_live_models`, and `JevSystemOneEngine.get_config`.
- **CI Complexity Gate**: Enforced `ruff check engramvault/ --select C901 --config "lint.mccabe.max-complexity=29"` in GitHub Actions (0 Grade-E/F functions across 495 blocks; global average CC 5.51 B).

## [v2.19.1] — 2026-12-18
### Changed
- **Eliminated all Grade-F Monoliths (#28, #29)**: Decomposed `QueryPlanner.execute_synthetic` (68 → 11), `ContextRepository.build_agent_context` (57 → 6), and `KnowledgeEnricher.run_batch` (55 → 10) into focused private helpers.

## [v2.19.0] — 2026-12-18
### Added
- **Curation Review Queue UI**: Dedicated sub-view in Knowledge tab with live counter badge, type filters (`conflict`, `stale_decision`, `low_confidence`), and one-click resolution actions.
- **HTTP Security Headers & XSS Hardening**: Added `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy` middleware; added `safeHref()` / `safeDomId()` and required `DOMPurify` before `marked.parse`.
- **Dynamic PWA Service Worker Version**: Injects `UI_VERSION` into `CACHE_NAME` with `Cache-Control: no-cache`.
- **CI & Hygiene**: Added `ruff` critical lint checks in CI, converted 20 blocking `async def` curation routes to `def`, and removed stale `requirements.lock` / `uv.lock`.

## [v2.18.0] — 2026-12-18
### Added
- **Local Retrieval Benchmark (#26)**: `engramvault/search/eval.py` and `scripts/eval_retrieval.py` computing Recall@5, Recall@10, MRR, and p50/p95 latency across BM25, Vector, and Hybrid RRF.
- **Curation Review Queue API (#26)**: Auth-protected `GET /api/curation/review-queue` aggregating unresolved conflicts, stale `EVALUATING` decisions, and low-confidence statements.
- **Configurable Taxonomy Profile (#24)**: Externalized personal keywords, stop-words, and concept clusters into `engramvault/knowledge/taxonomy.py` (`data/taxonomy.json` / `ENGRAMVAULT_TAXONOMY_PATH`) + `examples/taxonomy.homelab-audio.json`.
### Changed
- **Unified HTTP Client (#25)**: Replaced all `urllib.request` calls across `engramvault/` with `httpx`, moved Gemini model listing key to `x-goog-api-key` header, and converted blocking routes in `web/app.py` to `def`.

## [v2.17.0] — 2026-12-18
### Added
- **Secrets Encryption at Rest (#22)**: Authenticated Fernet encryption (`enc:v1:`) for `api_key:*`, `jev_api_key`, `security_api_token`, and `security_signing_secret` using `ENGRAMVAULT_MASTER_KEY` or an external `0600` `.engramvault.key` file outside `vault.db`, with transparent legacy migration and `backup_to(strip_secrets=True)`.
- **Versioned SQLite Migrations (#23)**: Zero-dependency transactional migration runner via `PRAGMA user_version` with atomic rollback.

## [v2.16.1] — 2026-12-18
### Fixed
- **MCP Streamable HTTP (#18)**: `GET /mcp` with `Accept: text/event-stream` now returns `405 Method Not Allowed` (`Allow: POST`) per spec, fixing Antigravity CLI (`agy`) disconnects.
- **Vector Search Pre-Filtering & Cache Invalidation (#19)**: Pre-filtered `provider` and `candidate_ids` before `np.argpartition` and added cross-process cache invalidation via `PRAGMA data_version` + file/WAL signature.
- **Docker Consolidation (#20)**: Removed obsolete `deploy/Dockerfile` and aligned `deploy/docker-compose.yml` with the hardened root `Dockerfile`.
### Added
- **Batch Embeddings (#21)**: Added `embed_batch()` / `embed_batch_to_blobs()` (FastEmbed, OpenAI/Ollama, Gemini `batchEmbedContents`) in ingest and reindex pipelines.

## [v2.16.0] — 2026-11-15
### Added
- FTS5 pre-filter for contradiction & semantic dedup (#14).
- Head + Tail + high-signal middle context windowing in `KnowledgeEnricher` (#15).
- Atomic online SQLite backups via `VACUUM INTO` with rotation (#16).
- Transactional entity alias resolution and merge in Knowledge Graph (#17).

## [v2.15.3] — 2026-11-15
### Fixed
- Upsert conversations in-place by `(provider, external_ref)` during incremental sync (#12).
- Hardened regex knowledge extractor against noisy/malformed inputs (#13).

## [v2.15.2] — 2026-11-15
### Fixed
- Added epoch-based vector cache invalidation and updated PWA service-worker precache list.

## [v2.15.1] — 2026-11-15
### Changed
- Modularized `index.html` (#6), `mcp_server.py` (#8), `components.css` (#9), and `jev.py` (#10).

## [v2.15.0] — 2026-11-15
### Added
- Split `Database` god-class into focused domain repositories (`db/repositories/`) (#7).
- Semantic deduplication engine for statements and decisions (#11).

## [v2.14.0] — 2026-11-04
### Fixed
- Dedicated `/health` endpoint, Zip Slip archive sanitization, Web UI mutation auth hardening, and SQL query index optimizations (#1–#5).
- Aligned `numpy>=1.24.0` constraint in `requirements.txt`.

## [v2.13.1] — 2026-10-19
### Added
- Context-aware category and semantic filtering for `/api/v1/agent/context` (#35).

## [v2.13.0] — 2026-10-19
### Added
- User profile `/context` endpoint for <50ms agent prompt injection (#33).
- Contradiction detection engine (`CONTRADICTION` vs `SUPERSEDES`) (#34).

## [v2.12.7] — 2026-10-15
### Changed
- Sanitized internal homelab IPs and private endpoints across CLI, docs, and tests.

## [v2.12.6] — 2026-10-07
### Added
- Sensitive workspace exclusion with sentinel files and ignore patterns for Antigravity and Claude Code sync.

## [v2.12.5] — 2026-10-07
### Added
- Edge-case tests for enricher timeouts, Unicode surrogates, and `.env` decoupling.

## [v2.12.4] — 2026-10-07
### Fixed
- Graceful handling of malformed LLM JSON in enricher, `DecisionRecord` kwargs fix, and UI error banner.

## [v2.12.3] — 2026-10-01
### Changed
- Removed private docs/screenshots and generalized `docker-compose.yml` and systemd service files.

## [v2.12.2] — 2026-10-01
### Added
- Complete bilingual documentation (EN/IT) across `README`, `ARCHITECTURE`, `CONTRIBUTING`, and `SECURITY`.

## [v2.12.0 – v2.12.1] — 2026-10-01
### Changed
- Completed rebranding from `memoria_ai_anti` / Memoria AI to **EngramVault** across sync scripts, files, and references.

## [v2.11.0] — 2026-09-30
### Added
- Renamed Python package to `engramvault` and added open-source community files (`LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, GitHub Actions CI).

## [v2.10.0] — 2026-09-30
### Changed
- Replaced Unicode emojis with a lightweight vector SVG icon sprite across the Web UI.

## [v2.9.3] — 2026-09-27
### Added
- Resilient Jev System 1 local CPU engine (`llama.cpp`), prefix caching, configurable timeout (default 12s), single-dict unwrap, and streamlined prompt schema.

## [v2.9.2] — 2026-09-27
### Changed
- Consolidated redundant categories into canonical domains (`homelab_infra`, `hardware_pc`).

## [v2.9.1] — 2026-09-27
### Added
- Web API security lockdown, non-blocking ingest, and strict Pydantic enum validation (#32).

## [v2.9.0] — 2026-09-27
### Added
- Knowledge Graph relations table (`relations`) and multi-hop graph traversal (#30).

## [v2.8.0] — 2026-09-27
### Added
- Entity re-clustering and open-world dynamic category auto-discovery (#31).

## [v2.7.0] — 2026-09-27
### Added
- Dynamic category loading (`GET /api/categories`) and `project` category support.

## [v2.6.0] — 2026-09-27
### Added
- Decisions server-side search, status filter, timeline deletion, and pagination (#29).

## [v2.5.0 – v2.5.1] — 2026-09-26
### Added
- Vault server-side full-text search, pagination, and conversation deletion (#28), plus UI deletion bugfix.

## [v2.4.0] — 2026-09-26
### Added
- Progressive Web App (PWA) support, Web Share Target, and offline shell caching (#27).

## [v2.3.0] — 2026-09-26
### Added
- Security hardening, non-blocking async endpoints, unenriched conversation tracker, and viewport layout fix.

## [v2.2.0] — 2026-09-25
### Changed
- Completed 26/26 code review hardening items: modular FastAPI `APIRouter`s, `QueryRouter`, FTS5 knowledge tables (`statements_fts`, `decisions_fts`), and pure `pytest` suite (#26).

## [v2.1.0] — 2026-09-25
### Added
- Code review hardening: PBKDF2 salted auth, SQLite thread-local WAL pool, ISO-8601 UTC timestamps, and non-root Docker container (#22–#25).

## [v2.0.0 – v2.0.1] — 2026-09-25
### Added
- Major UI/UX overhaul with collapsible left sidebar, 4 KPI cards, split-view Master/Detail conversation vault, and footer banner (#21).
- Rebranded display title to **Engram AI — AI Memory Vault**.

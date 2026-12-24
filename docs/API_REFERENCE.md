# API Reference

All browser traffic goes through the **Express API Gateway** (`http://localhost:4000`). The **FastAPI ML Service** (`http://localhost:8000`) provides the underlying AI, RAG, LangGraph, and modeling endpoints (interactive Swagger docs at `http://localhost:8000/docs`).

Legend for status:
- **Active** — Live DB / real logic / used by current web app or RAG stack
- **Legacy** — Old MVP flood-only pipeline
- **Stub** — Returns hardcoded/mock data (no DB, optimizer, or LLM call)

---

## 1. Express API Gateway (`http://localhost:4000`)

All **29** routes registered in [apps/api-express/src/routes/index.ts](../apps/api-express/src/routes/index.ts).

### Health & Regions

| Method | Path | Handler | Upstream / Data | Status |
|---|---|---|---|---|
| `GET` | `/health` | `getHealth` | Probes Postgres (`SELECT 1`) & Redis (`PING`) | Active |
| `GET` | `/api/v1/regions` | inline | Hardcoded `pune-pcmc` metadata + live DB counts (`data_points`, `historical`) | Active (not called by UI) |

### PCMC Infrastructure Decision Intelligence

| Method | Path | Handler | Upstream ML / DB | Status |
|---|---|---|---|---|
| `POST` | `/api/v1/infra/analyze` | `analyzeInfraRequest` | `POST /api/v1/infra/analyze` (30s timeout) → saves to `projects.requests` & `decisions.project_candidates` | Active |
| `POST` | `/api/v1/infra/parse` | `parseInfraRequest` | `POST /api/v1/infra/parse` (10s timeout) | Active (not called by UI) |
| `POST` | `/api/v1/infra/simulate` | `simulateInfra` | `POST /api/v1/infra/simulate` (15s timeout) | Active |
| `GET` | `/api/v1/infra/requests` | `listInfraRequests` | Postgres (`LIMIT 20`, joins candidates & `chosen`) | Active |
| `GET` | `/api/v1/infra/requests/:id` | `getInfraRequest` | Postgres (single request + candidates + approval) | Active (not called by UI) |
| `POST` | `/api/v1/infra/requests/:id/approve` | `approveInfraRequest` | Transaction: `INSERT decisions.chosen` + `status='approved'` | Active |
| `DELETE` | `/api/v1/infra/requests/:id` | `deleteInfraRequest` | Deletes `decisions.chosen` & `projects.requests` | Active |
| `GET` | `/api/v1/infra/historical` | `listHistoricalProjects` | `projects.historical` with `ST_AsGeoJSON(geometry)` | Active |
| `GET` | `/api/v1/infra/tree-species` | `getTreeSpecies` | `infrastructure.tree_species` ordered by `heat_reduction_factor DESC` | Active |
| `GET` | `/api/v1/infra/climate-rules/:projectType` | `getClimateRules` | `climate.rules WHERE project_type = $1` | Active (not called by UI) |

### Environmental Telemetry & Files

| Method | Path | Handler | Upstream / Cache / Notes | Status |
|---|---|---|---|---|
| `GET` | `/api/v1/environmental/data` | `getEnvironmentalData` | Query params: `variable`, `from`, `to`, `lat`, `lng`, `radius_km` (default 10), `limit` (default 100, max 500). No bounding box. Redis `env:data:*` (30s). | Active |
| `GET` | `/api/v1/environmental/summary` | `getEnvironmentalSummary` | SQL `GROUP BY variable` (count, avg, min, max, latest). Redis `env:summary` (60s). | Active (not called by UI) |
| `POST` | `/api/v1/files/upload` | `upload.single("file")`, `uploadFile` | Multer disk upload (25MB max, `./uploads`). Sends first 16 KB to ML `POST /internal/documents/analyze` (4s). Inserts `environmental.uploaded_files`. | Active |
| `GET` | `/api/v1/files` | `listFiles` | Lists `environmental.uploaded_files` | Active |
| `DELETE` | `/api/v1/files/:id` | `deleteFile` | Deletes row from DB and file from disk | Active |

### Official Decision Chat

| Method | Path | Handler | Upstream ML | Status |
|---|---|---|---|---|
| `POST` | `/api/v1/chat` | `handleChatMessage` | Appends latest 10 uploaded filenames → `POST /api/v1/decision/chat` (15s) | Active |
| `POST` | `/api/v1/decision/chat` | `handleChatMessage` | Alias of `POST /api/v1/chat` | Active |

### Legacy Scenarios, Recommendations & Decision Pipeline

| Method | Path | Handler | Upstream ML / Notes | Status |
|---|---|---|---|---|
| `GET` | `/api/v1/scenarios` | `listScenarios` | `scenarios.scenarios`, Redis `scenarios:list` (60s) | Legacy |
| `POST` | `/api/v1/scenarios` | `createScenario` | Inserts scenario (note: validated `region` polygon is currently dropped on insert), invalidates cache | Legacy |
| `GET` | `/api/v1/scenarios/:id` | `getScenario` | Single scenario, Redis `scenarios:{id}` (60s) | Legacy |
| `POST` | `/api/v1/scenarios/:id/simulate` | `simulateScenario` | `POST /scenario-engine/simulate` (10s) | Legacy (calls stub) |
| `POST` | `/api/v1/scenarios/simulate` | `simulateCustomScenario` | `POST /scenario-engine/simulate` (10s) | Legacy (calls stub) |
| `GET` | `/api/v1/recommendations` | `listRecommendations` | `decisions.recommendations` (`LIMIT 20`) | Legacy |
| `POST` | `/api/v1/recommendations/generate` | `generateRecommendation` | `POST /optimization/recommend` *(no timeout)*, saves result | Legacy (calls stub) |
| `GET` | `/api/v1/recommendations/:id` | `getRecommendation` | Single recommendation | Legacy |
| `POST` | `/api/v1/decision/recommend` | inline | `POST /optimization/recommend` (10s) | Legacy (calls stub) |
| `POST` | `/api/v1/decision/pipeline` | inline | `POST /api/v1/decision/pipeline` (15s) | Legacy |

---

## 2. FastAPI ML Service (`http://localhost:8000`)

### Health & PCMC Infrastructure (`/api/v1/infra`)

| Method | Path | Schema / Handler | Status |
|---|---|---|---|
| `GET` | `/health` | `health_check` | Active |
| `POST` | `/api/v1/infra/analyze` | `InfraRequestInput` → `run_pipeline` (6-stage LangGraph) | Active |
| `POST` | `/api/v1/infra/parse` | `InfraRequestInput` → `PCMCNLPParser.parse` | Active |
| `POST` | `/api/v1/infra/simulate` | `SimulateInput` → `generate_candidates` + `explain_candidate` | Active |
| `GET` | `/api/v1/infra/tree-species` | `load_tree_species_catalog` (`infrastructure.tree_species`) | Active |
| `GET` | `/api/v1/infra/climate-rules/{project_type}` | Direct `climate.rules` lookup (`404` if missing) | Active |

#### PCMC Pareto alternatives

The optimizer compares the finite estimates after existing project/budget filtering:
minimize `estimated_cost_crores` and signed `flood_risk_change_pct` (negative is
a reduction), maximize `heat_reduction_c` and `traffic_change_pct`. A design
dominates another only if it is no worse on every objective and strictly
better on at least one. Missing or non-finite objective estimates are excluded
rather than treated as zero. Identical objective vectors keep one design
(highest weighted score, then title and canonical design data).

The recommendation has the highest weighted score among distinct frontier
members. If the frontier is larger than three, additional options maximize
their minimum Euclidean distance to already selected options after min-max
normalization over frontier objectives. Ties use the same weighted ranking
and stable design key. The selected designs are returned in weighted rank
order. A flood risk increase earns no positive flood mitigation score.
The frontier is relative to the evaluated designs and these four objectives,
not a guarantee of municipal compliance or globally optimal engineering.

Each ML-service analyze/simulate candidate includes a `pareto` object:

- `is_optimal`: true for a returned nondominated design.
- `frontier_size`: number of distinct complete nondominated objective vectors,
  including those not returned in the shortlist.
- `deltas_vs_recommended`: signed raw-unit difference (candidate minus
  recommendation) for each of the four objective fields; percentages are
  percentage-point differences, not relative percent changes.

The existing candidate brief includes the frontier size and trade-offs, so
the information also survives in saved Express analysis briefs without a
database migration. The simulation gateway forwards the structured object;
persisted Express history does not store the structured Pareto metadata.
There may be zero, one, two or three candidates; dominated options are never
used as padding.

### RAG, Tool Registry & Research Agent *(direct on `:8000`, not yet proxied via Express)*

| Method | Path | Schema / Purpose | Status |
|---|---|---|---|
| `GET` | `/api/v1/rag/status` | RAG stats + `check_llm_status()` | Active |
| `GET` | `/api/v1/rag/sources` | List all indexed sources | Active |
| `DELETE` | `/api/v1/rag/sources/{source_id}` | Delete source & rebuild FAISS index | Active |
| `POST` | `/api/v1/rag/query` | `RAGQueryRequest` (`query`, `k=4`, optional `source_types`) | Active |
| `POST` | `/api/v1/rag/ingest/url` | `IngestURLRequest` (SSRF-guarded HTML/PDF/JSON fetch → index) | Active |
| `POST` | `/api/v1/rag/ingest/web` | `IngestWebSearchRequest` (DuckDuckGo + optional full-page fetch) | Active |
| `POST` | `/api/v1/rag/ingest/wikipedia` | `IngestWikiRequest` (Wikipedia summary API → index) | Active |
| `POST` | `/api/v1/rag/ingest/arxiv` | `IngestArxivRequest` (arXiv Atom API → index) | Active |
| `POST` | `/api/v1/rag/ingest/text` | `IngestTextRequest` (raw text ≥ 20 chars → index) | Active |
| `POST` | `/api/v1/rag/seed` | Re-index Postgres rules, tree species, historical projects, uploaded files | Active |
| `GET` | `/api/v1/tools` | Metadata for all 11 LangChain tools | Active |
| `POST` | `/api/v1/tools/call` | `ToolCallRequest` (`tool_name`, `args`) | Active |
| `POST` | `/api/v1/agent/research` | `AgentResearchRequest` → compiled LangGraph research agent | Active |

### Decision, Chat & Document Analysis (`decision_api.py`)

| Method | Path | Schema / Behavior | Status |
|---|---|---|---|
| `POST` | `/api/v1/decision/chat` | `ChatDecisionRequest` (incl. `use_web_research`) → `ChatDecisionService` (LangGraph agent for research/live queries; otherwise DB + FAISS RAG + Ollama primary, optional legacy Nugen AI & deterministic fallback) | Active |
| `POST` | `/api/v1/chat` | Alias of `/api/v1/decision/chat` | Active |
| `POST` | `/internal/documents/analyze` | `DocumentAnalysisRequest` → `DocumentIntelligenceService` (also auto-indexes summary & text excerpt into FAISS RAG) | Active |
| `POST` | `/api/v1/decision/pipeline` | `FullPipelineRequest` → chains legacy MVP services + static reasoning string | Legacy |
| `POST` | `/scenario-engine/simulate` | `SimulateScenarioRequest` → hardcoded keyword-branched simulation dict | Stub |
| `POST` | `/optimization/recommend` | `RecommendRequest` → hardcoded Option D recommendation dict | Stub |

### Internal Legacy MVP Endpoints (`/internal/*`)

| Method | Path | Service | Status |
|---|---|---|---|
| `POST` | `/internal/analysis` | `analysis_service.analyze_climate_problem` | Stub |
| `POST` | `/internal/query/understand` | `query_understanding_service.understand_query` | Legacy |
| `GET` | `/internal/environmental-data?region=...` | `EnvironmentalDataService` | Legacy |
| `POST` | `/internal/environmental-analysis/prepare` | `understand_query` + `EnvironmentalDataService` | Legacy |
| `POST` | `/internal/risk-analysis/analyze` | `risk_analysis_service.analyze_risk` | Legacy |
| `POST` | `/internal/scenario-engine/generate` | `scenario_engine_service.generate_scenarios` | Legacy (mock) |
| `POST` | `/internal/optimization/optimize` | `optimization_service.optimize` | Legacy (mock) |

---

## 3. Quick cURL Examples

```bash
# Analyze a new PCMC infrastructure proposal via Express
curl -X POST http://localhost:4000/api/v1/infra/analyze \
  -H "Content-Type: application/json" \
  -d '{"raw_request": "Widen the 2.5 km road between Nigdi and Akurdi with trees, budget 25 crore, 18 months", "officer_name": "PCMC Officer"}'

# Run the multi-tool LangGraph research agent directly on FastAPI
curl -X POST http://localhost:8000/api/v1/agent/research \
  -H "Content-Type: application/json" \
  -d '{"query": "Current weather and flood risk near Wakad plus best shade trees for UHI reduction", "region": "PCMC Municipal Area"}'

# Check RAG index & open-source LLM status
curl http://localhost:8000/api/v1/rag/status
```

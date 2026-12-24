# Module & Function Reference

A complete file-by-file map of every source module in the repository, what it does, its key classes/functions, and how it connects to other modules.

---

## Layer 1: Database (`infra/db/init/`)

| File | Responsibility | Key Objects |
|---|---|---|
| [01_init.sql](../infra/db/init/01_init.sql) | Base spatial DB schema, extensions, and MVP flood case-study seed data | Extensions: `postgis`, `postgis_topology`, `pg_trgm`, `uuid-ossp`. Schemas: `environmental`, `scenarios`, `decisions`. Tables: `environmental.data_points`, `environmental.uploaded_files`, `scenarios.scenarios`, `decisions.recommendations`. Seeds 13 sensor readings, 4 scenarios (Options A–D), 1 recommendation. |
| [02_pcmc_infra.sql](../infra/db/init/02_pcmc_infra.sql) | PCMC infrastructure decision schema, views, and baseline catalog | Schemas: `projects`, `climate`, `infrastructure`. Tables: `projects.requests`, `projects.historical`, `infrastructure.tree_species`, `climate.rules`, `decisions.project_candidates`, `decisions.chosen`, `decisions.feedback`. Views: `decisions.v_request_recommendations`, `decisions.v_prediction_accuracy`. Seeds 8 tree species, 6 climate rules, 10 historical projects (2019–2024). |

---

## Layer 2: Express API Gateway (`apps/api-express/src/`)

TypeScript Express gateway acting as the single backend entry point for the web app. Uses `pg` for Postgres, `ioredis` for caching, `multer` for uploads, `zod` for validation, and `pino` for logging.

### Bootstrap, Config & Shared Types

| File | Exports / Functions | Purpose |
|---|---|---|
| [src/index.ts](../apps/api-express/src/index.ts) | `bootstrap()`, `shutdown(signal)` (internal) | Connects Redis, verifies Postgres (`checkDbConnection()`), starts HTTP server on `env.PORT`, handles `SIGTERM`/`SIGINT` graceful shutdown (closes HTTP server & Redis). |
| [src/app.ts](../apps/api-express/src/app.ts) | `createApp()` | Builds Express app with middleware order: `express-async-errors`, `helmet`, `cors`, `express.json(1mb)`, `express.urlencoded`, `requestLogger`, `rateLimiter`, `router`, 404 handler, `errorHandler`. |
| [src/config/env.ts](../apps/api-express/src/config/env.ts) | `env`, `type Env` | Loads `.env` via `dotenv/config` and Zod-validates `NODE_ENV`, `PORT`, `DATABASE_URL`, `REDIS_URL`, `ML_SERVICE_URL`, `NUGEN_API_KEY`, `NUGEN_BASE_URL`, `CORS_ORIGINS`, `RATE_LIMIT_WINDOW_MS`, `RATE_LIMIT_MAX`. |
| [src/config/logger.ts](../apps/api-express/src/config/logger.ts) | `logger` | Pino structured logger (`info` in prod, `debug` otherwise, ISO timestamps). |
| [src/config/redis.ts](../apps/api-express/src/config/redis.ts) | `redis` | `ioredis` client (`lazyConnect: true`, `maxRetriesPerRequest: 3`, ready check enabled). |
| [src/db/pool.ts](../apps/api-express/src/db/pool.ts) | `pool`, `checkDbConnection()` | `pg.Pool` (`max: 10`, idle 30s, connect timeout 5s) + `SELECT 1` probe. |
| [src/types/index.ts](../apps/api-express/src/types/index.ts) | `HealthStatus`, `ApiResponse<T>` *(unused)*, `PaginationQuery` *(unused)* | Shared response/health TypeScript interfaces. |

### Middleware & Routing

| File | Exports / Functions | Purpose |
|---|---|---|
| [src/middleware/errorHandler.ts](../apps/api-express/src/middleware/errorHandler.ts) | `AppError(statusCode, message, code?)`, `errorHandler` | Converts `ZodError` → `422`, `AppError` → its status code, unexpected errors → logged `500`. |
| [src/middleware/rateLimiter.ts](../apps/api-express/src/middleware/rateLimiter.ts) | `rateLimiter` | Global `express-rate-limit` middleware (in-memory store, `RATE_LIMIT_MAX` per `RATE_LIMIT_WINDOW_MS`). |
| [src/middleware/requestLogger.ts](../apps/api-express/src/middleware/requestLogger.ts) | `requestLogger` | `pino-http` request/response logger bound to `logger`. |
| [src/routes/index.ts](../apps/api-express/src/routes/index.ts) | default `router` | Registers all 29 HTTP routes, plus inline handlers for `GET /api/v1/regions` (hardcoded `pune-pcmc` with live DB sensor/historical counts), `POST /api/v1/decision/recommend`, and `POST /api/v1/decision/pipeline`. |

### Controllers

| File | Exported Handlers | DB / Redis / Upstream Calls |
|---|---|---|
| [health.controller.ts](../apps/api-express/src/controllers/health.controller.ts) | `getHealth` | Probes `pool.query("SELECT 1")` and `redis.ping()`. |
| [environmental.controller.ts](../apps/api-express/src/controllers/environmental.controller.ts) | `getEnvironmentalData`, `getEnvironmentalSummary` | Validates query params with Zod (`variable`, `from`, `to`, `lat`, `lng`, `radius_km`, `limit`). Queries `environmental.data_points` (`ST_AsGeoJSON`, optional `ST_DWithin`). Caches in Redis keys `env:data:*` (30s) and `env:summary` (60s). |
| [scenarios.controller.ts](../apps/api-express/src/controllers/scenarios.controller.ts) | `listScenarios`, `getScenario`, `createScenario`, `simulateScenario`, `simulateCustomScenario` | CRUD on `scenarios.scenarios` with Redis cache (`scenarios:list`, `scenarios:{id}`, 60s TTL, invalidated on create). Proxies simulation to ML `POST /scenario-engine/simulate` (10s timeout). |
| [recommendations.controller.ts](../apps/api-express/src/controllers/recommendations.controller.ts) | `generateRecommendation`, `getRecommendation`, `listRecommendations` | Reads `scenarios.scenarios`, calls ML `POST /optimization/recommend`, stores result in `decisions.recommendations`. |
| [files.controller.ts](../apps/api-express/src/controllers/files.controller.ts) | `upload` (multer, 25MB limit, saves to `./uploads`), `uploadFile`, `listFiles`, `deleteFile` | Reads first 16 KB of uploaded file, sends snippet to ML `POST /internal/documents/analyze` (4s timeout, static fallback), saves metadata to `environmental.uploaded_files`. Deletes DB row and disk file on `DELETE`. |
| [chat.controller.ts](../apps/api-express/src/controllers/chat.controller.ts) | `handleChatMessage` | Loads latest 10 `environmental.uploaded_files` names from DB and proxies to ML `POST /api/v1/decision/chat` (15s timeout). Mounted on both `/api/v1/chat` and `/api/v1/decision/chat`. |
| [infra.controller.ts](../apps/api-express/src/controllers/infra.controller.ts) | `analyzeInfraRequest`, `listInfraRequests`, `getInfraRequest`, `approveInfraRequest`, `deleteInfraRequest`, `listHistoricalProjects`, `parseInfraRequest`, `simulateInfra`, `getTreeSpecies`, `getClimateRules` | Core PCMC controller. `analyzeInfraRequest` calls ML `/api/v1/infra/analyze` (30s), then transactionally persists `projects.requests` (deduplicating matching unapproved requests) and `decisions.project_candidates`. `approveInfraRequest` transactionally inserts `decisions.chosen` and sets `status='approved'`. `listHistoricalProjects`, `getTreeSpecies`, and `getClimateRules` query Postgres directly. |

---

## Layer 3: FastAPI ML Service (`apps/ml-service/app/`)

### Core Infrastructure

| File | Key Symbols | Purpose |
|---|---|---|
| [main.py](../apps/ml-service/app/main.py) | `app` | FastAPI app (`Climate Intelligence Engine`, `v0.1.0`), permissive `CORSMiddleware`, registers all 11 routers. No lifespan hooks. |
| [db.py](../apps/ml-service/app/db.py) | `get_database_url()`, `get_db_cursor()`, `query_all(sql, params)`, `query_one(sql, params)` | Synchronous `psycopg2` helper returning `RealDictCursor` rows as dicts. Opens and closes a new connection per query (no pool). |
| [repositories/environmental_data_repository.py](../apps/ml-service/app/repositories/environmental_data_repository.py) | `EnvironmentalDataRepository.get_data_for_region(region)` | Legacy repository querying `environmental.data_points` (`rainfall`, `water_level`) and `projects.historical` (mapped to `HistoricalFloodRecord`). Ignores `region` filter; hardcodes `land_use`, `drainage`, and `elevation`. |

### Route Modules (`app/api/routes/`)

| File | Prefix | Handlers |
|---|---|---|
| [health.py](../apps/ml-service/app/api/routes/health.py) | *(none)* | `health_check()` → `GET /health` |
| [pcmc_infra.py](../apps/ml-service/app/api/routes/pcmc_infra.py) | `/api/v1/infra` | `analyze_request`, `parse_request`, `simulate`, `get_tree_species`, `get_climate_rules` (queries `climate.rules` directly) |
| [rag_tools.py](../apps/ml-service/app/api/routes/rag_tools.py) | *(none)* | `rag_status`, `list_rag_sources`, `delete_rag_source`, `query_rag`, `ingest_url`, `ingest_web_search`, `ingest_wikipedia`, `ingest_arxiv`, `ingest_text`, `seed_rag_from_db`, `list_tools`, `execute_tool`, `agent_research` (+ 8 inline Pydantic request schemas) |
| [decision_api.py](../apps/ml-service/app/api/routes/decision_api.py) | *(none)* | `simulate_scenario` (stub), `recommend_optimization` (stub), `execute_full_decision_pipeline` (legacy MVP chain), `handle_decision_chat` (dual-mounted), `analyze_uploaded_document` (+ 3 inline Pydantic schemas) |
| [analysis.py](../apps/ml-service/app/api/routes/analysis.py) | `/internal/analysis` | `create_analysis` → mock `analyze_climate_problem` |
| [query.py](../apps/ml-service/app/api/routes/query.py) | `/internal/query` | `understand_official_query` → `understand_query` |
| [environmental_data.py](../apps/ml-service/app/api/routes/environmental_data.py) | `/internal/environmental-data` | `get_environmental_data(region)` → `EnvironmentalDataService` |
| [environmental_analysis.py](../apps/ml-service/app/api/routes/environmental_analysis.py) | `/internal/environmental-analysis` | `prepare_environmental_analysis` → `understand_query` + `EnvironmentalDataService` |
| [risk_analysis.py](../apps/ml-service/app/api/routes/risk_analysis.py) | `/internal/risk-analysis` | `analyze_environmental_risk` → `risk_analysis_service` |
| [scenario_engine.py](../apps/ml-service/app/api/routes/scenario_engine.py) | `/internal/scenario-engine` | `generate_scenarios` → `scenario_engine_service` |
| [optimization.py](../apps/ml-service/app/api/routes/optimization.py) | `/internal/optimization` | `optimize_scenarios` → `optimization_service` |

### Schemas (`app/schemas/`)

| File | Pydantic Models / Enums |
|---|---|
| [pcmc_infra.py](../apps/ml-service/app/schemas/pcmc_infra.py) | `InfraRequestInput`, `WeightOverride`, `SimulateInput` (budgets in **INR Crores**) |
| [query.py](../apps/ml-service/app/schemas/query.py) | `ProblemType` enum, `QueryUnderstandingRequest`, `StructuredQuery`, `QueryUnderstandingResponse` |
| [environmental_data.py](../apps/ml-service/app/schemas/environmental_data.py) | `RainfallRecord`, `WaterLevelRecord`, `LandUseData`, `DrainageData`, `ElevationData`, `HistoricalFloodRecord`, `EnvironmentalDataset` |
| [environmental_analysis.py](../apps/ml-service/app/schemas/environmental_analysis.py) | `QueryWithEnvironmentalData` |
| [risk_analysis.py](../apps/ml-service/app/schemas/risk_analysis.py) | `RiskLevel` enum, `RiskFactor`, `RiskAnalysisRequest`, `RiskAnalysisResult`, `RiskAnalysisResponse` |
| [scenario.py](../apps/ml-service/app/schemas/scenario.py) | `InterventionType` enum, `Scenario`, `ScenarioGenerationRequest`, `ScenarioGenerationResponse` |
| [optimization.py](../apps/ml-service/app/schemas/optimization.py) | `OptimizationRequest`, `OptimizedCombination`, `OptimizationResponse` |
| [analysis.py](../apps/ml-service/app/schemas/analysis.py) | `AnalysisRequest`, `Intervention`, `AnalysisResponse` |

*(Note: `ChatMessagePayload`, `ChatDecisionRequest`, `ChatDecisionResponse` live in `chat_decision_service.py`; `DocumentAnalysisRequest`, `DocumentAnalysisResponse` live in `document_intelligence_service.py`.)*

### Services (`app/services/` — All 17 Files)

#### A. Active PCMC Infrastructure & Open-Source AI Services

| File | Role | Key Classes, Functions & Logic | External / Fallback |
|---|---|---|---|
| [pcmc_langgraph_workflow.py](../apps/ml-service/app/services/pcmc_langgraph_workflow.py) | 6-stage compiled LangGraph decision pipeline | `PipelineState`, `_build_pipeline_graph()`, `stage_parse`, `stage_enrich_external_tools`, `stage_rag_retrieve`, `stage_web_rag_enrich` (conditional), `stage_climate_rules`, `stage_optimize_and_model`, `stage_explain_and_brief`, `run_pipeline()`. Orchestrates NLP parse → GIS/PostGIS/Open-Meteo → RAG (+ web enrich) → DB climate rules → optimizer → explainer + optional LLM summary. | LangGraph, PostGIS, Open-Meteo, RAG, `llm_provider`. Falls back to template summary if LLM offline. |
| [pcmc_nlp_parser.py](../apps/ml-service/app/services/pcmc_nlp_parser.py) | Regex/keyword project request parser | `ParsedRequest`, `PCMCNLPParser` (`get_parser()`): `parse()`, `_extract_project_type()` (6 types), `_extract_location()` (25 PCMC locations), `_extract_budget()`, `_extract_deadline()`, `_extract_width()`, `_extract_green_infra()`, `_extract_constraints()`. | Pure Python (`re`), no external APIs. |
| [pcmc_estimator.py](../apps/ml-service/app/services/pcmc_estimator.py) | Parametric civil engineering cost & climate estimator | `PCMCEstimator` (`get_estimator()`): `estimate_road`, `estimate_metro`, `estimate_drainage`, `estimate_park`, `estimate_bridge`, `estimate_water_line`, `estimate_general` (`site`/`corridor`), `estimate()` dispatcher. Computes capex (Cr), permeable area/cost, tree count, CO₂ offset, cooling (°C), traffic (%), flood risk (%). | Pure math. See [CONTRIBUTING.md](../CONTRIBUTING.md#known-quirks-bugs--tech-debt) for permeable paving unit bug. |
| [pcmc_optimizer.py](../apps/ml-service/app/services/pcmc_optimizer.py) | Weighted multi-objective candidate generator & ranker | `load_tree_species_catalog()` (queries `infrastructure.tree_species`), `_find_species()`, `generate_candidates()`. Evaluates preset/grid designs per project type via `PCMCEstimator`, filters against budget ceiling (`road` >1.15×, `park` >1.2×), computes weighted scores, filters dominated and equal objective vectors, then returns up to three diverse nondominated designs. | Postgres (`infrastructure.tree_species`). |
| [pcmc_ai_explainer.py](../apps/ml-service/app/services/pcmc_ai_explainer.py) | Plain-language candidate brief generator | `PCMCAIExplainer` (`get_explainer()`): `explain_candidate()` (project-type templates + outcome metrics + budget headroom/phasing note + Pareto trade-offs), `generate_summary()`. | Pure Python templates (no LLM call despite name). |
| [pcmc_external_tools.py](../apps/ml-service/app/services/pcmc_external_tools.py) | GIS, benchmarks, tree cooling model, Open-Meteo client & 11-tool LangChain registry | Constants: `PCMC_GIS_REGISTRY` (10 landmarks), `PCMC_BENCHMARKS`, `SPECIES_DB` (4 species). Classes: `PCMCMapTool` (`map_tool`: `resolve_location`, `compute_corridor_metrics` via Haversine), `PCMCWebDataTool` (`web_tool`), `PCMCTreeHeatModelTool` (`heat_tool`: `compute_heat_mitigation`), `OpenMeteoLiveTool` (`open_meteo_tool`: `get_weather_and_flood`, `get_air_quality`). Registry helpers: `build_langchain_tools()`, `get_all_langchain_tools()`, `get_tool_registry_metadata()`, `call_tool_by_name()`. **11 tools:** `geocode_and_corridor`, `live_weather_and_flood`, `live_air_quality`, `web_search_internet`, `fetch_web_document`, `wikipedia_research`, `arxiv_research`, `rag_knowledge_search`, `postgis_sensor_query`, `climate_rules_lookup`, `tree_heat_cooling_model`. | OSM Nominatim, Open-Meteo Forecast/Flood/AQI, PostGIS, RAG. Falls back to PCMC registry / central centroid if Nominatim fails. |
| [llm_provider.py](../apps/ml-service/app/services/llm_provider.py) | Unified open-source LLM connector | `get_ollama_base_url()`, `get_ollama_model()`, `check_llm_status()` (15s TTL cache), `get_chat_model()` (`ChatOllama`), `invoke_open_source_llm()` (supports Ollama and OpenAI-compatible HTTP `/chat/completions`, keeps last 6 history turns). | Ollama / vLLM / LM Studio / llama.cpp. Clean `None` / `deterministic_fallback` when offline. |
| [rag_pipeline.py](../apps/ml-service/app/services/rag_pipeline.py) | Persistent free/open-source RAG engine | SSRF-checked URL & search helpers: `_is_safe_public_url()`, `_extract_html_text()`, `extract_pdf_text()`, `fetch_url_content()`, `search_duckduckgo()`, `search_wikipedia()`, `search_arxiv()`. `FastEmbedLangChainEmbeddings`. `ClimateRAGPipeline` (`get_rag_pipeline()`, thread-safe singleton with `RLock`): chunking (`750/120`), `ingest_text`, `ingest_url`, `ingest_web_search`, `ingest_wikipedia`, `ingest_arxiv`, `seed_from_postgres()` (rules, tree species, historical projects, uploaded files), `retrieve()`, `list_sources()`, `delete_source()`, `stats()`. Persists to `RAG_INDEX_DIR` (`faiss/`, `chunks.jsonl`, `sources.json`). | Embedding fallback chain: Ollama → FastEmbed+FAISS → scikit-learn TF-IDF. HTML fallback: BeautifulSoup → regex. Auto-seeds from Postgres if empty. |
| [agent_research_graph.py](../apps/ml-service/app/services/agent_research_graph.py) | Multi-tool LangGraph climate research & RAG agent | `ResearchAgentState`, `_deterministic_plan()`, `node_plan_tools()`, `node_execute_tools()`, `route_after_tools()`, `node_web_rag_enrich()`, `node_synthesize()`, `_build_research_graph()`, `run_research_agent()`. | LangGraph, `llm_provider`, all 11 tools from `pcmc_external_tools`, `rag_pipeline`. Deterministic planning & Markdown synthesis fallback when LLM offline. |
| [chat_decision_service.py](../apps/ml-service/app/services/chat_decision_service.py) | DB, RAG & agent-grounded official chat assistant | `ChatMessagePayload`, `ChatDecisionRequest` (incl. `use_web_research`), `ChatDecisionResponse` (incl. `sources`, `tools_used`, `llm_mode`), `ChatDecisionService`: `_load_db_context()`, `_try_nugen_ai()`, `process_chat_message()`. Routes research/weather/web queries to `run_research_agent()`; otherwise retrieves top 3 FAISS RAG passages and invokes `invoke_open_source_llm()`. | Primary: LangGraph agent + FAISS RAG + Ollama (`llm_provider`). Fallbacks: optional legacy Nugen AI (`NUGEN_API_KEY`) → deterministic keyword-routed Markdown. |
| [document_intelligence_service.py](../apps/ml-service/app/services/document_intelligence_service.py) | Uploaded file metadata inspector & RAG auto-indexer | `DocumentAnalysisRequest`, `DocumentAnalysisResponse` (`rag_indexed`, `rag_source_id`), `DocumentIntelligenceService`: `analyze_document()`, `_analyze_geospatial()` (GeoJSON `FeatureCollection`), `_analyze_tabular_csv()`, `_index_in_rag()` (ingests summary + printable excerpt up to 12,000 chars for non-PDF/spreadsheet files). | Pure Python (`json`) + `rag_pipeline.ingest_text()`. PDF/Excel register metadata only (no binary text extraction). |

#### B. Legacy / MVP Mock Services

| File | Role | Key Symbols & Notes |
|---|---|---|
| [query_understanding_service.py](../apps/ml-service/app/services/query_understanding_service.py) | Rule-based query parser (still used by `chat_decision_service.py`) | `normalize_text`, `extract_problem_type`, `extract_region`, `extract_budget` (expects full words `crore`/`lakh`), `extract_priorities`, `calculate_confidence`, `understand_query`. |
| [environmental_data_service.py](../apps/ml-service/app/services/environmental_data_service.py) | Thin wrapper over `EnvironmentalDataRepository` | `EnvironmentalDataService.get_environmental_data(region)` (validates non-empty region). |
| [risk_analysis_service.py](../apps/ml-service/app/services/risk_analysis_service.py) | Weighted flood risk scorer (mock for non-flood) | `RiskAnalysisService` (`risk_analysis_service`): weights drainage pressure (0.35), flood history (0.25), blocked drainage (0.15), impervious % (0.15), coverage gap (0.10). Other problem types return unimplemented `risk_score=0`. |
| [scenario_engine_service.py](../apps/ml-service/app/services/scenario_engine_service.py) | 7 hardcoded flood intervention scenarios | `ScenarioEngineService` (`scenario_engine_service`): `generate_scenarios()`, `_generate_flooding_scenarios()`, `_filter_by_budget()`, `_generate_general_scenarios()`. Flags `is_mock_data=True`. |
| [optimization_service.py](../apps/ml-service/app/services/optimization_service.py) | Combinatorial 1–3 scenario subset optimizer | `OptimizationService` (`optimization_service`): `optimize()`, `_calculate_combined_metrics()` (diminishing-return union `1 - ∏(1 - r_i)`), `_apply_priority_adjustments()`, `_normalize_weights()`. Flags `is_mock_data=True`. |
| [analysis_service.py](../apps/ml-service/app/services/analysis_service.py) | Hardcoded 3-option flood analysis | `analyze_climate_problem(request)`: ignores `request.problem`, returns static Drainage/Wetland/Permeable options. |

---

## Layer 4: Next.js Web Dashboard (`apps/web/src/`)

Single-route client-tabbed app using **Next.js 16**, **React 19**, **Tailwind CSS v4**, **Leaflet** (CartoDB light/dark tiles), **Recharts**, **Lucide Icons**, and **react-markdown** (`remark-gfm`). All API calls go through Express (`:4000`).

### App Router (`src/app/`)

| File | Purpose |
|---|---|
| [layout.tsx](../apps/web/src/app/layout.tsx) | `RootLayout`: loads `IBM Plex Mono`, `IBM Plex Sans`, and `Newsreader` from Google Fonts and sets page metadata. |
| [globals.css](../apps/web/src/app/globals.css) | Tailwind v4 config, light/dark CSS custom properties (`--color-notion-*`, accent `#1e4636`/`#c5ddcf`), utility/component classes (`.panel`, `.field`, `.btn-primary`, `.btn-quiet`, `.nav-item`, etc.). |
| [page.tsx](../apps/web/src/app/page.tsx) | `Home` client shell managing `activeTab` (`infra`, `matrix`, `simulator`, `gis`, `chat`, `history`), `recentProjects`, `activeProject`, `analyzeMode` (`new`/`existing`), approval, deletion, refresh, and chat handoff (`chatInitialPrompt`). Loads `infraApi.listRequests()` on mount. |

### Components (`src/components/` — All 9 Actively Used)

| File | Component | What It Does & API Calls |
|---|---|---|
| [Navbar.tsx](../apps/web/src/components/Navbar.tsx) | `Navbar` | Responsive sidebar/top bar with 5 main nav tabs (`Analyze`, `Compare`, `Simulate`, `Map`, `Assistant`), `History` link, active proposal summary, and light/dark class toggle (in-memory). |
| [InfraRequestForm.tsx](../apps/web/src/components/InfraRequestForm.tsx) | `InfraRequestForm` (+ `ProjectDetailCard`) | Dual-mode header/composer: in `existing` mode displays saved brief + "Duplicate & edit" / "New project"; in `new` mode provides 4 quick-fill presets, free-text request input, officer name, file upload (`.pdf,.geojson,.json,.csv,.xlsx,.xls,.kml,.txt`; client-side prefills `.txt`/`.md` ≤100 KB), saved-project switcher dropdown with hover preview. Calls `climateApi.uploadFile`, `climateApi.deleteFile`, `infraApi.analyze`. |
| [InfraResultDashboard.tsx](../apps/web/src/components/InfraResultDashboard.tsx) | `InfraResultDashboard` (+ `MetricBar`, `CandidateCard`, `TradeoffRadar`) | Displays parsed request metadata, executive summary, applied climate rules, top 3 nearby sensors, 3 ranked expandable/focusable candidate cards (with approve action), and an interactive Recharts `RadarChart` comparing up to 3 candidates with click-to-isolate focus and a side-by-side trade-off delta readout. |
| [DecisionMatrix.tsx](../apps/web/src/components/DecisionMatrix.tsx) | `DecisionMatrix` | Dynamic side-by-side comparison table (hides zero-valued columns across candidates) with up to 8 sort keys (`default`, `cost`, `heat`, `flood`, `traffic`, `carbon`, `permeable`, `trees` — shown only when values differ), print trigger (`window.print()`), inline approve button, dynamic candidate inspector (including budget headroom), and "Ask Assistant about this option" handoff. |
| [ScenarioSimulator.tsx](../apps/web/src/components/ScenarioSimulator.tsx) | `ScenarioSimulator` | Interactive parametric sandbox: project category dropdown (broad models + 6 presets + custom), area/length/width/tree-strip/permeable-paving/budget sliders, 4 priority weight sliders (normalized to sum=1), clickable tree species cards, sticky live scorecard. Calls `infraApi.getTreeSpecies()` and 250ms debounced `infraApi.simulate()`. |
| [GeospatialMap.tsx](../apps/web/src/components/GeospatialMap.tsx) | `GeospatialMap` | Fetches `climateApi.getEnvironmentalData()` + `infraApi.getHistoricalProjects()`. Renders 4 KPI cards (peak rain, river stage, surface heat + UHI spread, AQI), layer toggles (`corridor`, `sensors`, `historical`, `hazards`), dynamic SSR-disabled `LeafletMap`, feature inspector panel, and 4 nearest sensors (Haversine). |
| [LeafletMap.tsx](../apps/web/src/components/LeafletMap.tsx) | `LeafletMap` (+ `InspectorItem`) | Leaflet map centered on PCMC `[18.61, 73.81]` zoom 12 using CartoDB `light_all`/`dark_all` tiles (switches automatically via `MutationObserver` on `<html>` class). Draws hazard influence circles, historical polylines, active corridor polyline + start/end markers, and color-coded sensor markers. |
| [OfficialChat.tsx](../apps/web/src/components/OfficialChat.tsx) | `OfficialChat` | GFM Markdown decision chat with starter prompt, clickable suggested follow-ups, copy button, file attachment strip, and `initialPrompt` handoff support. Calls `climateApi.getFiles()`, `climateApi.sendChatMessage()`, `climateApi.uploadFile()`, `climateApi.deleteFile()`. |
| [ProjectHistory.tsx](../apps/web/src/components/ProjectHistory.tsx) | `ProjectHistory` | Searchable, filterable tables (`all`, `proposals`, `completed`) for analyzed DB proposals (open/delete) and baseline completed PCMC projects (`infraApi.getHistoricalProjects()`). |

### Library Clients & Types (`src/lib/`)

| File | Exports | Notes |
|---|---|---|
| [api.ts](../apps/web/src/lib/api.ts) | `climateApi`: `getRegions` *(unused)*, `getFiles`, `uploadFile`, `deleteFile`, `sendChatMessage`, `getEnvironmentalData`, `getEnvironmentalSummary` *(unused)* | Uses `NEXT_PUBLIC_API_URL` (default `http://localhost:4000`). `apiFetch` has 15s timeout and unwraps `json.data ?? json`; `uploadFile`/`deleteFile` bypass `apiFetch` (no timeout). |
| [infra-api.ts](../apps/web/src/lib/infra-api.ts) | `infraApi`: `analyze`, `listRequests`, `deleteRequest`, `approveRequest`, `simulate`, `getTreeSpecies`, `getHistoricalProjects`, `getClimateRules` *(unused)* + interfaces (`InfraRequest`, `ParsedRequest`, `NearbySensor`, `DesignCandidate`, `AnalysisResult`, `TreeSpecies`, `HistoricalProject`, `SimulateInput`) | Uses `NEXT_PUBLIC_API_URL` (default `http://localhost:4000`). `requestJson` has no timeout and returns raw JSON. |
| [types.ts](../apps/web/src/lib/types.ts) | Active: `UploadedFile`, `ChatMessage`, `EnvironmentalDataPoint`. Only-unused-callers: `RegionInfo`, `EnvironmentalSummary`. Unused: `ScenarioOption`, `Scenario`, `ObjectiveWeights`, `SimulationResult`, `CustomSimulationResponse`, `DecisionRecommendation`, `ApiResponse`. | Shared TypeScript interfaces for `api.ts` and chat/map components. |

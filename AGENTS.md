# fundexpert

CLI and local web app that recommend a Turkish investment-fund portfolio from
TEFAS/BEFAS CSVs. CLI strings are Turkish; the web UI, code, and identifiers
are English.

## Running

```bash
# Interactive (questionary prompts)
.venv/Scripts/python.exe -m fundexpert.cli
# or after `pip install -e ".[dev,web]"`
fundexpert

# Web UI (FastAPI backend + Vite/React frontend)
# Start or reuse API :8000 and Vite :5173 (JSON status on stdout)
./scripts/run.ps1
# Ports taken? Pick others (or set FUNDEXPERT_API_PORT / FUNDEXPERT_UI_PORT); the Vite proxy follows the API port
./scripts/run.ps1 -ApiPort 8010 -UiPort 5183
# Manual (two terminals):
.venv/Scripts/python.exe -m uvicorn fundexpert.api:app --reload
cd frontend && npm run dev

# Let an LLM pick and weight the funds (needs OPENROUTER_API_KEY or OLLAMA_API_KEY)
.venv/Scripts/python.exe -m fundexpert.cli --llm openrouter
.venv/Scripts/python.exe -m fundexpert.cli --llm ollama --llm-model gpt-oss:120b

# Non-interactive (skip prompts, useful from Agent shell)
.venv/Scripts/python.exe -c "
from datetime import datetime
from fundexpert.data.loader import load_candidates_for_universe
from fundexpert.pipeline import run_pipeline, PipelineConfig
from fundexpert.ui import ensure_utf8_stdio
from fundexpert.config import DATA_ROOT
from fundexpert.render.table import render_portfolio

ensure_utf8_stdio()
u = 'tefas'
candidates = load_candidates_for_universe(u, DATA_ROOT)
config = PipelineConfig(
    universe=u, risk_level='medium', horizon='medium',
    volume_priority='medium', fee_priority='medium', momentum_priority='medium',
    n=8,
    now=datetime.now()
)
result = run_pipeline(candidates, config)
render_portfolio(result.weighted, result.header, news=result.hits_for_render or None, news_meta=result.news_meta)
"
```

`wt.exe` (Windows Terminal) cannot be launched from a non-interactive shell — invoke Python directly instead.

## Testing

```bash
./scripts/check.ps1
```

Smoke tests in `tests/test_smoke.py` read real CSVs from `data/`. GitHub Actions
runs `./scripts/check.ps1` on pull requests and `main`; those smoke tests skip
when the gitignored CSVs are absent. When working in a git worktree under
`.Agent/worktrees/`, junction the data dir in:

```powershell
New-Item -ItemType Junction -Path "<worktree>/data" -Target "<repo>/data"
```

## Pipeline

```
optional refresh.refresh_universe
  → tefas_export.download_web_export_bundle (three Tümü views plus one open-codes request)
  → validate_bundle + publish_bundle (immutable version + atomic current.json)
bundle.resolve_active_bundle (versioned current.json or validated legacy files)
  → loader.load_universe(getiri, buyukluk, yonetim)
  → merge.merge_universe (one universe per run; attributes canonical `kurucu` from the official fund-title prefix; `both` runs the pipeline twice and renders two portfolios)
  → fund_scope.filter_by_fund_scope (open-to-platform or all funds)
  → optional founder filter (TEFAS and BEFAS have separate canonical lists)
  → drop NaN applied_management_fee_pct
  → scoring.horizon.apply_horizon (averages return columns per horizon bucket)
  → scoring.score.score_candidates (weighted sum of R̂, V̂, 1−F̂, M̂; minus SRRI risk penalty; keeps per-signal contribution columns)
  → assign strategy bucket via select.strategy.bucket_from_names(fon_adi)
  → assign sector bucket via select.sector.sector_from_names(fon_adi)
  → (--news only) news.penalty.apply_negative_news_penalty (top-K Tavily query, −0.20 binary penalty per fund with hits; records `news_penalty`)
  → select.pick.pick_top (N picks, capped independently per strategy and named
    sector; default Balanced caps scale 2/3/4 for N=1–11/12–15/16–20, Strict stays
    at 2, Relaxed scales 3/4/5; "other" strategy and "diversified" sector are
    exempt; explicit numeric overrides win)
  → (selection_mode "llm" only) llm.picker.llm_pick (shortlist = top 3×N plus the quant picks → OpenRouter or Ollama Cloud JSON answer: codes, 5% weights, reasons; code checks shortlist, count, caps and weights, retries once with the errors, then fails closed with LLMError)
  → (selection_mode "quant", the default) select.weights.compute_weights (5% units, largest-remainder, 5% floor)
  → render.table.render_portfolio (footer lists G/H/Ü/M/−R/−N contributions; --news adds: header line summarising top-K/hits/picks-changed, 📰+(−0.20) markers on penalised picks, "portföyde kaldı" footer for surviving hits, "portföyden düşen" footer for funds the penalty pushed out)
  → history.store.save_run (CLI and successful POST /api/generate share ~/.fundexpert/runs; a write error is fail-soft and does not fail the run)
```

## Conventions

- **CSV ingestion**: TEFAS/BEFAS export files have a 3-row preamble (`skiprows=3`), UTF-8 BOM, comma decimal separator inside quoted strings. Column names are Turkish — see `loader.py` for the rename map.
- **Data bundles**: Treat `getiri.csv`, `buyukluk.csv`, and `yonetim ucreti.csv` as one acquisition. `validate_bundle` checks metadata, schemas, numeric values, exact code-set coverage, row counts, and a 30-minute timestamp window. `publish_bundle` writes an immutable version and atomically swaps `current.json`; every automated acquisition must publish only through this seam.
- **Automated refresh**: `tefas_export.py` calls the undocumented web-export transport used by the public TEFAS returns page. It is not an official API. Make exactly four requests per selected universe: the three required views with İşlem Durumu = Tümü (`islem` null), plus one `islem` 1 request that supplies the open fund codes for `islem_goren.csv`. Codes not shared by all three views are excluded from every staged file, up to 60 for TEFAS (closed funds often have no fee row) and 5 for BEFAS; the aligned files still share one code set and must meet row floors. Up to five open codes missing from the aligned set are dropped. Larger differences and all other transport/schema drift fail closed. The Tümü row floors (TEFAS 1500, BEFAS 350) reject an işlem-gören-only response, and an open-code response covering every aligned fund fails closed. Closed funds that report risk `-` or 0 get a blank risk (scored as 7); an invalid rating on an open fund still fails validation. `refresh_universe` skips an already-current local-day bundle unless forced; a bundle without open codes never counts as current. Web generation opts in with `refresh_data`; CLI uses `--refresh` or `--force-refresh`.
- **Fund scope**: Web requests choose `fund_scope` `open` (default) or `all`, and `GET /api/founders` and `POST /api/generate` filter by it through `fund_scope.filter_by_fund_scope` before founder filtering and scoring. `PipelineConfig.fund_scope` left as `None` (CLI, non-web callers) keeps `LEGACY_FUND_SCOPE`: open TEFAS funds, all BEFAS funds. Open codes live in the optional `islem_goren.csv` bundle file. A bundle without it serves only its universe's legacy scope, and any other scope fails closed with `FUND_SCOPE_UNAVAILABLE`.
- **Founder (`kurucu`) filter**: The exported CSVs omit `Kurucu`. `fundexpert/founders.py` holds the separate official TEFAS and BEFAS labels and deterministically attributes rows from normalized official fund-title prefixes (including known `PYŞ` aliases). API options must come from the active bundle through `GET /api/founders`, so clients cannot select a founder with zero current candidates. The CLI follows the same rule: it loads the bundle before the founder prompt and offers only the founders `available_founders` reports for its scope. Apply the filter before cleaning/scoring and reset it when the universe changes.
- **Legacy compatibility**: Flat `data/<universe>/*.csv` files remain valid until the first versioned bundle is published. Never silently use cached candidates if the active bundle is missing or invalid.
- **Risk** = SRRI scale 1–7 (column `Fonun Risk Değeri` → `risk`).
- **Score** = base ∈ [0,1] minus risk penalty; can go slightly negative.
- **Strategy bucket** is derived from the fund name keyword using `fundexpert/rules.json`, *not* `umbrella_type` (Şemsiye Fon Türü) — Şemsiye is too coarse (Serbest/Katılım umbrellas span multiple strategies). See `select/strategy.py`.
- **Sector bucket** is also derived from the fund name (`select/sector.py`) using `rules.json` and capped independently from strategy. Without it, multiple sector-themed funds (e.g. 5 different TEKNOLOJİ funds across HİSSE/FON SEPETİ/DEĞİŞKEN strategies) can satisfy the strategy cap while still producing a single-sector portfolio. Funds without a sector keyword fall to `"diversified"` and are exempt from the sector cap. Add new sector keywords as new sectors show up in real picks.
- **Selection-rule editor**: The local web UI edits ordered strategy, sector, and exclusion rules through `GET/PUT /api/selection-rules`. Treat user keywords as case-insensitive plain text: `utils/rules.py` Turkish-uppercases strategy and sector keywords on load and matches them exactly against Turkish-uppercased names, while dotted İ and dotless I stay distinct letters. Preserve first-match ordering, validate blanks/duplicates/category slugs, and atomically replace `fundexpert/rules.json`. Never expose or overwrite `cleanup_rules` through this UI. Clear the process-local rule caches after a successful save and rebuild from the existing data snapshot without forcing a data refresh.
- **Build-plugin profile editor**: The local web UI manages the complete English `fund-expert:build-fund-portfolio` schema through `GET/PUT /api/build-profile`. Read and atomically replace the same personal `profiles/default.json` resolved from `FUND_EXPERT_STATE_DIR` or `~/Documents/Codex/Fund Expert`; validate every field and 5%-allocation feasibility before saving. This is separate from frontend `DEFAULT_CONFIG`, and saving it must never trigger portfolio generation.
- **Validation**: Intermediate pipeline steps (Scored, Weighted) are validated against `pandera` schemas in `fundexpert/schemas.py` when `PipelineConfig.validate_schemas=True`; real-data smoke tests enable it.
- **Weights** are integer multiples of 5%, every selected fund gets ≥5%, sum = 100. With N=20 every fund gets exactly 5%.
- **Tunables** live in `fundexpert/config.py` — priority weights, risk λ, horizon buckets, default cap, weight epsilon, news pass (Tavily query top-K, keywords, penalty, cache TTL).
- **LLM selection mode** (opt-in, issue #51): `PipelineConfig.selection_mode` is `"quant"` (default, unchanged output) or `"llm"`. In LLM mode every stage up to and including the news penalty still runs and `pick_top` still decides how many funds the caps allow; `fundexpert/llm/picker.py` then asks the model to choose that many funds from the shortlist and give each a weight and a reason. `fundexpert/llm/client.py` calls `https://openrouter.ai/api/v1/chat/completions` (`OPENROUTER_API_KEY`, strict `json_schema`) or `https://ollama.com/api/chat` (`OLLAMA_API_KEY`, no streaming, and no `format` because Ollama Cloud does not support structured outputs: the prompt asks for JSON and `parse_json_content` accepts a fenced or prose-wrapped object) with only the standard library. Never use an answer that fails `validate_answer`, and never fall back to the quant picks: a missing key, transport failure or invalid answer raises `LLMError` (`LLM_KEY_MISSING` → API 503, `LLM_UNAVAILABLE`/`LLM_INVALID_RESPONSE` → API 502; CLI exits 2). The web request fields are `selection_mode`, `llm_provider` and `llm_model`; the API checks the key before any data refresh. The response's `selection` block, each fund's `reason`, the header and history records carry the mode, provider and model. CLI: `--llm openrouter|ollama` and `--llm-model`. Tunables: `LLMConfig` in `config.py`. Default models live in `PROVIDERS` (`llm/client.py`) and `LLM_PROVIDER_OPTIONS` (`frontend/src/config.js`); keep them in step. OpenRouter defaults to the free, rate-limited `nvidia/nemotron-3.5-super-vl:free` (it supports strict structured outputs); free models can be withdrawn, so replace it when OpenRouter drops it.
- **News pass** (`--news`, opt-in): Tavily search per top-K candidate by quant score; any hit on a Turkish negative-news keyword (`soruşturma`, `iflas`, etc.) deducts a fixed `−0.20` from the fund's score before `pick_top`. Requires `TAVILY_API_KEY` env var; missing key → fail-soft (warning + skip). Module: `fundexpert/news/` (`match.py`, `tavily.py`, `penalty.py`). Cache: `~/.fundexpert/news_cache/` 1h TTL.
- **News source filtering**: `NewsConfig.domain_allowlist` is forwarded to Tavily as `include_domains`, restricting search server-side to curated neutral Turkish financial outlets. Extend it only with neutral sources—never issuer-owned domains. `excluded_domain_substrings` drops hostnames containing `portfoy`/`portföy` as defense in depth. The cache key includes both lists.

## Gotchas

- `str.upper()` in Python is *not* Turkish-aware: `"i".upper() == "I"`, not `"İ"`. Use the i↔İ / ı↔I replace before `.upper()` (see `turkish_upper` in `utils/text.py`).
- Stdout encoding: `ensure_utf8_stdio()` must be called before any rendering on Windows or Turkish characters break.
- Last-run answers cached at `~/.fundexpert/last.json`; safe to delete.
- Playwright-controlled Edge is rejected by the TEFAS WAF. Do not add anti-detection flags or attempt to bypass that control; use the bounded web-export adapter and fail closed if it becomes unavailable.
- `LSP` MCP tool occasionally disconnects mid-session — not a code issue.

## AI Harness Protocol (Post-Feature Routine)

Whenever we finish implementing a new feature, the AI assistant MUST automatically run a wrap-up routine before moving on. This includes:
1. **Dead Code Analysis**: Run a dead-code finder (e.g. `vulture fundexpert/`) and actively clean up any orphaned code or unused imports.
2. **Documentation Update**: Run `./scripts/refresh-docs.ps1` to ensure the `docs/` folder is up to date, and revise `AGENTS.md` if the architecture changed.

## Agent Insights
- Create a parallel code review system for my repos. In `.Agent/agents/` define 5 specialized review subagents: security-reviewer, architecture-reviewer, test-coverage-reviewer, performance-reviewer, and business-logic-reviewer. Each should have a focused system prompt, a clear output schema, and write to `reviews/<agent-name>.md`. Then create a `/review-parallel` slash command that launches all 5 in parallel via the Task tool against the current repo, waits for completion, and runs a final synthesizer agent that reads all 5 outputs and produces `reviews/SUMMARY.md` with prioritized P0/P1/P2 findings and suggested fixes as actionable Agent prompts. Run it once on fundexpert as a demo.

- Build me a test-driven auto-healing workflow for fundexpert. (1) Write `scripts/auto-heal.ps1` that takes a failing test name, runs it, pipes the failure output to `Agent -p` with a strict 'diagnose-then-fix-then-verify' system prompt, applies the patch, re-runs tests, and loops up to 5 times before escalating with a summary. (2) Add Hypothesis to the project and write property-based tests for the scoring, selection, and sector-cap modules—have Agent propose 3 invariants per module and implement them. (3) Run the auto-heal loop against any newly-failing properties and report which invariants caught real bugs vs needed loosening. Commit each successful auto-heal as a separate commit with a `auto-heal:` prefix so I can audit.

## Agent Testing Protocol

Whenever any of the tests fail, the AI assistant MUST immediately stop its current task and focus on fixing the tests. Make them pass first. Only after the tests are passing should the assistant continue working on its current task. If you are stuck for multiple turns trying to fix a test, raise an alarm and request manual interference from the user.

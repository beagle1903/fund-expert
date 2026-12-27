# Fundexpert conventions

Code, data, and pipeline conventions for every agent and contributor.
`AGENTS.md` sets the read order, delivery workflow, test rules, and subagent
policy; this file holds everything a change to the code must respect.

## Commands

```powershell
# Setup (Python 3.11+, Node.js)
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev,web]"
npm --prefix frontend install

# Full quality gate (same as CI): ruff, pytest+coverage, vitest+coverage, oxlint, vite build, vulture, pip check, git diff --check
.\scripts\check.ps1

# Python lint (rules in pyproject.toml; no formatter)
.venv\Scripts\python.exe -m ruff check fundexpert tests

# Python tests (a 90% floor on combined line and branch coverage is enforced by addopts in pyproject.toml)
.venv\Scripts\python.exe -m pytest tests/
# Single test: --no-cov avoids the coverage-floor failure on partial runs
.venv\Scripts\python.exe -m pytest tests/test_pick.py::test_name --no-cov

# Frontend
npm --prefix frontend test                          # vitest run
npm --prefix frontend run test:coverage             # full run with the coverage thresholds in vite.config.js
npm --prefix frontend test -- src/App.test.jsx      # single file
npm --prefix frontend run lint                      # oxlint
npm --prefix frontend run build

# CLI (add --news, --refresh, --force-refresh, --qualified-investor)
.venv\Scripts\python.exe -m fundexpert.cli
# Let an LLM pick and weight the funds (needs OPENROUTER_API_KEY or OLLAMA_API_KEY)
.venv\Scripts\python.exe -m fundexpert.cli --llm openrouter
.venv\Scripts\python.exe -m fundexpert.cli --llm ollama --llm-model gpt-oss:120b

# Web UI: starts or reuses API :8000 + Vite :5173, prints JSON status; logs in .Agent/logs/
.\scripts\run.ps1
# Ports taken? Pick others (or set FUNDEXPERT_API_PORT / FUNDEXPERT_UI_PORT); the Vite proxy follows the API port
.\scripts\run.ps1 -ApiPort 8010 -UiPort 5183
# Manual (two terminals)
.venv\Scripts\python.exe -m uvicorn fundexpert.api:app --reload
npm --prefix frontend run dev

# Dead code
.venv\Scripts\python.exe -m vulture fundexpert --min-confidence 80

# API docs, on demand: pdoc output under docs/ (open docs/index.html); gitignored, never commit it
.\scripts\refresh-docs.ps1
```

Non-interactive run (skips the prompts; useful from an agent shell):

```bash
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

When working in a git worktree, junction the data dir in:

```powershell
New-Item -ItemType Junction -Path "<worktree>/data" -Target "<repo>/data"
```

## Layout

- **Data layer** (`fundexpert/data/`): `bundle.py` validates and publishes bundles and resolves the active one (`resolve_active_bundle` also accepts legacy flat files). `refresh.py`/`tefas_export.py` fetch fresh bundles. `loader.py` parses the Turkish CSVs; `merge.py` joins them into one universe and attributes `kurucu` via `fundexpert/founders.py`.
- **Pipeline** (`fundexpert/pipeline.py`, `run_pipeline(candidates, PipelineConfig)`): see below. Tunables in `fundexpert/config.py`; pandera schemas in `fundexpert/schemas.py`.
- **Outputs**: `render/` (rich tables for the CLI), `history/store.py` (runs saved to `~/.fundexpert/runs`), and `api.py` endpoints consumed by `frontend/src/api/fundexpert.js`. Vite proxies `/api` to `127.0.0.1:8000` (or the port in `FUNDEXPERT_API_PORT`).

## Pipeline

```
optional refresh.refresh_universe
  → tefas_export.download_web_export_bundle (three Tümü views plus one open-codes request; TEFAS also the tradable-fund list)
  → validate_bundle + publish_bundle (immutable version + atomic current.json)
bundle.resolve_active_bundle (versioned current.json or validated legacy files)
  → loader.load_universe(getiri, buyukluk, yonetim)
  → merge.merge_universe (one universe per run; attributes canonical `kurucu` from the official fund-title prefix; `both` runs the pipeline twice and renders two portfolios)
  → fund_scope.filter_by_fund_scope (open-to-platform or all funds)
  → eligibility.filter_by_investor_type (retail default drops Serbest-umbrella funds; header records `excluded_qualified_only`)
  → optional founder filter (TEFAS and BEFAS have separate canonical lists)
  → drop NaN applied_management_fee_pct
  → scoring.horizon.apply_horizon (converts each return in the horizon bucket to a yearly rate, then averages; a fund without the longer period is scored on the shorter one)
  → eligibility.filter_by_max_risk (drops funds above the risk level's SRRI limit and unrated funds; header records `max_risk`, `excluded_risk`)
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
  → render.table.render_portfolio (footer lists G/B/Ü/M/−R/−N contributions; --news adds: header line summarising top-K/hits/picks-changed, a line with the failed searches if any, 📰 and the deducted penalty, e.g. (−0.20), on penalised picks, "portföyde kaldı" footer for surviving hits, "portföyden düşen" footer for funds the penalty pushed out)
  → history.store.save_run (CLI and successful POST /api/generate share ~/.fundexpert/runs; a write error is fail-soft and does not fail the run; see "Run history")
```

## Conventions

- **Language**: CLI strings are Turkish. Code, identifiers, API fields, and web UI copy are English.
- **Local API access**: `api.py` accepts only loopback `Host` names on any port (`TrustedHostMiddleware`, plain-text 400), which stops DNS rebinding. An app-wide dependency also rejects a non-loopback `Origin` on every method except GET, HEAD and OPTIONS (403 `FORBIDDEN_ORIGIN`); a missing `Origin` passes, so curl and scripts work. Both apply to new endpoints automatically, so a GET endpoint must never change state. The Vite proxy rewrites `Host` to the API address but passes the browser's `Origin` through, so do not pin the origin to one port. API tests need `TestClient(api.app, base_url="http://127.0.0.1")`.
- **CSV ingestion**: TEFAS/BEFAS export files have a 3-row preamble (`skiprows=3`), UTF-8 BOM, comma decimal separator inside quoted strings. Column names are Turkish — see `loader.py` for the rename map.
- **Data bundles**: Treat `getiri.csv`, `buyukluk.csv`, and `yonetim ucreti.csv` as one acquisition. `validate_bundle` checks metadata, schemas, numeric values, exact code-set coverage, row counts, and a 30-minute timestamp window. `publish_bundle` writes an immutable version and atomically swaps `current.json`; every automated acquisition must publish only through this seam.
- **Automated refresh**: `tefas_export.py` calls the undocumented web-export transport used by the public TEFAS returns page. It is not an official API. Make exactly four export requests per selected universe: the three required views with İşlem Durumu = Tümü (`islem` null), plus one `islem` 1 request that supplies the open fund codes for `islem_goren.csv`. TEFAS adds exactly one request, `getFplFonList` with an empty body: `islem` 1 still returns funds closed to buying (in liquidation, or open to redemption only), so `islem_goren.csv` keeps only the open codes that this list marks `AKTİF`. Fewer than 750 remaining codes, or an unexpected response, fails closed. The list has no BEFAS funds, so BEFAS keeps all `islem` 1 codes. Never filter such funds by their returns: a liquidation payout shows up as a loss near -99%, but most funds closed to buying have normal returns (issue #85). Codes not shared by all three views are excluded from every staged file, up to 60 for TEFAS (closed funds often have no fee row) and 5 for BEFAS; the aligned files still share one code set and must meet row floors. Up to five open codes missing from the aligned set are dropped. Larger differences and all other transport/schema drift fail closed, and so does a response over `MAX_RESPONSE_BYTES` (5 MiB), before it is parsed. The Tümü row floors (TEFAS 1500, BEFAS 350) reject an işlem-gören-only response, and an open-code response covering every aligned fund fails closed. Closed funds that report risk `-` or 0 get a blank risk (scored as 7); an invalid rating on an open fund still fails validation. `refresh_universe` skips an already-current local-day bundle unless forced; a bundle without open codes never counts as current. Web generation opts in with `refresh_data`; CLI uses `--refresh` or `--force-refresh`.
- **Fund scope**: Web requests choose `fund_scope` `open` (default) or `all`, and `GET /api/founders` and `POST /api/generate` filter by it through `fund_scope.filter_by_fund_scope` before founder filtering and scoring. `PipelineConfig.fund_scope` left as `None` (CLI, non-web callers) keeps `LEGACY_FUND_SCOPE`: open TEFAS funds, all BEFAS funds. Open codes live in the optional `islem_goren.csv` bundle file; for TEFAS these are the funds that could be bought when the bundle was made. The `all` scope still includes funds closed to buying. A bundle without it serves only its universe's legacy scope, and any other scope fails closed with `FUND_SCOPE_UNAVAILABLE`.
- **Investor type**: Serbest funds are sold only to qualified investors. `PipelineConfig.investor_type`, the web `investor_type` field, and the CLI `--qualified-investor` flag choose `retail` (default) or `qualified`. Retail drops every fund whose `umbrella_type` or `fon_adi` contains `SERBEST` (Turkish-uppercased) right after the fund-scope filter, before founders and scoring; the header reports the count as `excluded_qualified_only`, and `candidate_total` counts the pool after this drop. `GET /api/founders` and the CLI founder prompt apply the same filter, so a founder with only Serbest funds is not offered to retail runs. This is a fixed eligibility rule, not an editable `rules.json` keyword.
- **Founder (`kurucu`) filter**: The exported CSVs omit `Kurucu`. `fundexpert/founders.py` holds the separate official TEFAS and BEFAS labels and deterministically attributes rows from normalized official fund-title prefixes (including known `PYŞ` aliases). API options must come from the active bundle through `GET /api/founders`, so clients cannot select a founder with zero current candidates. The CLI follows the same rule: it loads the bundle before the founder prompt and offers only the founders `available_founders` reports for its scope. Apply the filter before cleaning/scoring and reset it when the universe changes.
- **Legacy compatibility**: Flat `data/<universe>/*.csv` files remain valid until the first versioned bundle is published. Never silently use cached candidates if the active bundle is missing or invalid.
- **Risk** = SRRI scale 1–7 (column `Fonun Risk Değeri` → `risk`).
- **Risk level is a hard limit** (issue #23): `ScoringConfig.risk_level_max_srri` caps the SRRI a run may pick (`low` 3, `medium` 5, `high` none). `eligibility.filter_by_max_risk` drops funds above it, and funds without a rating, after the horizon step and before scoring, so the LLM shortlist obeys it too. Never fill a short portfolio with funds above the limit. The soft penalty (`risk_level_lambdas`) still ranks what is left. The header reports `max_risk` and `excluded_risk`; `RISK_LEVEL_OPTIONS` in `frontend/src/config.js` repeats the limits in its labels, so keep it in step.
- **Score** = base ∈ [0,1] minus risk penalty; can go slightly negative.
- **Size signal** (issue #25): `volume_priority` and `volume_contrib` score fund size, `log1p(aum_last)`, so a higher priority favours larger funds, not faster-growing ones. `aum_change_pct` is not scored; only the LLM shortlist shows it. The web setting says "Fund size" and the CLI "Fon büyüklüğü"; the `volume_*` names stay because the API, run history and saved CLI answers use them.
- **Fee signal** (issue #26): the fee score uses the applied management fee (`applied_management_fee_pct`), and the web setting ("Management fee") and the CLI prompt and header ("Yönetim ücreti") say so. The export also has `Yıllık Azami Fon Toplam Gider Oranı (%)`, which the loader leaves out on purpose: by its name it is a yearly maximum, not the cost a fund charges. In the December 2026 data, the 646 retail TEFAS funds open to buying had only 8 distinct values in it (349 funds at 3.65); it was below the management fee for 115 funds (51 of them at 0) and blank for 8. Scoring on it raised the average management fee of the picks from 1.18% to 1.44% (BEFAS: 0.94% to 0.98%). Do not switch the signal to this column.
- **Strategy bucket** is derived from the fund name keyword using the active selection rules (defaults in `fundexpert/rules.json`), *not* `umbrella_type` (Şemsiye Fon Türü) — Şemsiye is too coarse (Serbest/Katılım umbrellas span multiple strategies). See `select/strategy.py`.
- **Sector bucket** is also derived from the fund name (`select/sector.py`) using the same rules and capped independently from strategy. Without it, multiple sector-themed funds (e.g. 5 different TEKNOLOJİ funds across HİSSE/FON SEPETİ/DEĞİŞKEN strategies) can satisfy the strategy cap while still producing a single-sector portfolio. Funds without a sector keyword fall to `"diversified"` and are exempt from the sector cap. Add new sector keywords as new sectors show up in real picks.
- **Selection-rule editor**: The local web UI edits ordered strategy, sector, and exclusion rules through `GET/PUT/DELETE /api/selection-rules`. Treat user keywords as case-insensitive plain text: `utils/rules.py` Turkish-uppercases strategy and sector keywords on load and matches them exactly against Turkish-uppercased names, while dotted İ and dotless I stay distinct letters. Preserve first-match ordering, validate blanks/duplicates/category slugs, and never expose or overwrite `cleanup_rules` through this UI. Clear the process-local rule caches after a successful save or reset and rebuild from the existing data snapshot without forcing a data refresh.
- **Selection-rule storage**: `fundexpert/rules.json` holds the defaults. It is tracked, declared as package data, and read-only at run time. `utils/rules.py` overlays the user's edits from `SELECTION_RULES_FILE` (`~/.fundexpert/selection_rules.json`). That file holds only the editable lists that differ from the defaults; a saved list replaces the default list as a whole, an unedited list follows new defaults, and no file means no edits. `cleanup_rules` always comes from the package. A damaged user file raises `UserRulesInvalidError` (API 503 `USER_RULES_INVALID`, CLI exit 2): never fall back to the defaults and never overwrite it on save; only a reset (`DELETE`) or the user removes it. The file is held to the same limits as the API request model, so change them in `utils/rules.py` only. `POST /api/generate` and the CLI call `reload_rules` before any refresh, so a run uses what another process saved. A save never merges with the saved edits, so the atomic replace is enough between processes: the last save wins as a whole. Tests must never read or write the real file; `tests/conftest.py` points it at a temporary folder.
- **Build-plugin profile editor**: The local web UI manages the complete English `fund-expert:build-fund-portfolio` schema through `GET/PUT /api/build-profile`. Read and atomically replace the same personal `profiles/default.json` resolved from `FUND_EXPERT_STATE_DIR` or `~/Documents/Codex/Fund Expert`; validate every field and 5%-allocation feasibility before saving. This is separate from frontend `DEFAULT_CONFIG` and from the web run settings, and saving it must never trigger portfolio generation.
- **Validation**: Intermediate pipeline steps (Scored, Weighted) are validated against `pandera` schemas in `fundexpert/schemas.py` when `PipelineConfig.validate_schemas=True`; real-data smoke tests enable it.
- **Selection warnings**: `pick_top` returns a `SelectionWarning` (`code`, `picked`, `requested`) or `None`, never a sentence, and the API passes it through as `header.warning`. The CLI words each code in Turkish (`_WARNING_TEXT` in `cli.py`) and the web UI in English (`describeSelectionWarning` in `frontend/src/utils/format.js`, which also handles an unknown code). Give a new code text in both. Run history does not store the warning.
- **Weights** are integer multiples of 5%, every selected fund gets ≥5%, sum = 100. With N=20 every fund gets exactly 5%. The web UI shows weights on the same grid.
- **Tunables** live in `fundexpert/config.py` — priority weights, risk λ, horizon buckets, diversification caps, weight epsilon, news pass (Tavily query top-K, keywords, penalty, cache TTL, request timeout and total time limit).
- **LLM selection mode** (opt-in, issue #51): `PipelineConfig.selection_mode` is `"quant"` (default, unchanged output) or `"llm"`. In LLM mode every stage up to and including the news penalty still runs and `pick_top` still decides how many funds the caps allow; `fundexpert/llm/picker.py` then asks the model to choose that many funds from the shortlist and give each a weight and a reason. `fundexpert/llm/client.py` calls `https://openrouter.ai/api/v1/chat/completions` (`OPENROUTER_API_KEY`, strict `json_schema`) or `https://ollama.com/api/chat` (`OLLAMA_API_KEY`, no streaming, and no `format` because Ollama Cloud does not support structured outputs: the prompt asks for JSON and `parse_json_content` accepts a fenced or prose-wrapped object) with only the standard library. Never use an answer that fails `validate_answer`, and never fall back to the quant picks: a missing key, transport failure or invalid answer raises `LLMError` (`LLM_KEY_MISSING` → API 503, `LLM_UNAVAILABLE`/`LLM_INVALID_RESPONSE` → API 502; CLI exits 2). The web request fields are `selection_mode`, `llm_provider` and `llm_model`; the API checks the key before any data refresh. The response's `selection` block, each fund's `reason`, the header and history records carry the mode, provider and model. CLI: `--llm openrouter|ollama` and `--llm-model`. Tunables: `LLMConfig` in `config.py`. Default models live in `PROVIDERS` (`llm/client.py`) and `LLM_PROVIDER_OPTIONS` (`frontend/src/config.js`); keep them in step. OpenRouter defaults to the free, rate-limited `nvidia/nemotron-3.5-super-vl:free` (it supports strict structured outputs); free models can be withdrawn, so replace it when OpenRouter drops it.
- **Run history**: `save_run` is the only writer of `~/.fundexpert/runs`, for the CLI and the API. It skips a run that equals `latest_<universe>.json` in everything the record holds except the timestamp (settings, data snapshot, picks), so `--diff-last` compares with the run that first gave the current result. A skipped run only updates `last_seen` in that file, which keeps a slower, older run that finishes later from becoming the latest. CLI records hold no data snapshot, so a CLI run and a web run never count as equal. It keeps the newest 500 runs in total over both universes (`HISTORY_MAX_RUNS` in `config.py`), ordered by the timestamp in the file name, plus one `latest_<universe>.json` per universe, which is never pruned. Pruning deletes only names `_ARCHIVE_NAME` matches, so change that pattern together with `_archive_path`; a failed delete is logged and does not fail the run. The dashboard sends `save_history: false` with the run it makes on page load; a run the user starts leaves the field out and is saved. Tests must never write to or prune the real folder: patch `HISTORY_DIR` or pass `history_dir`.
- **News pass** (`--news`, opt-in): one Tavily search per founder among the top-K candidates by quant score; any hit on a Turkish negative-news keyword (`NewsConfig.negative_news_keywords`) deducts a fixed `−0.20` from the fund's score before `pick_top`. Requires `TAVILY_API_KEY` env var; missing key → fail-soft (warning + skip; `news_meta.key_present` is false, and both front ends say the pass was skipped). Module: `fundexpert/news/` (`match.py`, `tavily.py`, `penalty.py`). Cache: `~/.fundexpert/news_cache/` 1h TTL; each news pass first deletes expired entries.
- **News pass failures and time limit**: `query_negative_news` returns `[]` only when a search worked and found nothing. Any failure raises `NewsSearchError` (`NewsSearchTimeout` when time ran out), is never cached, and never fails the run. `news_meta` reports `searches_total`, `searches_failed` and `searches_timed_out`: they count searches, not funds (one search covers every top-K fund of the same founder, and a cached answer counts as a search), and `searches_failed` includes `searches_timed_out`. Both front ends show "N of M searches failed", also without hits, and never show a plain 0 when every search failed. `NewsConfig.total_time_limit_seconds` (default 30) covers the whole pass, retries and backoff included; searches unanswered at that point count as timed out. A partial pass is still used: hits that arrived cost their penalty and unanswered searches cost nothing, so it can pick different funds than a complete pass. The searches run on daemon threads on purpose: `ThreadPoolExecutor` waits for its threads at the end of its `with` block and at Python exit, so one stalled search could outlast the limit. A browser that cancels a request does not stop the pass; the time limit bounds it.
- **News source filtering**: `NewsConfig.domain_allowlist` is forwarded to Tavily as `include_domains`, restricting search server-side to curated neutral Turkish financial outlets, and `query_negative_news` drops returned URLs that are not on a listed domain or its subdomains. Extend it only with neutral sources—never issuer-owned domains. `excluded_domain_substrings` drops hostnames containing `portfoy`/`portföy` as defense in depth. The cache key hashes the whole request plus the keywords and the excluded substrings, so a changed setting never reuses old results.
- **News query and hits**: `match.py` cuts `kurucu` (the fund title when it is missing) to the short company name, one search per name. `news_name` spells it as the news does; add a founder to `_NEWS_NAMES` when its brand, an acronym or an undotted foreign I makes plain Turkish title case wrong. The request uses only fields from the [Tavily reference](https://docs.tavily.com/documentation/api-reference/endpoint/search), with the API key in the `Authorization` header only. `filter_by_published_date` drops results older than `max_age_days` and results without a date. `exact_match` alone is not reliable: live searches in December 2026 returned pages that never name the company, so do not drop the client-side checks. A result counts only when its title or snippet names the company (`names_company`: registered or news spelling, capitalised, because "iş portföyü" is also an order book; a list such as "Tera, Pusula ve Hedef Portföy" names only the last one) and has a word that starts with a keyword (`mentions_keyword`, so Turkish suffixes match). Every search asks for 20 results, which costs the same credit as 3, and keeps the first `max_results_per_fund` that count. For a new keyword, add the words that only look like it to `_OTHER_WORDS` (`ceza`: Cezayir), stems that a suffix changes to `_CHANGED_STEMS` (`fesih`: feshi), and a row to the table in `tests/test_news_match.py`.

## Gotchas

- `str.upper()` in Python is *not* Turkish-aware: `"i".upper() == "I"`, not `"İ"`. Never call it on fund names; use `turkish_upper` / `turkish_upper_series` in `fundexpert/utils/text.py`.
- Stdout encoding: `ensure_utf8_stdio()` must be called before any rendering on Windows or Turkish characters break.
- `wt.exe` (Windows Terminal) cannot be launched from a non-interactive shell — invoke Python directly instead.
- Last-run answers cached at `~/.fundexpert/last.json`; safe to delete. Tests must never read or write the real file; `tests/conftest.py` points it at a temporary folder.
- Playwright-controlled Edge is rejected by the TEFAS WAF. Do not add anti-detection flags or attempt to bypass that control; use the bounded web-export adapter and fail closed if it becomes unavailable.

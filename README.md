# Fundexpert

Fundexpert recommends a Turkish TEFAS or BEFAS investment-fund portfolio from
local CSV exports. It provides both an interactive Python CLI and a local
FastAPI/React dashboard.

The recommendation engine scores return, fund size, management fee, fund-flow
momentum, and SRRI risk. It then applies independent strategy and sector
diversification caps and assigns weights in 5% units. A low-risk portfolio holds
only funds rated 3 or lower on the 1-7 risk scale, a medium-risk one 5 or lower.

![Fundexpert dashboard showing a generated TEFAS portfolio with news-pass results](docs/screenshots/dashboard.png)

## Screenshots

| Web Run Settings | Selection Rules | Build Plugin Profile |
| --- | --- | --- |
| [![Web Run Settings dialog](docs/screenshots/web-run-settings.png)](docs/screenshots/web-run-settings.png) | [![Selection Rules editor](docs/screenshots/selection-rules.png)](docs/screenshots/selection-rules.png) | [![Build Plugin Profile editor](docs/screenshots/build-plugin-profile.png)](docs/screenshots/build-plugin-profile.png) |
| Universe, founder, risk/horizon, and scoring priorities for the next dashboard run. | Ordered strategy, sector, and exclusion keywords. Edits are saved to `~/.fundexpert/selection_rules.json`. | The personal profile read by `fund-expert:build-fund-portfolio`. |

## Setup

Python 3.11+ and Node.js are required.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev,web]"
npm --prefix frontend install
```

`pyproject.toml` is the dependency source of truth.

## Data

Place a complete three-file export under each universe:

```text
data/
  tefas/
    getiri.csv
    buyukluk.csv
    yonetim ucreti.csv
  befas/
    getiri.csv
    buyukluk.csv
    yonetim ucreti.csv
```

Each file must be a TEFAS/BEFAS CSV with the standard three-row preamble,
UTF-8/BOM encoding, Turkish headers, and comma decimals.

The loader validates all three files as one acquisition. It checks metadata,
required columns, numeric fields, reported row counts, fund-code coverage, and
that export timestamps fall within a 30-minute window.

The exports do not include a `Kurucu` column. Fundexpert attributes each row to
the canonical founder shown by the official TEFAS/BEFAS `Kurucu` selector,
using normalized official-title prefixes. TEFAS and BEFAS founder lists are
kept separate. Portfolio generation defaults to all founders; the CLI and web
dashboard can narrow the candidate pool to one founder before scoring.

Existing flat files remain supported. Future import automation can call
`fundexpert.data.bundle.validate_bundle` and `publish_bundle`; publication
stores an immutable version and atomically changes `current.json` only after
validation succeeds.

Fundexpert can also acquire the three-file bundle through the same web-export
transport used by the TEFAS returns page. The transport is undocumented and is
not an official public API, so schema drift or access failures are treated as a
hard refresh failure. It makes exactly four export requests per selected universe (the
three views for all funds, plus the codes of funds open to the platform). A
TEFAS refresh makes one more request, for the list of funds that can be bought now,
because TEFAS still calls funds open when they are closed to buying, for example
in liquidation. It keeps only the open codes on that list and fails when fewer
than 750 remain. BEFAS has no such check. Every refresh enforces minimum row
counts. Codes that are not shared by every view are excluded
from all three staged files, up to 60 for TEFAS and 5 for BEFAS, so the staged
files still share one code set. Larger differences fail closed. The row floors
(TEFAS 1500, BEFAS 350) reject an işlem-gören-only response, which also fails
closed. The aligned canonical files must still meet the row floor and exact
code-set equality before the UTF-8/BOM bundle is rendered and passed to
`publish_bundle`.

Web Run Settings chooses the eligible funds: funds open to the selected platform
(the default) or all of its funds. The CLI keeps open TEFAS funds and all BEFAS
funds. A bundle from before this choice existed needs one refresh to serve the
other scope.

Web portfolio generation enables a once-per-local-day freshness check by
default. If refresh fails, the existing active bundle is preserved; clear
**Refresh stale TEFAS data before generating** to explicitly generate with that
existing snapshot. CLI refresh is opt-in:

```powershell
.venv\Scripts\python.exe -m fundexpert.cli --refresh
.venv\Scripts\python.exe -m fundexpert.cli --force-refresh
```

Set `FUNDEXPERT_DATA_DIR` to override the default `data/` directory.

## Run

CLI:

```powershell
.venv\Scripts\python.exe -m fundexpert.cli
.venv\Scripts\python.exe -m fundexpert.cli --news
.venv\Scripts\python.exe -m fundexpert.cli --qualified-investor
```

Serbest funds can be bought only by qualified investors, so every run drops
Serbest-umbrella funds by default and reports how many it removed.
`--qualified-investor` (CLI) or **Investor type → Qualified investor** (web)
keeps them.

Every CLI run and every portfolio you generate in the dashboard, including the
rebuild after you save selection rules, is saved to `~/.fundexpert/runs`;
`--diff-last` compares a CLI run with the last saved one.
A result that is the same as the last saved one for its universe (settings, data
snapshot, and picks) is not saved again, and neither is the portfolio the
dashboard builds when the page loads. The folder keeps the newest 500 runs, plus
one `latest_<universe>.json` per universe; older runs are deleted automatically.

Local web application:

```powershell
.\scripts\run.ps1
```

That starts or reuses the API on `127.0.0.1:8000` and Vite on `127.0.0.1:5173`.
If another program already uses one of those ports, choose others with
`.\scripts\run.ps1 -ApiPort 8010 -UiPort 5183` or by setting
`FUNDEXPERT_API_PORT` and `FUNDEXPERT_UI_PORT`; the Vite proxy follows the API
port. To run them yourself:

```powershell
# Terminal 1
.venv\Scripts\python.exe -m uvicorn fundexpert.api:app --reload

# Terminal 2
npm --prefix frontend run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to the local FastAPI server.

Use **Edit Selection Rules** in the control panel to manage ordered strategy
keywords, sector keywords, and whole-word exclusions without editing JSON by
hand. Saving validates duplicate/blank values, atomically writes your edits to
`~/.fundexpert/selection_rules.json`, and rebuilds the visible portfolio from
the existing data snapshot. The CLI uses the same rules.

The defaults ship with the package in `fundexpert/rules.json` and are never
changed at run time. Only the sections you edited (strategies, sectors,
exclusions) are saved, and each replaces its default section as a whole; the
others keep following the defaults. **Reset to defaults** discards your edits
after a confirmation. If the saved file is damaged, the API and the CLI report
it and do not run with other rules: fix the file, reset it in the editor, or
delete it.

### Rules edited before they moved

Earlier versions saved the editor's changes into the tracked
`fundexpert/rules.json`. If `git status` lists that file as modified, move your
rules to the new place, preferably before you pull. If
`~/.fundexpert/selection_rules.json` already exists, you have saved rules since;
do not replace it, and re-enter the old changes in the editor instead.

```powershell
New-Item -ItemType Directory -Force "$HOME\.fundexpert" | Out-Null
Copy-Item fundexpert\rules.json "$HOME\.fundexpert\selection_rules.json"
git restore fundexpert/rules.json
git pull
```

Then open **Edit Selection Rules**, check the rules, and choose **Save &
Rebuild** once. That drops the sections that equal the current defaults from the
copy, so they follow future defaults. Changes to `cleanup_rules` are not carried over;
those always come from the package.

Use **Build Plugin Profile** to edit the complete English profile consumed by
`fund-expert:build-fund-portfolio`. The editor validates the plugin's schema,
scoring inputs, diversification constraints, and audit feasibility before it
atomically saves the personal `profiles/default.json`. Saving the profile does
not run the plugin; the next plugin invocation reads the saved values. **Web
Run Settings** remains separate and only changes the current dashboard run.

The optional news pass requires `TAVILY_API_KEY`. Without a key, it fails soft
and uses the quantitative portfolio unchanged.

One search covers all the candidate funds of one company. When a search fails
(rejected key, rate limit, timeout, unreadable answer), the CLI and the
dashboard show how many of the searches failed, because the funds they cover
were not checked. The whole pass stops after 30 seconds
(`NewsConfig.total_time_limit_seconds`). Searches still unanswered then count as
failed and timed out, and negative news that did arrive still lowers the scores.
So a partial pass can pick different funds than a complete one.

## API

- `POST /api/generate` validates configuration and returns a projected
  portfolio, news metadata, and the exact data snapshot used. Optional
  `founder` limits the candidate pool before cleaning, scoring, and selection.
  `investor_type` is `retail` (default, drops Serbest funds) or `qualified`;
  the response header carries `investor_type` and `excluded_qualified_only`.
  `risk_level` is a hard limit on the official 1-7 risk rating: `low` picks only
  funds rated 3 or lower, `medium` 5 or lower, and `high` has no limit. Unrated
  funds count as above the limit. The header carries `max_risk` (`null` for no
  limit) and `excluded_risk`, the number of funds removed.
  `news_meta` carries `searches_total`, `searches_failed` and
  `searches_timed_out`. They count searches, not funds, and the failed count
  includes the timed-out ones.
  `header.warning` is `null`, or an object with `code`, `picked` and `requested`
  when fewer funds than `n` were picked. The codes are `empty_pool` (no candidate
  was left) and `partial_portfolio` (the caps or the pool size left fewer).
  Each fund's `horizon_return_pct` is a yearly rate: every return in the horizon
  is annualised, then averaged. A fund without the longer period (3M, 1Y or 5Y)
  is scored on the shorter one.
  Set `refresh_data=true` to freshness-check and, when needed, refresh the
  selected universe before generation. Set `save_history=false` to keep the run
  out of the saved run history; the default is `true`.
- `POST /api/data-refresh` refreshes one selected universe. `force=true`
  bypasses the once-per-day freshness check.
- `GET /api/founders?universe=tefas|befas` returns only canonical founders
  present in the active universe bundle, with fund counts. Optional
  `fund_scope` and `investor_type` match the generate request.
- `GET /api/data-status` reports TEFAS/BEFAS availability, export metadata,
  record counts, and file hashes.
- `GET /api/build-profile` returns the validated personal profile consumed by
  the build-portfolio plugin, its path, and whether it came from the saved file
  or the schema-default template.
- `PUT /api/build-profile` validates the complete plugin profile contract and
  atomically replaces the personal `profiles/default.json`.
- `GET /api/selection-rules` returns the editable strategy, sector, and
  exclusion criteria in a UI-friendly shape.
- `PUT /api/selection-rules` validates those criteria and atomically saves the
  lists that differ from the defaults; ordered rules retain first-match priority
  and internal cleanup rules are not exposed or overwritten.
- `DELETE /api/selection-rules` discards the saved edits, even from a damaged
  file, and returns the defaults.

Invalid request values return `422`. Unavailable or invalid data returns a safe
`503 DATA_UNAVAILABLE`. A damaged selection-rules file returns
`503 USER_RULES_INVALID`, also from `POST /api/generate`.

The API answers only to loopback names (`127.0.0.1`, `localhost`, `[::1]`, any
port); any other `Host` header gets `400`. A `POST`, `PUT` or `DELETE` sent by a
page on another site (a non-loopback `Origin` header) gets
`403 FORBIDDEN_ORIGIN`. Requests without `Origin`, such as curl or scripts, work.

## Verification

Run the complete local quality gate:

```powershell
.\scripts\check.ps1
```

It runs Python lint, the Python suite with coverage, frontend tests with
coverage, frontend lint and production build, dead-code analysis, dependency
checks, and `git diff --check`. The same script is the GitHub Actions check on
pull requests and `main`, on Ubuntu and Windows. Live
TEFAS/BEFAS CSV smoke tests skip in CI because `/data/` is not in the public
repository.

API documentation is not tracked in git. To build it on demand:

```powershell
.\scripts\refresh-docs.ps1
```

Then open `docs/index.html`.

Historical design documents under `docs/01-*.md` through
`docs/implementation-plan.md` describe the original pre-implementation design
and are retained for context. This README, `AGENTS.md`, `docs/conventions.md`,
the source, and tests are the live contract.

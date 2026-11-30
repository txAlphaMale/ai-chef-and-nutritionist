# CLAUDE.md

Instructions and durable context for any Claude session (Claude Code or
otherwise) working in this repository. This file is the project's memory
across sessions — read it in full before making changes, and update it
in the same commit as any change that invalidates something it says.

## What this project is

AI Chef & Nutritionist ("Chef") — a self-hosted, single-Docker-container
meal planner, kitchen inventory tracker, and recipe manager. User-facing
setup and feature documentation lives in `README.md`; this file is for
whoever is writing the code, not the person running the app.

Repo: https://github.com/txAlphaMale/ai-chef-and-nutritionist (public).
License: MIT.

This is a standalone rebuild, not a continuation of an earlier prototype
that lived inside the author's personal "Local AI" Open WebUI/Ollama/n8n
stack. Do not assume Open WebUI, mcpo, n8n, or ComfyUI are dependencies —
they are not. Do not reuse an Excel workbook as a data store; the earlier
prototype's `Chef-Kitchen-Tracker.xlsx` had OS file-locking problems when
open in Excel during a write, which is exactly why this app uses SQLite.

## Stack (verified from source, not assumed)

- Backend: FastAPI 0.115, SQLAlchemy 2.0, Alembic migrations, Pydantic
  Settings. Python target is 3.12 (Dockerfile base `python:3.12-slim`,
  CI pins 3.12) — the ruff floor in `backend/pyproject.toml` is
  deliberately lower (py310) for contributor compatibility, not the real
  target.
- Frontend: React 18 + Vite 5 + react-router-dom 6. `npm run lint` runs
  eslint; `npm run ssr-probe` runs a render probe (see Gotchas below) —
  both are sign-off requirements, not optional extras.
- LLM: Ollama (chat + vision + embedding models, user-selected, not
  pinned by this repo). Web search: Tavily.
- PDF text extraction: pdfplumber, not PyMuPDF — deliberate license
  choice (PyMuPDF is AGPL; this repo is MIT). `pypdf` is a fallback only.
- Web page extraction: trafilatura.
- Secrets/settings: Fernet (`cryptography` package), DB-backed via
  `AppSetting`, not `.env`. See "Secrets and settings" below.
- Data: SQLite on a Docker volume (`chef-data`), not baked into the
  image. `.env` is reserved for true infra bootstrap values only
  (`DATABASE_URL`, ports) — anything user-editable belongs in the
  Settings GUI / DB, not `.env`.

## Build and deploy facts

- **No source bind mount.** `docker-compose.yml` only mounts the
  `chef-data` and `chef-tls` volumes. Application code is baked into the
  image at build time, so `docker compose up -d --build` (a real
  rebuild) is mandatory after any code change. Copying files into a
  running container, or `docker compose up` without `--build`, is not a
  substitute.
- **Tests are not in the image.** The Dockerfile copies `backend/app`,
  `backend/alembic`, `alembic.ini`, `backend/scripts` — not
  `backend/tests` — and installs `requirements.txt` only, not
  `requirements-dev.txt` (which holds pytest). `docker compose exec chef
  python -m pytest` cannot work. Run tests from a backend venv instead:
  `cd backend && .venv/bin/python -m pytest -q` (must `cd` into
  `backend` first, or collection fails with `ModuleNotFoundError: No
  module named 'app'`). Whenever `requirements.txt` or
  `requirements-dev.txt` changes, refresh the venv before trusting the
  suite — `docker compose up --build` installs into the image, not the
  venv.
- Two compose files: `docker-compose.yml` (app) and
  `docker-compose.ollama.yml` (Ollama, if not already running
  separately). `docker-compose.override.yml` is a local-only, gitignored
  file for dev-only bind mounts / host paths — it must never be relied
  on by anything that ships.
- `PROJECT-PLAN.md` and `AUDIT-*.md` are gitignored on purpose — they are
  this author's local working notes and session-recovery log, not
  something a clone of this repo needs. If they exist on disk in the
  checkout you're working in, they are the fullest available narrative
  of past decisions and the current backlog; if you're in a fresh clone
  without them, this file and the git history are what you have instead.

## Working environment (read before assuming a workflow)

**Update 2026-11-30:** `~/projects/chef` (WSL/Debian host) is the canonical checkout and was
ahead of the Windows Cowork folder (two migrations and ~17 files missing there); work happens here
with direct git/docker access. A task/answer exchange with the Cowork chat (for Chrome-extension
checks) lives in `/mnt/c/Users/JBentley/Claude/Projects/Chef/_exchange/`.

Historically this project was edited from a Cowork (cloud) session with
no direct git-push or docker access, which forced a three-way split:

1. `C:\Users\JBentley\Claude\Projects\Chef` (Windows) — where the
   assistant edited and committed.
2. A WSL2 clone at `~/projects/chef` — where `git pull`, tests, and
   `docker compose` actually ran, i.e. the deploy checkout.
3. That Cowork session's own throwaway container — a third filesystem,
   easy to mistake for either of the above when verifying "is this
   change really there."

**If you are a Claude Code session running directly inside a normal
shell on the author's machine** (e.g. launched from `~/projects/chef` in
WSL2), most of this split goes away: you have direct filesystem, git,
and docker access in one place, so there is no separate
edit-here/build-there/push-from-a-third-place dance. Prefer running from
`~/projects/chef` (or wherever the author confirms is the single
checkout going forward) so edit, test, `docker compose up --build`, and
`git push` all happen against the same working tree. Confirm with the
author which checkout is canonical if both still exist — do not assume
the split has been collapsed just because this note exists.

**If you cannot push directly** (sandboxed environment, no configured
git credentials), do not attempt to enter or manage git credentials on
the author's behalf. Commit locally and tell the author exactly what to
run and where.

## Hardware (verify, do not assume)

Dual NVIDIA GTX 1080 Ti (22GB VRAM combined, not 11GB — this has been
gotten wrong before; last confirmed live 2026-09-13 via `nvidia-smi`
against the actual host GPUs, 11264 MiB each). Ollama auto-splits a model
across both visible GPUs when it doesn't fit on one. Before recommending
or changing any Ollama model:

1. Confirm the real combined VRAM budget (dual-GPU total).
2. Get or run a current `docker exec ollama ollama list` (or
   `curl http://localhost:11434/api/tags`) — do not assume what's
   pulled. Confirmed live 2026-09-13: `qwen3:14b`, `qwen2.5vl:7b`,
   `qwen3.6:27b`, `gemma4:26b`, `gpt-oss:20b`, `qwen3.5:9b`,
   `qwen3-coder:30b`, `granite4.1:8b`, plus an abliterated 27b variant,
   `bge-m3` (embedding).
3. Check the live DB setting, not `settings_service.py`'s default.
   Confirmed live 2026-09-13 (`app_settings` table in the running
   container): `ollama_chat_model=qwen3.5:9b`, `ollama_vision_model=
   qwen2.5vl:7b`, `ollama_embed_model=bge-m3`, `ollama_num_ctx=8192`,
   `ollama_timeout_seconds=1200`. The 9B has been the deployed default
   since at least the 2026-08-03 audit despite the 27B also being
   pulled — do not assume a prompt rewrite tested against the 27B
   reflects what's actually running.

## Secrets and settings

GUI-editable settings (Ollama config, API keys, etc.) live in the `DB`
via the `AppSetting` model, encrypted with Fernet
(`backend/app/services/secrets_crypto.py`,
`backend/app/services/settings_service.py`). Pattern ported from a
sibling project ("Fiduciary"):

- Key file at `/app/data/secrets.key`, same volume as the SQLite DB,
  generated on first run, 0600 permissions. **Losing this file makes
  every encrypted value permanently unrecoverable** — call this out in
  any backup/restore guidance.
- Versioned envelope encryption for key rotation: v1 ciphertext has no
  prefix; `vN:` marks ciphertext from a rotated key; old ciphertext
  keeps decrypting under its original key forever.
- `decrypt_or_legacy()`: best-effort decrypt, falls back to the raw
  value if it's not a valid Fernet token — never raises. **Known gap
  (2026-09-13 review, not yet fixed):** it cannot distinguish "never
  encrypted" from "encrypted under a `vN:` key that is no longer in the
  keyring." If `secrets.key`/the keyring ever gets out of sync with the
  DB (restored from a backup taken at a different time, say), a rotated
  secret decrypts to nothing, throws `InvalidToken`, is swallowed, and
  the literal ciphertext string (e.g. `"v2:gAAAAA...="`) is returned and
  used as the value everywhere — silently, with no log or flag. Fix
  would be to have `key_status()` or a startup check scan stored secret
  values for a `vN:` prefix whose `N` isn't in the live keyring and
  surface that loudly, rather than relying on `decrypt_or_legacy` alone
  to notice.
- Values used as SQL equality/lookup keys must NOT be encrypted (Fernet
  ciphertext is non-deterministic per encryption and breaks lookups).
- Any new secret-bearing setting goes through
  `settings_service.get_setting()`/`set_setting()` — not a new ad-hoc
  storage path.

## Design decisions already made — do not re-litigate without new information

- DB-backed settings instead of `.env`, encryption as above (author's
  explicit choice, matches the sibling Fiduciary project).
- Meal-plan generation is an autonomous/scheduled job, not an
  interactive chat tool — chat can read/adjust, not trigger full
  regeneration. Inventory/grocery chat tool surface: `get_inventory`,
  `expiring_items`, `log_used`, `add_item`, `get_grocery_list`,
  `add_to_grocery`, `get_preferences`, `add_recipe`.
- Grocery integration: Walmart via a generic order-history CSV/XLSX
  importer with per-retailer column mapping — not scraping, not
  credential handling. (Walmart has no public consumer purchase-history
  API; verified against developer.walmart.com, which is seller/supplier
  only.)
- Google Calendar sync (`backend/app/services/google_calendar_service.py`)
  is direct OAuth via plain `httpx`, one-way push (Chef stays source of
  truth), deliberately NOT an MCP client of the author's separate
  "Local AI" stack — that was explicitly rejected as over-engineering
  that would tie this distributable repo to a stack most people cloning
  it won't have. It needs its own "Web application" OAuth client (not
  "Desktop app" type) since Chef is reachable from multiple LAN devices.
  iCloud sync (CalDAV) is deferred, not built; if picked up, follow the
  same `push_entry`/`delete_event`/`sync_entry`/`resync_all` shape
  already in `google_calendar_service.py` rather than designing fresh.
- Recipe components: a nullable `component` string on
  `RecipeIngredient` (not a full separate table) distinguishes e.g.
  crust vs. filling. `instructions` accepts either a flat list or a
  grouped `[{component, steps}]` shape. Ingredients must come strictly
  from the ingredient-list section of a source, never mined from method
  steps — mining method steps for ingredients caused a real bug (crust
  sugar amount confused with filling sugar amount on import).

## Correctness gotchas — each one shipped once and was measured, not guessed

- **Frontend fixes must be verified against a minified build, not just
  `npm run dev`.** Minification rewrites `constructor.name`; logic keyed
  on a class/function name behaves differently once minified. This is
  what broke the barcode scanner for weeks (`err.name !==
  "NotFoundException"` was always false against ZXing's minified
  exception names). Prefer library-provided string constants over
  anything derived from an identifier name. Verify with a bundled +
  minified probe (`npx esbuild probe.js --bundle --minify --format=esm`)
  that reproduces the bug on old logic and holds on the fix.
- **A green `vite build` and default eslint prove nothing about whether
  a page renders.** `no-use-before-define` is enabled in
  `frontend/eslint.config.js` (`{functions: false, classes: true,
  variables: true}`) and `npm run ssr-probe`
  (`frontend/scripts/ssr-probe.jsx`) actually renders every page via
  `react-dom/server`. Both exist because a temporal-dead-zone bug
  (a `useEffect` dependency array reading a `const` defined below it)
  blanked the entire Recipes page in production while both the build and
  default lint stayed green. Run the SSR probe for any non-trivial
  frontend change; when adding a lint rule for a specific bug, prove it
  fires by reintroducing the bug, not by assuming.
- **Recipe import is two-pass** (model copies ingredient lines verbatim,
  Python verifies each line against the source and reads amounts
  arithmetically) **specifically because verification cannot tell an
  ingredient line from a method line — only the per-block coverage gate
  can, by dropping a block where too few copied lines verify.** Any
  change that widens what counts as verified must be paid for with a
  constraint that keeps method text out (e.g. joined multi-line
  candidates are only allowed to start with an amount). See
  `scripts/check_recipe_import_batch.py` / `check_recipe_import.py` for
  how to verify changes here — both need a real Ollama call and must run
  in the container, and must be run against a corpus, not one file.
  Related: bound any model-facing array with `maxItems` (a 9B-class
  model will loop repeating a correct answer until the token cap
  otherwise) and deduplicate. An extraction that "did not raise" is not
  proof it's a recipe — a zero-ingredient parse must be flagged `empty`,
  not silently saved as `parsed`.
- **Never assert a recipe is FREE OF something on a model's or
  publisher's say-so.** `allergen_service` and similar recognizers are
  built to FLAG what they recognize; their failure mode is silence, and
  silence is not a safety claim. Only positive `contains_*` claims may
  be derived from a recognizer — the UI offers to exclude what's
  present, never to assert what's absent. `gluten_free` and similar
  absence claims are stripped from anything model- or publisher-sourced
  (`recipe_service.split_absence_claim_tags` inside
  `coerce_recipe_fields`) but remain allowed when a household enters the
  claim about food it cooked itself. This is asymmetric risk (a false
  "contains gluten" costs a meal; a false "gluten-free" costs a coeliac
  household member much more) — treat it accordingly for any new tag,
  badge, or filter of this shape.
- **Dates:** `new Date().toISOString().slice(0, 10)` is UTC and produced
  wrong dates (tomorrow, wrong Monday) after ~7pm Central.
  `frontend/src/utils/datetime.js` is now the single source for every
  date the UI renders or prefills — use it, don't reintroduce a raw
  `Date`/`toISOString` call for a user-facing date.
- **Check what a polled endpoint actually serializes.** An
  always-mounted job-status badge polling `GET /api/jobs` every 2
  seconds was returning full `JobRead.result` payloads nobody consumed
  — 298 KB every 2 seconds from every open page. Any endpoint hit on a
  short interval from a persistent UI element deserves this check.
- **`GET /api/recipes` has no pagination, on purpose.** It returns the slim `RecipeListRead`
  (B24.1): 603 KB -> ~50 KB measured live 2026-11-30 for 144 recipes. Facets are computed client-side
  over the whole list, so paging would silently make counts and filters describe one page. Revisit
  (server-side faceting + paging together, B24.8) only past ~2000 recipes / ~1 MB per list load.
- **A session's own passing `pytest` run says nothing about CI, and a
  green CI run says nothing about what's actually deployed.** Found
  2026-09-13: `main` had been red on GitHub Actions for 24 days across 4
  pushes (`gh run list`) — `python -m ruff check .` (the exact command CI
  runs) failed on 6 lint errors introduced by the food-log commits, and
  nobody had run it locally before pushing, or checked the Actions tab
  after. The backend test suite itself never even ran in that window
  (ruff is the first step; a failing step short-circuits the job).
  Separately, the *running* `chef` container's image was built
  2026-08-20 — three commits behind `origin/main` HEAD, including the
  diet-quality-score fix — so the deployed app was serving the
  already-fixed-in-source inflated scores. **After any push, check `gh
  run list` (or the Actions tab), and after any deploy-relevant fix,
  confirm the running container was actually rebuilt** (compare
  `docker inspect <container> --format='{{.Created}}'` against
  `git log -1 --format=%cI`, or diff a source file's hash between the
  container and the checkout) rather than assuming a merge or a passing
  local test means it shipped.

## Verifying inherited or reported work

A report that work "exists and passes" can be true in one filesystem and
false in the one that matters. Before trusting or building on inherited
work: run `git status --short`, `git log --oneline -5`, and grep for the
feature's distinctive identifier against the actual checkout you are
about to modify — not a container copy, not a different session's
verified copy. Ask for the full list of changed files, not just the
headline file — a schema/API change usually touches a serializer or
response-mapping function too, and this repo's
`routers/recipes.py::_to_read` (a hand-assembled response mapping) has
already silently dropped a newly-added field twice. A patch that applies
cleanly to a fresh clone of `origin/main` has not been verified against
a dirty working tree — run `git apply --check` against the tree it will
actually land on.

## Known backlog snapshot (as of 2026-09-13 fresh review — check
## PROJECT-PLAN.md for current state, this will drift)

The two items this section used to flag as "possibly resolved, verify"
are now confirmed **done**, from the actual code and a full local
`pytest` run, not from the commit messages alone:

- **Consumption log (B17): done.** `food_log_entries` (migration
  `b7e2f5a83c14`) exists and is populated; confirming a planned meal
  auto-writes a row; `/nutrition-summary` and `/diet-quality-score` read
  logged intake per-day with a per-day plan fallback and a `source`
  label. A real bug was found and fixed in the same pass: the
  diet-quality scorer had been dividing whole-recipe ingredient grams
  (unscaled) by per-serving nutrition, inflating every food-group density
  by that recipe's serving count — existing scores were too generous.
  See PROJECT-PLAN.md's "B17.2 as built" entry (2026-08-20).
- **Health metrics (B18): done, cited not bundled.**
  `HealthMetricEntry` has `apob_mg_dl`, `lpa_value`+`lpa_unit`,
  `hba1c_percent`, `waist_cm`. The 2026 ACC/AHA dyslipidemia guideline is
  **cited** in the `biomarkers` WIKI entry (full citation + DOI), not
  bundled as a knowledge file — it's a copyrighted clinical-treatment
  document and this is a public MIT repo, so bundling it would be
  redistribution the license doesn't excuse. `mediterranean_eating_
  pattern.md` was bundled instead (public-domain DGA source) to close
  the actual gap in dietary-pattern coverage.

Findings from the 2026-09-13 pass, and their status after a same-day
follow-up implementation pass (see the two 2026-09-13 capstone entries
in PROJECT-PLAN.md for full detail/evidence on each):

**Fixed same-day:**

- **CI had been red for 24 days / 4 pushes** on 6 ruff errors in the
  food-log commits; nobody had run `ruff check .` locally or checked
  Actions after pushing. Mechanical fixes; `ruff check .` and the full
  test suite (now 1328 tests) both pass.
- **A hallucinated ingredient *name* could defeat the one deterministic
  celiac-safety check.** `allergen_service._is_negated` fully suppressed
  a hard allergen match whenever an ingredient's own name contained an
  "X-free" phrase (e.g. "gluten-free flour"), with no way to tell a real
  GF-labeled product from a model's invented or mislabeled one. Fixed by
  adding `find_self_declared_free_matches` — the same ingredients now
  surface as a separate, non-blocking "self-declared free — not
  verified" category (`RestrictionCheckResult.self_declared_free_
  matches`) instead of being silently cleared, everywhere the existing
  allergen/cross-contact warnings already render.
- **The absence-claim tag gate ran only in the AI-response parser, not
  at the database write boundary** — `POST /api/recipes`, `PATCH
  /api/recipes/{id}`, and the folder-import-confirm endpoint would
  accept a `gluten_free`-type tag from any caller that didn't happen to
  route through `coerce_recipe_fields` first. Fixed with `recipe_
  service.filter_tags_for_source`, applied at all three write sites,
  keyed on the recipe's own declared `source` — a `manual` recipe's tags
  pass through untouched (a household is entitled to that claim about
  food it cooked), anything else gets the same absence-claim filter
  regardless of which caller reached the endpoint.
- **Confirming a meal plan entry was a true dead end** — it deducts
  inventory and (B17.1) auto-writes a food-log row immediately, with no
  in-app way back except manual data repair; a misclick or confirming
  the wrong day's slot permanently committed both. Fixed with a new
  `POST /{plan_id}/entries/{entry_id}/unconfirm`, backed by a new
  `MealPlanEntry.confirmed_deductions` column recording the *actual*
  per-item delta confirm applied (not the nominal recipe quantity, which
  would over-restore an item that didn't have enough on hand) — reverses
  the inventory, deletes the auto-created log row, and clears
  `is_confirmed`. Wired into both `MealPlanEntryRow` and the Home
  dashboard's "Tonight" card as an "Undo" action.
- **`portfolio_ldl` — the one dietary-pattern preset that actually
  encodes "lower LDL" as structured generation guidance — was never
  turned on for this household**, confirmed live against the running
  container's DB (`dietary_pattern: null`). Enabled via the app's own
  `PATCH /household/preferences` API.
- **Nothing in meal-plan generation discouraged repeating the same
  staples week after week.** Added `get_recently_used_recipe_ids`
  (reads the food log, not the plan — a skipped/unconfirmed meal never
  happened and shouldn't count) and a per-row "eaten Nd ago" annotation
  plus a fixed prompt instruction asking for variety, without changing
  the catalog head's own ordering (a staple is still always shown).
- **"Quick preparations preferred" — this household's own stated top
  constraint — had no structured field anywhere**, and the recipe-
  catalog row sent to generation didn't even include prep/cook time.
  Added `HouseholdPreferences.max_prep_time_minutes` (a real constraint
  in the prompt when set) and prep/cook time on every catalog row
  (unconditional, whether or not the household sets a limit).
- **Cook Mode wasn't wired to the meal-plan entry it was launched
  from** — servings could silently drift from what a slot was actually
  bumped to (e.g. for guests), and finishing all steps had no way to
  confirm the meal short of exiting and finding the slot again on the
  Meal Plan page. `RecipeDetailPage` now reads `?servings=`/`?planId=`/
  `?entryId=` off the URL (set by `MealPlanEntryRow`/`HomePage`'s recipe
  links); Cook Mode's finished screen can confirm that exact entry
  directly when those are present.
- **Leftovers were accounted for correctly once linked, but generation
  never proposed the link** — linking was manual-only, after a plan
  already existed. Generation can now propose one via `leftover_of_
  day_of_week`/`leftover_of_meal_type` (day/meal_type, since neither
  entry has a real id yet mid-generation); `create_meal_plan` resolves
  it to a real `leftover_of_entry_id` once every entry in the batch is
  inserted, dropping — never trusting — a reference to a slot that
  doesn't exist, has no recipe, or isn't chronologically earlier.
  Surfaced in the plan-review step so the household sees the proposal
  before confirming.
- **The Home dashboard's "Tonight" card was read-only** — no affordance
  to act on what it showed. Added "We made this"/"Undo" directly on each
  entry, calling the same confirm/unconfirm endpoints as the Meal Plan
  page.
- **The Inventory priority star required the full edit form to toggle**
  one boolean. Now a direct inline toggle via the same `PATCH`.

**Deliberately not attempted this pass:** wiring the diet-quality score
(or any LDL-specific compliance check) back into generation as a real
feedback loop. The score is HEI-2020-based — a generic healthy-eating
index with no soluble-fiber/saturated-fat-specific component — and nothing
verifies a generated plan actually honored the Portfolio-diet guidance
it was prompted with, the way `allergen_service` deterministically
checks every generated plan against restricted allergens. Building a
comparable LDL-specific verifier requires citing real clinical
thresholds (soluble fiber grams/day, saturated-fat percent of calories,
etc.) the way the bundled knowledge corpus already does for everything
else — inventing one in a rush would be exactly the kind of unverified
claim this project's own house rules refuse to ship. Worth doing
properly, not worth forcing into one session.

**Resolved 2026-11-30:** wearable AI extraction is now schema-constrained (`ExtractedWearableReport`,
max 90 entries; its lbs->kg conversion is still asked of the model, unlike bloodwork -- a candidate to move
into Python); `RecipeIngredient.resolved_at` now reaches `RecipeIngredientRead` through `_to_read`;
the `datetime.utcnow()` test warnings are gone; recipe-list pagination was re-measured and deliberately
left out (see the gotcha above).

## LLM gateway, activity feedback, model pickers (2026-11-30)

- **All LLM traffic goes through `ollama_client._client()`**, which sends `X-Gate-Caller: chef`.
  On this host the `ollama_base_url` setting (DB, Settings UI) points at **ollama-gate**
  (`http://host.docker.internal:11435`, project `~/projects/ollama-gate`), a FIFO proxy shared with
  Fiduciary and media-api so one app's request never loads a second model under another's. Verified
  live 2026-11-30 (setting read through `/api/system/settings`). Do not add a second code path that
  builds its own `ollama.Client` or hits `/api/*` directly for generation. The repo's *default*
  base URL stays `:11434` (this repo is public; the gateway is this host's choice).
- **Activity feedback:** `services/llm_gate_service.py` reads the gateway's `GET /queue` and
  `GET /api/system/llm/status` turns it into `waiting` (who is ahead) / `active` / `busy_other` /
  `idle`; `unknown` means no gateway (plain Ollama). `hooks/useLlmStatus.js` polls it only while a
  job is in flight; shown in `JobsBadge` and under the chat input.
- **Model pickers:** `GET /api/system/llm/models` (`/api/tags` + `/api/show` for capabilities,
  cached 30 s). `/api/show` is NOT exempt from the gateway queue, so capability lookups use a short
  timeout and an unknown-capability model is kept in the list rather than hidden. Settings renders
  `<select>` for the four model keys; falls back to a text box if the server is unreachable.
  `bge-m3` and `bge-m3:latest` are treated as the same model in the UI.

## Lab-report import (2026-11-30) — read before touching bloodwork

Free-text "ask a 9B model for JSON and do the unit math" was replaced:
1. `lab_parse_service.py` — pure, deterministic. Exact-match label table (never substring: ratios,
   non-HDL, VLDL must not become LDL), value/unit/flag/reference parsing, thousands separators,
   label-over-value layouts, CSV, qualified values (`<10`) refused as numbers, exact unit
   conversion, plausibility ranges, collected-vs-reported date selection, per-row provenance.
2. `lab_import_service.py` — runs (1); only if it finds < 3 results (or for photos/scanned PDFs) asks
   the model to *copy* rows (`ExtractedLabReport` schema, `maxItems` bounded, no arithmetic),
   interprets them with the same Python, and **refuses any text-sourced model row that cannot be
   found in the document text**. Image rows are kept but flagged unverifiable.
3. Fixtures in `backend/tests/fixtures/lab_reports/` (Quest, Labcorp w/ previous-result column,
   MyChart stacked, CSV) + a hand-built PDF round-trip. **When a new portal layout fails, add its
   text as a fixture and fix the parser — do not loosen label matching.** All fixtures are
   synthetic; replace/add with de-identified real exports when available.
- Not stored by design: qualified values, Lp(a) without a printed unit, anything outside the
  plausible range. Non-HDL / direct-vs-calc LDL / VLDL have no columns yet (candidate follow-up).
- The preview UI shows method, per-field provenance and warnings (`HealthPage.jsx`), and now carries
  ApoB / Lp(a)+unit / HbA1c / waist through confirm (they were previously dropped on the way in).

## Health data: encryption, extra labs, identity, dedup, overview (2026-11-30)

- **Encrypted at rest:** every result column of `HealthMetricEntry` (and `notes`) uses
  `models/encrypted_types.py` (Fernet via `secrets_crypto`, stored as TEXT). Not filterable/sortable
  in SQL by design; `entry_date`, member id, `lpa_unit`, `source` stay plaintext. Migration
  `c3a9e7b5d1f2` rewrites the table and encrypts existing rows (tested on an old-schema DB in
  `test_health_encryption_migration.py`). **Back up before the first deploy of it.** Reads tolerate
  pre-encryption values; an undecryptable value raises (a mismatched `secrets.key` should be loud).
  Limit: the key sits on the same volume (and in backups), so this guards a stray `.db` copy only.
- **Metric registry:** `services/health_metrics.py` is the one list (label, unit, group, typical
  range, short diet hint). Adding a metric = registry entry + model column + Create/Update/Read/
  Preview schemas + `lab_parse_service.ANALYTES` + a row in `frontend/src/utils/healthFields.js`.
  Ranges are commonly printed adult intervals (sex-specific where it matters); tTG-IgA is never flagged.
- **Planner:** `health_service.out_of_range_summary` adds "outside typical lab range: ..." (flagged
  metrics only) to each member's health line.
- **Identity check:** `lab_parse_service.find_patient` + `lab_import_service.match_patient`; statuses
  match / possible / mismatch / conflict / ambiguous / unknown. Name and DOB are shown, never stored.
  The Health page pre-selects the matched member, blanks the choice on mismatch, and confirms before
  saving under a non-matching member.
- **Dedup:** import preview confirms through `POST /api/health/metrics/import-row`
  (`health_service.merge_import_row`): created / merged (blanks only) / duplicate / 409 conflict
  (nothing written). Manual `POST /metrics` is unchanged.
- **Health page is sub-tabs** (Overview / Log & trends / Import results / Household / Knowledge files, remembered in localStorage `chefHealthTab`; `npm run ssr-probe` renders each). The import preview is a wrapping card per row, not a table.
- **Overview:** `GET /api/health/overview` -> `ResultsOverview.jsx` (metric rows x member columns,
  latest value + its own entry date, N/A for gaps).
- Not built: manual-entry inputs for the new metrics (import and API only), per-person access
  control, whole-database encryption (SQLCipher) -- column-level was chosen as portable and testable.

## Per-member eating targets (2026-11-30)

`HouseholdMember.dietary_pattern / net_carb_limit_g / diet_notes` (migration `d5b2f8a1c7e3`, all
nullable = follow the household). `dietary_pattern_service` now holds a `keto` preset and the
per-member prompt section (`member_targets_for_prompt` / `format_member_targets_section`): omitted
entirely when nobody has individual targets, so existing households send an unchanged prompt. The model
returns optional `person_variants` per entry, folded into `notes` ("Per person -- Name: ...") by
`fold_person_variants` -- deliberately no new entry column. `compute_net_carb_checks` (net = carbs - fiber,
per person, floor when data is missing: can hide an overage, never invent one) feeds
`net_carb_checks` on the nutrition summary and the panel. Not built: a per-person servings/portion model
(the summary still assumes one serving of every meal each), seasonal rules, per-person meal times.

## Gemini / external-assistant bridge (2026-11-30)

No API link (a consumer Gemini subscription is not API access); copy and paste only.
`gemini_brief_service.build_brief` -> `GET /api/system/gemini-brief`: restrictions first as hard rules,
per-member targets, pantry NAMES + expiry (no prices), current plan, and the `chef_plan` reply format.
Health is excluded by default; opt-in lists only "test (high/low)" via `health_service.out_of_range_labels`
(never values). `external_plan_service.parse_external_plan` -> `POST /api/meal-plans/import-external`:
deterministic, no model; returns the same shape as `/generate` so the existing review step, allergen
check and `POST /api/meal-plans` confirm are reused. Title matching only accepts a single exact/>=0.8
Jaccard match (ambiguity is never guessed); unmatched + ingredients -> proposed new recipe
(source `ai_generated`, absence-claim tags stripped by `coerce_recipe_fields`). Calendar: share Chef's
Google Calendar view-only (one-way push; edits are not read back).

## Guided tour and WIKI

`components/GuidedTour.jsx` + `tourSteps.js` (data-driven; `data-tour` attributes on the nav links;
auto-starts once per browser via `localStorage chef.tour.done.v2` (bumped when the tour grew so everyone sees it once more); header button "Take the tour"
dispatches `chef:start-tour`). `npm run ssr-probe` fails if a tour step's `wiki` id is not a real
`WIKI_ENTRIES` id. Add a tour step when you add a page; add/refresh the WIKI entry in the same commit.

## Household context this app is designed around

Two-person household, gluten-free (celiac-friendly) requirement, quick
preparations preferred, leftovers welcome, sedentary-lifestyle-oriented
meals aimed at reducing LDL cholesterol; weight loss is not a core goal
though both members are moderately above ideal weight. Household size
defaults to 2 but is a customizable variable, not a hardcoded assumption.

## House rules for whoever (or whatever) is working in this repo

- Ground claims in this repo's actual code/config, not in what a similar
  app would typically do — this project's own history (the safety-claims
  and hardware-selection gotchas above) is full of costly guesses that
  turned out wrong.
- Centralize visual styling through CSS rather than scattered inline
  styles (verified as of the last audit: exactly one inline `style={{}}`
  in the whole frontend — keep it that way).
- Every AI-driven intake path (recipe import, vision-based inventory
  scanning, receipt parsing) is preview-then-confirm through the same
  endpoint a manual entry would use — never a silent auto-write. Chat
  proposes; it does not apply.
- Update this file in the same commit as any change that makes a
  statement above wrong (a new checkout arrangement, a changed default
  model, a resolved backlog item, a new gotcha worth not re-learning).

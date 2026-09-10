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
gotten wrong before). Ollama auto-splits a model across both visible
GPUs when it doesn't fit on one. Before recommending or changing any
Ollama model:

1. Confirm the real combined VRAM budget (dual-GPU total).
2. Get or run a current `docker exec -it ollama ollama list` — do not
   assume what's pulled. The default chat model has been
   `qwen3.6:27b` (set in `settings_service.py`), but treat that as
   historical, not current-state fact — check the live setting.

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
  value if it's not a valid Fernet token — never raises.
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
- **`GET /api/recipes` has no pagination** and was measured at 603 KB
  for 129 recipes with a full-fat serializer — flagged as the thing most
  likely to become a real problem as the recipe count grows further.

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

## Known backlog snapshot (as of 2026-08-16 capstone review — check
## PROJECT-PLAN.md for current state, this will drift)

Highest-value open items at last review:

- No pagination on `GET /api/recipes` (see above) — a growing problem as
  more recipes are imported.
- No consumption log: the app records what was *planned*, never what
  was *eaten*, which limits the nutrient roll-up and diet-quality score
  to describing a plan rather than a person. (Status: a consumption-log
  and diet-quality-score pass has since landed per recent commit
  history — verify current state rather than assuming this is still
  open.)
- `HealthMetricEntry` lacked ApoB, Lp(a), HbA1c, waist circumference,
  and the bundled nutrition knowledge corpus predated the 2026 ACC/AHA
  dyslipidemia guideline (2026-03-13). (Status: recent commit history
  shows this has also been worked — verify rather than assume.)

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

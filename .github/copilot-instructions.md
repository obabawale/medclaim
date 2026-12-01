# Copilot instructions: med-claim-lite

Python 3.12 claims and billing service. FastAPI (API layer only), SQLite, no
network or Docker. The codebase spans three coding eras. New code follows the
era-3 style described below. Read `docs/domain-primer.md` before changing
billing logic, and `docs/adr/` before touching anything that looks odd.

## Commands

Setup (once): `python -m pip install -e ".[dev]"`

- `make test`: seeds `medclaim.db` from `seed/data/*.json`, then runs pytest.
- `make lint`: runs `ruff check .` (line length 100).
- `make run`: serves the API at http://localhost:8000.
- Single test: `python -m pytest tests/test_statement_history.py::test_statement_totals_sum_to_balance`
- Single file: `python -m pytest tests/test_contracts.py`
- Lint one file: `python -m ruff check medclaim/api.py`

Tests do not touch `medclaim.db`. The `_seeded_db` fixture in `tests/conftest.py`
builds a fresh database in `tmp_path` and calls `db.set_active_db()`.

## Architecture

Request flow for `/patients/{id}/statement`:

`medclaim/api.py` (Pydantic response models) → `medclaim/billing/statement.py::build_statement()`
→ `medclaim/db.py::connect()` (SQLite) and `medclaim/billing/contracts.py::resolve_contract()`.

Other entry points: `billing/history.py::get_statement_history()` and
`claims/claims.py::void_claim()`. Tests call these modules directly, not HTTP.

Two things here surprise people:

- `build_statement()` writes a row to the `statements` table and commits on
  every call. Reads through it are not side-effect free.
- The `Statement` returned by `build_statement()` has `rendered_text` attached
  dynamically. The dataclass in `medclaim/models.py` does not declare it.

The database path is process-global (`db.set_active_db` / `MEDCLAIM_DB`). Do
not thread a connection handle through new functions. Call `db.connect()`.

## Era-3 conventions (use these for new code)

- Start modules with a docstring and `from __future__ import annotations`.
- API routes are thin. Put request and response shapes in Pydantic `BaseModel`
  classes at the boundary, and map from domain objects explicitly. Do not
  return raw dataclasses or rows from routes.
- Money is always integer cents (`*_cents` names). Never introduce floats or
  dollar values.
- Use `conn = db.connect()` with `try`/`finally: conn.close()`, and parameterised
  SQL (`?` placeholders). Never build SQL with string formatting.
- Comment only where the reason is not obvious, such as an ADR reference or a
  legacy constraint.

## Domain rules that are easy to break

- **Voided claims (ADR-002):** `claims.is_deleted` is tri-state. Filter with
  `is_deleted IS NOT 1`. Never use `= 0`, because it drops era-1 rows where
  the flag is `NULL`. Void with `claims.void_claim()`. Do not call
  `void_claim_legacy()` from new code.
- **Contracts (ADR-003):** rates depend on the claim's service date. Use
  `contract_for_date(payer_id, service_date)` for new billing code. Do not use
  `current_contract()`. `resolve_contract()` still ignores the date. This is a
  known, unfixed issue (ADR-003 status note; ticket T-101). Do not copy its pattern.
- **Legacy renderer (ADR-004):** `render_statement_legacy()` and the
  `/statement.txt` route are frozen. Do not extend them, add callers, or
  "modernise" their output. A downstream print job parses that exact text.
- **PHI:** patient name and MRN must never be logged or added to log lines.
  `claims.void_claim_legacy()` does this and is an example to avoid.

## Tests

- Write tests in `tests/` using the existing fixtures:
  - `client` gives a seeded database.
  - `seed` (`SeedHelper`) adds claims via `seed.claim(...)` and `seed.claims(...)`.
  - `mocker` (pytest-mock) patches collaborators, as in
    `tests/test_statement_history.py::test_build_statement_calls_contract_service`.
- Use `Contract` from `medclaim.models` when stubbing contract lookups.

## Linting and legacy code

`pyproject.toml` runs ruff over everything except `medclaim/billing`,
`medclaim/claims`, `medclaim/repo`, `medclaim/notify`, and `seed/generate.py`.
Those are era-1 and era-2 and are intentionally not lint-clean. Do not clean
them up as a side effect of other work (ADR-001). Change them only when a
task requires it, and write a test first.

Naming is inconsistent across eras (`patient_id`, `pat_id`, `member_ref`).
Match the naming of the module you are editing. Use `patient_id` in new
era-3 code.

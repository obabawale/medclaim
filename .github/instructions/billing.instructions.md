---
applyTo: "medclaim/billing/**"
---

# Billing module rules

Preserve era-1 behavior; extract small pieces rather than rewriting modules.
Read the relevant ADR before changing billing behavior.

- **Money:** integer cents only. Format as dollars/cents only at an export or UI boundary; never use floating-point arithmetic.
- **Identifiers:** use `patient_id` in new code, not `pat_id` or `member_ref`.
- **Contracts:** read ADR-003. Resolve by claim/service date with
  `contract_for_date()` or the `resolve_contract(payer_id, service_date)` wrapper.
  `current_contract()` ignores renewals and is unsuitable for older claims.
- **Voids/history:** read ADR-002. Filter claims with
  `WHERE is_deleted IS NOT 1` so `0` and `NULL` remain active and `1` is hidden.
  Use `void_claim()` for new voids.
- **Balance:** `charges - adjustments - remittance payments`. Contract allowance
  estimates never affect the balance.
- **Safety:** never log patient names or MRNs.
- **Legacy:** `build_statement()` is untested; add safety-net tests before
  changing it. `render_statement_legacy()` is frozen and has one caller; do not
  change or add callers. `member_aging()` is unfinished; do not extend it.
- **Tests:** add focused pytest coverage before behavior changes, including
  renewed contracts, tri-state voids, cents-based totals, adjustments, and
  remittance balances.
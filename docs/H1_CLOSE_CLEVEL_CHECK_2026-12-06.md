# H1 close vs. missing C-level scores — read-only check

**Date:** 2026-12-06 (≈17:00 UTC) · **Mode:** read-only (live `workflow_entity` + `epe_2026` SELECTs) · **Nothing written to live.**

## Question (owner)

If H1 is closed now, while no C-level score has been entered, and C-level enters scores during H2 —
are they averaged into H1, or used as the basis?

## Answer

Neither. They land in H2 only. H1 is frozen without the C-level channel and cannot receive it later.

## Evidence

Live state (SELECT): H1-2026 id 2 `active`, started `2026-08-26 10:08:54Z`, parent 5 (Annual 2026, draft).
H1 evaluations by source: manager 71, subordinate 49, self 70, **`c_level_direct` 0**. `period_results` 0.

Live `API: Manage Periods` (`M9ljMDdO1mIl8m1h`, updatedAt `2026-08-26 08:52:44.784Z`):

- `Build Close Dataset Query`: CTE `c_level_direct_scores` filters `e.period_id = <closed period>`.
  Only scores already stored in H1 are read.
- `Compute Close Results` / `finalOf`: a `c_level_only` cell with no C-level score is `null` and is
  skipped — it enters neither `final_rating` (mean of non-null cells) nor `bonus_index` (Σ cell × coef × weight × grade).
  Manager-channel scores on criteria 1/10 (BUG-074) are excluded by `cd.c_level_only = false`.
- No precondition checks C-level coverage. Close refuses only: not found, container, already closed,
  annual, not active, zero participants.
- Close is one atomic INSERT + `status='closed'`; no route updates or deletes `period_results`;
  activation rejects a closed period.

Live `API: Submit Evaluation` (`tUxHoRn38rJVDxWv`, updatedAt `2026-08-24 06:10:02.58Z`):
`period_id` is taken from the single `is_active AND status='active'` leaf period that is started.
After H1 closes, every new C-level score is written with H2's `period_id`.

Annual roll-up (same workflow): rating = AVG of persisted `final_rating` over in-scope children;
index = SUM of persisted `bonus_index`.

## Consequence if H1 is closed now

- Every H1 row loses criteria 1 (weight 5.00) and 10 (1.60) — 6.6 of 19.8 total weight, the two
  heaviest. H1 `bonus_index` is built from the manager channel alone; `rating_c_level_direct` is NULL.
- C-level scores entered in H2 count in H2 only. Annual index = H1 (no C-level) + H2 (with C-level);
  annual rating = mean(H1 without C-level, H2 with). C-level weighs half of what the methodology
  assigns for the year.
- Not recoverable through the product. Only path back is a DB restore of the pre-close dump.

## Recommendation

Have the three C-level writers (admin 2, c_level 18, 47) enter `c_level_direct` in H1 first, then close.
H1 may stay active as long as needed (D-0820-14).

## Filed

BUG-084 — close does not warn when `c_level_only` cells are empty.

---

## Fix (same day, owner asked «поправь BUG-084»)

**Behaviour.** `POST /api/periods/close` answers **409 `CLEVEL_COVERAGE_INCOMPLETE`** while any
participant who is in scope, `can_be_evaluated`, not `admin`, and has at least one `c_level_only`
cell, has an empty `c_level_only` cell. The body carries `clevel_coverage {evaluable, complete,
missing}` and `clevel_missing [{user_id, full_name}]`. Close proceeds only with
`acknowledge_clevel_gap: true` (literal boolean). A successful close returns `clevel_coverage`.
The check runs in `Compute Close Results` before any SQL is built, so a refusal writes nothing.
`/admin/periods`: the close modal shows the counts, a collapsible list of names, and a checkbox
«Понимаю и закрываю период без недостающих оценок C-level»; the submit stays disabled until the
name is typed **and**, if a gap was reported, the box is ticked.

Design choice (mine, reversible): an override rather than a hard block, because closing without
C-level can be a legitimate owner decision; the irreversible step now requires knowing the gap.

**Changed:** `scripts/build_route_guard_workflows.py` (Validate Period Close passes the flag; dataset
adds `u.full_name`, `u.can_be_evaluated`; compute adds the check; format returns coverage),
`src/pages/AdminPeriods.jsx`, tests `periodsHierarchy.test.js` (+4), `moneyScreenGuards.test.js`
(literal-shape assertion updated to the new state shape, intent kept), new
`scripts/deploy_clevel_close_guard.py`. Commit `4002e4c`.

**Before editing:** the generator output equalled live node-for-node (70/70, parameters, credentials);
the tracked `route_guard_h1/manage-periods.json` is stale (three nodes behind live) — BUG-045 pattern.

**Proof.**
- `npm test` 478/478. ESLint could not run: `@eslint/js` missing from local `node_modules` (environment, not this change). `vite build` ran inside the deploy script.
- Live H1 rows, read-only (`default_transaction_read_only=on`): old and new close-dataset SQL each
  return 89 rows. New compute without flag → 409, coverage **0 / 72**, 72 names, no SQL.
  New compute with flag → INSERT SQL **byte-identical** to the live pre-change node's output on the
  same rows (in scope 78, no-data 6). Money-neutral.
- Deploy: backup `backups/2026-12-06-bug084/manage_periods_live_before_20261206T165608Z.json`;
  `API: Manage Periods` updatedAt `2026-08-26T08:52:44.784Z` → **`2026-12-06T16:56:08.536Z`**, active
  before/after, live graph equals generator after PUT, Auth Guard `2026-08-18T16:34:30.674Z`
  unchanged; 37 active workflows. Public `GET /api/periods` and `POST /api/periods/close` → 401
  `TOKEN_MISSING`. Frontend release **`20261206T165621Z`** (rollback `20260906T135041Z`), bundle
  `AdminPeriods-CogSohNQ.js` carries the new code.
- Live data after: evaluations 190, scores 648, corrections 0, period_results 0, H1 `active/true`.

**Not verified:** the 409 through the real n8n runtime and the modal in a browser. Triggering it on
live means calling close on H1; if the guard failed at runtime, H1 would close irreversibly. Not
done. Worst case of a runtime failure equals the pre-fix behaviour. A stand proof would close this.

**Residual:** the acknowledgement is not persisted (no column records that a close was acknowledged
with a gap); `closed_by` and `closed_at` are. Adding it needs a migration.

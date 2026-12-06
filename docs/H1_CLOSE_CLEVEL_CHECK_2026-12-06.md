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

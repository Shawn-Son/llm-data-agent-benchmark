# Go / no-go for trial 1 (2026-12-01)

Spec: `docs/superpowers/specs/2026-11-30-midrun-intent-checks-design.md` (FINAL v4), Sec. 8 checklist.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Archives preserved, binary pinned | GO | `docs/midrun/preserve.json`: three scratch archives copied and sha256-verified; Claude Code 2.1.317, sha256 `eb2244…` equals the November manifests |
| 2 | Equivalence verdict recorded | GO (fallback) | `docs/midrun/equivalence.json`: no hooked variant is identical to `--bare` (CLAUDE_CODE_SIMPLE=1 disables hooks; minimal mode uses one-line tool descriptions no flag reproduces). Pre-registered A2 fallback: variant `sp` (same model, minimal system prompt, Bash/Read/Edit with identical input schemas, no added context blocks); differences recorded. Claims rest on same-day B; November rows go under "different harness" |
| 3 | Tests green | GO | 142 tests pass locally and on Great Lakes; `git diff main` shows no change to existing harness files |
| 4 | Split, cards, rules, prompts frozen | GO | split seed 0 (`docs/midrun_split.json`); 104 cards (103 ok, imdb q2 empty after 2 retries -> no checks in any condition); held-out cards not opened; replay tuning 2 iterations on dev only; tag `midrun-freeze` |
| 5 | Pilot | GO | 4 dev questions x 5 conditions, 20/20 completed in 14 min (job 55334). Warnings delivered only in M and G; P round 2 ran only with round-1 would-warns; S round 2 ran once. Checker <= $0.015 and <= 91 s per question. Hook fired on every successful tool call. Pilot runs discarded |
| 6 | Isolation probe | GO (with note) | job 55715: 5 visible PIDs (no other sessions), `cat ../card.json` and `../midrun_checks.jsonl` refused, no condition string or other condition path visible. The env check flagged only the opaque directory path, the job name and `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS` (contains "round"); these are identical across conditions and reveal no condition |
| 7 | Blocks and scheduling | GO | 6 blocks of the 104 questions, each block runs B, M, G, P, S in a seeded random order with 6 concurrent sessions; 3 blocks in parallel (18 sessions, the November peak); finalize after all blocks |
| 8 | Budget | GO | pilot: agent ~$0.01 and checker ~$0.005 per question-condition; trial 1 estimate ~$10-25 in total |

Replay gate (dev, iteration 1, 78 old Haiku runs): would-warns per right run median 1 (gate <= 2); related-field warning on 6 of 8 review-labelled cohort/temporal runs (strict hit on the divergence step: 3 of 8). Iteration 2 changed one rule (listing more rows than the requested limit is not a ranking mismatch).

Decision: **GO** for trial 1 from tag `midrun-freeze`.

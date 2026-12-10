# Why questions fail in both conditions of the `derived` live A/B (round of 2026-12-01)

Source: `live_derived.md` (69 questions of the 11 datasets with generic derived tables, 3 trials per condition;
probe-silent 155/207, derived 159/207, Fisher p = 0.73). The questions below fail in both conditions (or lost/gained
one trial). Diagnosis from the session transcripts, the questions' `validate.py` and ground truth (read for
evaluation only).

Derived tables were actually queried (a `FROM`/`JOIN` on one of them) in 106 of the 207 derived sessions; never in
crmarenapro (0/39). Two derived-condition passes are grader artifacts (a hedged answer naming several candidates):
crmarenapro q12 trial 2 and googlelocal q2 trial 1.

| Question | What goes wrong | Category | Data-grounded remedy (generic?) |
|---|---|---|---|
| usaspending q1, q2, q5, q9 | 95% of `contract_amounts.amount_text` is prose ("mid-six-figure investment"); exact amounts are not in the data, the ground truth uses hidden true amounts. Agents report the exact-only count or a band estimate near the truth | benchmark data | A parse-coverage check on numeric-described columns explains it; nothing gives the exact integer |
| usaspending q4 | All 6 trials answer DHS; 3 fail because the grader takes the last `agency: ...` / `**...**` match | grader | none (validate.py) |
| usaspending q6 | 57 vs ground truth 56: one trailing-comma name pair ("AT&T CORP.,") | ground truth / ambiguity | none |
| DEPS_DEV_V1 q1 | Finds the right ranking, then drops names containing `>` as "dependency-path artifacts"; ground truth keeps them | ambiguity (filter the question does not state) | rerun without the agent's own unstated exclusion; report if the answer changes (generic) |
| GITHUB_REPOS q1 | Computes the graded 1/3 via the documented `id` join, rejects it as too sparse, uses the `sample_path` route | ambiguity (two join paths) | compute both join paths and report the disagreement (generic; cannot decide) |
| PANCANCER_ATLAS q1 | Groups by `histological_type`; the question's "not in square brackets" removes nothing there and is meant for `icd_o_3_histology` | cohort (which column) | a filter from the question that removes nothing on the chosen column: look for the column where it does (generic) |
| krama q8 | Right patient, wrong key column to match documents (participant number hits 5-15 noisy ids; the sheet `idx` matches 1:1) | ID join (key column choice) | try each candidate key column, prefer the 1:1 match (generic; the key search) |
| crmarenapro q12 | "In April 2023" put on CreatedDate instead of the contract signing date; **the date_field fork was detected in all 6 runs but the condition was silent** | temporal (which date column) | surface the date-column fork with both answers (generic; exists) |
| crmarenapro q7 | Checks only the lower bound of a policy window (30 days after purchase), not the 365-day validity | temporal (window) | test both bounds of a window stated in policy text (generic extraction + date difference) |
| crmarenapro q2 | Two policies are violated in the data; the grader accepts one | ambiguity / ground truth | flag when several rules fire (does not pick the graded one) |
| crmarenapro q3 | 3/3 -> 1/3: judgment variance (planned tasks vs communications); no derived table was queried; p ~ 0.4 | noise | none |
| googlelocal q2 | `LIKE '%massage%'` on name/description misses a business whose reviews (not description) say massage | extraction (semantic category) | widen a keyword entity filter to linked text columns and report entities found only there (generic) |

## Patterns

- 7 of the 15 are benchmark issues (missing data, grader, ground-truth quirks): no agent-side method gets credit.
- None of the remaining failures is fixed by a derived table; the decisive step is a choice between readings
  (which date column, which grouping column, which join path, whether to drop rows the question does not exclude,
  which key column). Agents take the first reading that works and stop; in three cases they computed the graded
  answer and talked themselves out of it.
- The useful generic interventions are fork checks that recompute the alternative the agent did not take and report
  when the answer changes: date-column fork (already detected), filter-removes-nothing -> sibling column, unstated
  exclusion sensitivity, join-path agreement, keyword filter over linked text, 1:1 key column choice.

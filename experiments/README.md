# Offline experiments on DataAgentBench data

Each script needs the pinned DataAgentBench checkout with its data downloaded (`DAB_ROOT`, default
`~/DataAgentBench`) and no API key. Results are written to `results/<name>.json` and `.md`.

| Script | Question(s) | Module | Minutes |
|---|---|---|---:|
| `exp_imdb_join_audit.py` | imdb q6, q10 | `fdj.audit_join` | 1 (first run loads 4.5M rows into a temp sqlite file) |
| `exp_deps_extraction.py` | DEPS_DEV_V1 q1, q2 | `extract.extract_values` | < 1 |
| `exp_usaspending_amounts.py` | usaspending q1 | `extract.parse_amount`, `fdj.audit_join` | < 1 |
| `exp_cve_fdj.py` | cve q3, q8, q10 | `fdj.fdj_join` with the corruption code as oracle | 3-4 |
| `exp_crm_sql_verify.py` | crmarenapro q12 | `sqlverify` synthetic execution and intent cards | < 1 |

`exp_stepcheck_replay.py` replays finished trajectories through the Card -> Check -> Warn monitor (`dabcheck.stepcheck`):
it writes one intent card per question (one LLM call each; cards are kept and reused) and reports the warnings each run would
have received, by kind and by graded outcome. `--pilot DIR` reads DAB tool-call runs, `--events LABEL=TRIAL_DIR` the
104-question harness; `--llm-check` adds the LLM tier; `--labels` breaks wrong runs down by a labelled failure category. `--probes` resolves the cards' date forks against
the DAB data and runs the counterfactual probes on every SQL step; with `--no-api` and an existing `--cards` directory it makes no API call.

With an API key, the same modules run their LLM-backed parts: `python -m dabcheck verify-sql ...`,
`python -m dabcheck fdj left.csv right.csv --predicate "..."`, and `extract_values(..., llm=get_llm())`.

`live_probe.py` runs Claude Code sessions on single DAB questions with the `dabcheck.stepcheck` hooks, and needs an API key:
`--conditions probe probe-silent` (warnings sent, or recorded and not sent; `probe-answer` adds the optional check of how the
final answer is written), `--trials N`, `--tag NAME` to keep a round apart (`~/dab-live/runs-NAME`, `REPORT-NAME.md`), `--report`
to summarise a round. Each session runs in a bubblewrap jail that hides the DAB checkout and this repository; PostgreSQL dumps
are given to the agent as SQLite files and MongoDB datasets are not supported. On a compute node the batch script has to
`source /etc/profile.d/http_proxy.sh` first: the runner passes the proxy variables into the jail. The three rounds of
November 30 are in `results/live_probe_round{1,2,3}.md`.

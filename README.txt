README
======

Catching Silent Failures in Data Agents (CSE 584, Fall 2026)
Minhyeok Son, Kevin Zhang, Fu-Shiang Yang

A data agent can answer a question about a database with a plausible but wrong answer and raise no error.
We measured these "silent failures" for Claude Haiku 5.5 on DataAgentBench (DAB, 101 questions) and on
KramaBench (104 tasks). We compared a baseline with three methods:

  Method 1  intent card + a checker that probes the data after each filter or join (during the run)
  Method 2  derived tables that decode messy keys and values once (before the run)
  Method 3  an adjudicator session that is called when three attempts disagree (after the run)

Main result: only Method 3 is significant. On DAB it raised pass@1 from 66.3% to 71.3% (p = 0.019).
README.md gives the full results and the claims. docs/report/ holds the team report.
INSTALL.txt gives the exact setup commands.


========================================================================
SECTION 1. USAGE
========================================================================

All commands run from the top folder of the repository with the virtual environment active
(source .venv/bin/activate). Levels 1 to 3 refer to INSTALL.txt.

1.1 Without an API key or benchmark data (Level 1)
--------------------------------------------------

The small data for these commands is committed:
  experiments/results/final_dab_t123.json      per-question results of every policy on DAB
  experiments/results/final_krama_t123.json    the same on KramaBench
  experiments/results/answer_agreement_*.json  which of the three attempts gave the same answer, per question
  tests/fixtures/                              recorded agent event streams for the tests

  python -m pytest -q
      Runs the offline tests (439 tests, about 5 minutes).

  python experiments/exp_pool.py dab=results/final_dab_t123.json krama=results/final_krama_t123.json \
      --policies 'vote over 3' 'adjudication (high)'
      Pools two benchmarks and compares policies with one attempt over all 205 questions.
      Arguments: NAME=PATH pairs (paths relative to experiments/), and --policies with the policy names to compare.
      Prints a table of pass@1, difference, 95% bootstrap interval, questions up / down and sign-test p.

1.2 With benchmark data (Level 2, no API key)
---------------------------------------------

  python experiments/kramabench_adapter.py --repo <KramaBench clone> --out <dir>
  python experiments/kramabench_live.py --repo <KramaBench clone> --root <dir>
      Turns KramaBench into a benchmark root with DataAgentBench's layout, so that every script below runs on it.
      To use it, set DAB_ROOT=<dir>.

  python experiments/derive_tables.py
  python experiments/derive_generic.py
      Build the derived tables of Method 2. derive_tables.py writes the tables for cve, deps, krama, yelp and civic
      by hand-written programs. derive_generic.py writes the generic tables for every dataset with dabcheck.derive.

  The other offline experiments (FDJ join audit, DocETL extraction, SQL verification) are listed in
  experiments/README.md with their run times.

1.3 Agent sessions (Level 3, needs ANTHROPIC_API_KEY)
-----------------------------------------------------

  python experiments/live_probe.py --tag TAG --conditions COND [COND ...] --questions DATASET:N [...] \
      --trials T [--first-trial F] [--parallel P] [--budget USD] [--timeout S] [--cap-usd USD]
  python experiments/live_probe.py --tag TAG --report

  Runs one Claude Code session for each (question, condition, trial) in a bubblewrap jail that hides the ground truth,
  the grader, this repository and the other sessions. It grades each answer with the question's own validate.py.
  Sessions are written to $DAB_LIVE/runs-TAG/<condition>/<dataset>/query<N>/trial<T>/.

  Conditions of the main experiment:
    probe-silent   baseline; the checker records its findings and sends nothing
    probe          Method 1; the checker's warnings are sent into the session
    hybrid         Method 2; derived tables (hand-written where they exist, generic elsewhere)
    adjudicate     Method 3; the session reads three earlier attempts (DAB_ATTEMPTS) and gives its own answer.
                   Set DAB_EFFORT=high for the reasoning budget used in the report.
  Run `python experiments/live_probe.py --help` for all conditions, including the control policies and variants.

  Environment variables:
    DAB_ROOT       benchmark root (default ~/DataAgentBench)
    DAB_LIVE       folder for sessions (default ~/dab-live)
    DAB_ATTEMPTS   attempts the adjudicator reads (default $DAB_LIVE/runs-derived/probe-silent)
    DAB_EFFORT     reasoning effort passed to Claude Code (unset: CLI default)
    CLAUDE_BIN     path of the claude binary (default ~/.local/bin/claude)

  Analysis of finished sessions (each writes experiments/results/<name>.md and .json):
    python experiments/answer_agreement.py --runs runs-derived/probe-silent --trials 1 2 3
    python experiments/exp_final.py --trials 1 2 3 --agreement results/answer_agreement_runs-derived_probe-silent.json \
        --adj default=runs-adj1/adjudicate high=runs-adjhi/adjudicate
    python experiments/exp_full_methods.py --name dab
    python experiments/exp_alarm.py --name dab
    python experiments/exp_breakdown.py --name dab --agreement results/answer_agreement_runs-derived_probe-silent.json
    python experiments/exp_replication.py
  docs/report/README.md maps every table and figure of the report to its command.

1.4 Secondary experiments
-------------------------

  python native104.py --harness claude|codex --trial N [--method fdj|docetl|sqlverify|probe|probe-silent] --execute
      The 104-question harness of the November runs. It runs on Great Lakes under Slurm (see slurm/).
  python midrun104.py ...      mid-run intent checks (midpoint design)
  python final30.py ...        final30 design (piloted, not carried out)
  Write-ups: docs/secondary/NOVEMBER_REPRODUCTION.md, docs/METHOD_RESULTS.md, results/midrun/trial1/summary.md.


========================================================================
SECTION 2. MAJOR FUNCTIONS AND WHERE THEY ARE
========================================================================

Method 1: intent card and in-run checker (dabcheck/stepcheck/)
  card.py      make_card() writes the intent card (population, date field, window, aggregate, rank, output)
               from the question with one LLM call. normalize_card(), save_card() and load_card() handle the card.
  resolve.py   resolve_forks() checks the card's ambiguous date fields ("forks") against the data
               and picks a reading only when the data decide.
  trace.py     steps_from_events() and steps_from_tool_calls() turn the agent's shell and Python commands into steps.
  ops.py       turns a step into filter, join and aggregate operations.
  check.py     rule_findings() compares each operation with the card field it touches. finish_findings() runs at the end.
               llm_findings() is the optional LLM judge.
  probe.py     ProbeEngine runs counterfactual probes on the data after each filter or join: near spellings a LIKE
               misses, keys that find no partner, numbers cut by a pattern, unparsed date formats.
               Executor runs the probes' queries.
  session.py   Session keeps the state of one agent run and decides which findings to send. render() writes the warning.
  hook.py      handle() is the Claude Code PostToolUse and Stop hook that connects all of the above to a live session.

Method 2: derived tables
  dabcheck/derive.py             derive() builds generic derived tables: derive_values() decodes values found in
                                 text columns, and derive_keys() decodes join keys. write() saves the SQLite file and its README.
  experiments/derive_tables.py   hand-written programs for each dataset: cve(), deps(), krama(), yelp(), civic().
  experiments/derive_generic.py  runs dabcheck.derive on every dataset.

Method 3: disagreement and adjudication
  experiments/answer_agreement.py  groups the attempts whose final answers are the same (LLM judge, no grades).
  experiments/live_probe.py        prompt() and attempts_block() build the adjudicator's prompt from three attempts.
                                   The ADJUDICATE text tells it to find where the attempts split, check that point
                                   on the data and answer on its own, not by vote.
  experiments/exp_final.py         scores every policy (one attempt, vote over 3 and 5, re-answer, adjudication,
                                   stop early) on the same attempts, with bootstrap intervals and sign tests.
  experiments/exp_alarm.py         auroc(), boot_auroc() and self_check() score disagreement, the checker's warnings
                                   and a self-check as alarms.

Analyses of why the methods work or not
  dabcheck/diffwit.py           match_columns(), entity_key(), diff() and report() line up the rows behind each
                                attempt's answer and find the rows that separate the attempts ("where the split starts").
  experiments/diff_evidence.py  runs diffwit on the evidence tables of the attempts.
  experiments/exp_metamorph.py  build(), replay() and score(): the metamorphic test (rewrite stored values into
                                another format of the same column and re-run the agent's commands).
  experiments/exp_resolve.py    variants of the adjudication step (differential report, row-level vote, verify).

Benchmarks and grading
  experiments/kramabench_adapter.py, kramabench_live.py   KramaBench in DataAgentBench's layout.
  experiments/krama_grade.py   grade() extracts the final value with a model that never sees the ground truth,
                               then applies KramaBench's rule (success(), f1(), item_match()).
  dabcheck/dabdata.py          DABDataset reads a DAB dataset (SQLite, DuckDB, PostgreSQL dumps as SQLite).
  dabcheck/llm.py              LLM wraps the Anthropic API with a budget (BudgetExceeded) and a usage record (Usage).

Prior methods (secondary experiments)
  dabcheck/fdj/          Featurized-Decomposition Join for identifier joins (featurize.py, cnf.py, join.py).
  dabcheck/extract/      DocETL-style extraction pipelines with coverage reports (pipeline.py, gleaning.py).
  dabcheck/sqlverify/    Text-to-SQL verification: round trip (roundtrip.py), synthetic execution (synthexec.py),
                         cohort cards (cohort.py).
  dabcheck/midrun/       the midpoint design: card, check, warn (card.py, check.py, warn.py; v2 in check2.py, warn2.py).
  dabcheck/final30/      final30 conditions and cards.
  native104.py, codex104/run.py   the 104-question harness (session setup, sandbox, official grading).

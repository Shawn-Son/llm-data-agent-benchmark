# Catching Silent Failures in Data Agents

**CSE 584 (Advanced Database Management Systems), University of Michigan, Fall 2026**
Minhyeok Son · Kevin Zhang · Fu-Shiang Yang

[Team report (PDF)](docs/report/report.pdf) · [Team report (Markdown)](docs/report/REPORT.md) · [Where every number comes from](docs/report/README.md) · [Install](INSTALL.txt) · [Code map](README.txt)

A data agent can return a plausible answer that is wrong, without raising any error. We call this a *silent failure*.
In our runs, about one answer in three was wrong in this way (pass@1 66% on DataAgentBench, 70% on KramaBench).
We tested one fix at each point of an agent run, always with the same agent on the same questions:

- **Method 2**, before the run: derived tables that decode messy keys and values once (written by hand for some datasets, generated for the others).
- **Method 1**, during the run: an intent card plus a checker that probes the data after each filter or join.
- **Method 3**, after the run: an adjudicator session that is called when three attempts disagree.

![Pipeline: Method 2 before the run, Method 1 during the run, Method 3 after the run](docs/report/figures/fig01-pipeline.png)

## Headline results

Agent: Claude Haiku 5.5 in Claude Code. Every condition ran three trials per question. pass@1 is in percent.
Δ is the paired difference from the baseline on the same questions, and p is a two-sided sign test.

| Condition | DAB (101) | Δ | p | KramaBench (104) | Δ | p | Attempts per question |
|---|--:|--:|--:|--:|--:|--:|--:|
| Baseline | 66.3 | | | 69.6 | | | 1 |
| Method 1 · intent card + probes | 65.3 | −1.0 | 0.42 | 70.2 | +0.6 | 1.00 | ≈1 |
| Method 2 · derived tables | 70.0 | +3.6 | 0.46 | 67.0 | −2.6 | 0.54 | ≈1 |
| **Method 3 · adjudication** | **71.3** | **+5.0** | **0.019** | 71.5 | +1.9 | 0.27 | 3.43 / 3.24 |

**Disagreement is an alarm that needs no ground truth.** When three attempts give the same answer, one attempt is right
far more often than when they differ:

| Setting | Three answers agree | Three answers differ |
|---|--:|--:|
| Haiku, DAB (101 questions) | 78.7% (61) | 47.5% (40) |
| Sonnet, DAB (100 questions) | 86.8% (58) | 55.6% (42) |
| Haiku, KramaBench (104 tasks) | 76.5% (78) | 48.7% (26) |

As a ranking signal, disagreement reaches an AUROC of 0.70 on DAB, against 0.56 for the warnings of Method 1.

**Is it adjudication, or just more attempts?** These policies were run on the same DAB attempts:

| Policy | Attempts | pass@1 | Δ (95% CI) | p |
|---|--:|--:|--:|--:|
| Vote over 3 | 3.00 | 66.8 | +0.5 (−1.8, +2.8) | 1.00 |
| Re-answer the split questions | 3.40 | 68.3 | +2.0 (−0.8, +5.4) | 1.00 |
| Adjudicate the split questions (Method 3) | 3.43 | 71.3 | +5.0 (+1.0, +8.9) | 0.019 |
| Stop early, then adjudicate | 2.71 | 70.0 | +3.6 (0.0, +7.6) | 0.078 |

We reran Method 3 unchanged on fresh attempts (DAB trials 4 to 6), and it gained +5.6 points (p = 0.021).
Over both benchmarks together (205 questions) it gained +3.4 points (p = 0.007).

## What we can and cannot claim

- ✅ **Disagreement between repeated attempts flags silent failures.** We saw this for two models and on two benchmarks,
  with no labels and no rules about the data.
- ✅ **Spending more attempts on the split questions raises pass@1 over one attempt.** The gain held on fresh attempts.
- ⚠️ **Adjudication is not separated from simply re-answering.** On fresh trials, adjudication minus re-answering was
  +3.6 points with p = 0.27. On KramaBench, a vote over 3 scored higher than Method 3.
- ⚠️ **One agent model (Haiku 5.5).** Five reruns of the same baseline ranged from 58.4% to 68.3%, so effects under about
  ±5 points cannot be resolved. Methods 1 and 2 show no difference within that range, which does not mean they have no effect.
- ⚠️ **Disagreement misses wrong answers that all attempts share.** This happened on 14 DAB questions and 18 KramaBench tasks.
- ⚠️ **Our KramaBench grader is not the official one.** It extracts a value with a small model that never sees the ground
  truth, so our KramaBench scores are not comparable to the official leaderboard.

## Quickstart

Install with [INSTALL.txt](INSTALL.txt). The following runs offline: no API key and no benchmark data.

```bash
python -m pytest -q
python experiments/exp_pool.py dab=results/final_dab_t123.json krama=results/final_krama_t123.json --policies 'vote over 3' 'adjudication (high)'
```

The second command recomputes the pooled result from the committed per-question results (205 questions;
adjudication +3.4 points, p = 0.007).

## Reproducing the main experiment

New sessions need [DataAgentBench](https://github.com/ucbepic/DataAgentBench) at commit `61fb21e`, its data,
Claude Code 2.1.317, bubblewrap and an `ANTHROPIC_API_KEY`. We ran on U-M Great Lakes (Linux, Slurm).
One Haiku attempt costs about $0.016 on DAB and $0.007 on KramaBench.

```bash
export DAB_ROOT=~/DataAgentBench DAB_LIVE=~/dab-live

# Baseline: three attempts per question. The checker runs and records its findings but sends nothing.
python experiments/live_probe.py --tag derived --conditions probe-silent --trials 3 --parallel 8 --questions <DATASET:N ...>
# Method 1 (warnings sent) and Method 2 (derived tables: written for the dataset where they exist, generic elsewhere)
python experiments/live_probe.py --tag full101 --conditions probe hybrid --trials 3 --parallel 8 --questions <DATASET:N ...>
# Method 3: an adjudicator reads the three baseline attempts (DAB_ATTEMPTS). It is scored only on split questions.
python experiments/answer_agreement.py --runs runs-derived/probe-silent --trials 1 2 3   # groups the answers of the attempts (no grades)
DAB_EFFORT=high python experiments/live_probe.py --tag adjhi --conditions adjudicate --trials 3 --questions <split questions>
# Tables
python experiments/exp_final.py --trials 1 2 3 --agreement results/answer_agreement_runs-derived_probe-silent.json --adj default=runs-adj1/adjudicate high=runs-adjhi/adjudicate
python experiments/exp_full_methods.py --name dab                            # Methods 1 and 2 against the baseline
```

For KramaBench, first build a benchmark root in DataAgentBench's layout
(`experiments/kramabench_adapter.py`, then `experiments/kramabench_live.py`). Then run the same commands with
`DAB_ROOT` and `DAB_LIVE` pointing to that root. [docs/report/README.md](docs/report/README.md) maps every table and
figure of the report to the command and output file that produce it.

## Secondary experiments

These experiments came before the main one, and their results led to it. Each one keeps its own code, results and write-up.

| Experiment | When | Finding | Details |
|---|---|---|---|
| Baseline reproduction and repeated runs (terra in Codex CLI, Haiku in Claude Code; 104 questions) | Oct–Nov | terra 58.0%, Haiku 62.0% over two runs. Failures cluster in identifier joins, extraction, and cohort/temporal choices. | [docs/secondary/NOVEMBER_REPRODUCTION.md](docs/secondary/NOVEMBER_REPRODUCTION.md), [results/failure-review/](results/failure-review/FAILURE_REVIEW.md) |
| One prior method per failure category: FDJ, DocETL, Text-to-SQL verification | Nov 5 | No method fixed its target failures (61 / 67 / 71 of 104, against 66 / 63 for the baseline). | [docs/METHOD_RESULTS.md](docs/METHOD_RESULTS.md), [docs/METHOD_ANALYSIS.md](docs/METHOD_ANALYSIS.md) |
| Mid-run intent checks (the midpoint design: card, check, warn; conditions B/M/G/P/S) | Nov–Dec | No condition differed from the baseline (McNemar p ≥ 0.40). | [results/midrun/trial1/summary.md](results/midrun/trial1/summary.md), [docs/midrun/](docs/midrun/) |
| Progress after the midpoint (data-grounded probes, offline generalization) | Dec | Explains why the card did not work and what replaced it. | [docs/PROGRESS_NOTES.md](docs/PROGRESS_NOTES.md) |
| final30: terra with method conditions on 30 questions | Dec | Designed and piloted only. Not carried out (the team chose to focus on Haiku). | [docs/final30/remaining-runs.md](docs/final30/remaining-runs.md) |

## Run data

- **Per-question results** of every condition in the report are in [`experiments/results/`](experiments/results/)
  (`final_*`, `full_methods_*`, `alarm_*`, `breakdown_*`, `resolve_*`, `replication*`, `answer_agreement_*.json`).
  Results of the secondary experiments are in [`results/`](results/).
- **Raw session folders** of each attempt (prompt, event stream, commands, answer, grading) are being archived
  from the cluster under [`runs/`](runs/README.md). Agent scratch folders and benchmark data are left out.

## Repository layout

```
dabcheck/              library: stepcheck/ (Method 1), derive.py and derived/ (Method 2), diffwit.py (split analysis),
                       fdj.py, extract.py, sqlverify/ (prior methods), midrun/, final30/, llm.py
experiments/           runners and analyses of the main experiment; results/ holds their outputs
docs/report/           team report (LaTeX, PDF, Markdown, figures) and the map from numbers to commands
docs/secondary/        write-ups of the secondary experiments
codex104/, native104.py, midrun104.py, final30.py, finalize104.py
                       the 104-question harness of the secondary experiments (Codex CLI and Claude Code)
results/               results of the secondary experiments
slurm/                 Great Lakes batch scripts
tests/                 offline tests (no API key, no benchmark data)
```

## Citation

```bibtex
@misc{son2026silentfailures,
  title  = {Catching Silent Failures in Data Agents},
  author = {Son, Minhyeok and Zhang, Kevin and Yang, Fu-Shiang},
  year   = {2026},
  note   = {CSE 584 course project, University of Michigan},
  url    = {https://github.com/Shawn-Son/llm-data-agent-benchmark}
}
```

We build on [DataAgentBench](https://github.com/ucbepic/DataAgentBench) (Ma et al., 2026) and
[KramaBench](https://github.com/mitdbg/Kramabench) (Lai et al., 2025).

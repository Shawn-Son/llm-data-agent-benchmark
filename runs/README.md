# Raw run data

Status (2026-12-10): **being archived.** This folder will hold the raw session folders of every agent attempt behind
the report, copied from U-M Great Lakes.

## What each attempt keeps

| File | Content |
|---|---|
| `prompt.txt` | the prompt the agent got |
| `events.jsonl` | the agent's event stream (every tool call and its output) |
| `commands.json` | the commands the agent ran |
| `answer.txt` | the final answer |
| `grading.json` | the grade from the question's own `validate.py` |
| `result.json`, `manifest.json` | status, cost, timing and the harness settings |
| `stepcheck/` | Method 1: the intent card, the steps it saw and its findings (main experiment only) |

The agent's scratch folder (`work/`) and copies of the benchmark data are left out. They are large and hold no part of
the result. The benchmark data comes from DataAgentBench and KramaBench (see [INSTALL.txt](../INSTALL.txt)).

## Planned layout

```
runs/
  main/                 main experiment (Haiku 5.5, DAB 101 + KramaBench 104)
    dab/<run tag>/<condition>/<dataset>/query<N>/trial<T>/
    krama/<run tag>/<condition>/<domain>/query<N>/trial<T>/
  secondary/            November baseline and method conditions, mid-run checks, final30 pilots
```

Large archives go to the GitHub Release `runs-v1` instead of the git history. This file will list them with their
checksums.

Until then, the per-question results of every table in the report are in
[`experiments/results/`](../experiments/results/) and [`results/`](../results/).

# Key rewrites: proposed by an LLM, verified on the data

`experiments/exp_propose_joins.py`; LLM spend $0.00.

| Problem | smaller side | as written / best rule | program search | claude-opus-5-5 verified (precision) | claude-opus-5-5 first proposal, unverified (precision) | claude-haiku-5-5 verified (precision) | claude-haiku-5-5 first proposal, unverified (precision) |
|---|---|---|---|---|---|---|---|
| cve:kev~cves | 1583 | 0 / 0 | - | none accepted | 0 | none accepted | 15 (0%) |
| held-out:PANCANCER_ATLAS | 9646 | 0 / 9470 | - | 9470 | 9470 | 9470 | 9470 |
| held-out:bookreview | 200 | 0 / 200 | - | none accepted | - | 200 | 200 |
| held-out:crmarenapro | 78 | 78 / 78 | - | none accepted | 78 | none accepted | 78 |
| held-out:imdb | 134170 | - / 135252 | - | 40987 | 40987 | 40987 | 40987 |
| held-out:GITHUB_REPOS (negative control) | 24286 | - / 229 | - | none accepted | - | none accepted | - |

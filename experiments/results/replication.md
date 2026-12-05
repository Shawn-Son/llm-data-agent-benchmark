# Replication on fresh attempts (trials 4, 5; third attempt 6; adjudication runs-adjrep/adjudicate)

101 questions; the two attempts disagree on 39.

| Policy | pass@1 | 95% interval | difference from one attempt | 95% interval | up / down | sign test p | cost (attempts) |
|---|---|---|---|---|---|---|---|
| one attempt | 0.614 | 0.525 to 0.703 | | | | | 1.00 |
| retry on disagreement (third attempt, no adjudication) | 0.634 | 0.540 to 0.723 | +0.020 | -0.030 to +0.069 | 9 / 6 | 0.607 | 2.39 |
| early stopping with adjudication | 0.670 | 0.583 to 0.754 | +0.056 | +0.018 to +0.097 | 13 / 3 | 0.021 | 2.83 |

| Questions | n | one attempt | retry | adjudication |
|---|---|---|---|---|
| attempts agree | 62 | 0.774 | 0.774 | 0.774 |
| attempts disagree | 39 | 0.359 | 0.410 | 0.504 |

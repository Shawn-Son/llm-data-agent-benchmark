# Policies on dab: attempts runs-derived/probe-silent trials [1, 2, 3]

101 questions; the attempts disagree on 40 (first two attempts: 34). One attempt costs $0.0157 on average.

| Policy | questions | pass@1 | 95% interval | difference from one attempt | 95% interval | up / down | sign test p | cost (attempts) |
|---|---|---|---|---|---|---|---|---|
| one attempt | 101 | 0.663 | 0.581 to 0.746 | | | | | 1.00 |
| vote over 3 | 101 | 0.668 | 0.579 to 0.756 | +0.005 | -0.018 to +0.028 | 8 / 7 | 1.000 | 3.00 |
| any attempt | 101 | 0.752 | 0.663 to 0.832 | +0.089 | +0.053 to +0.129 | 18 / 0 | 0.000 | 3.00 |
| adjudication (default) | 101 | 0.693 | 0.607 to 0.776 | +0.030 | -0.010 to +0.073 | 14 / 6 | 0.115 | 3.42 |
| early stopping (default) | 101 | 0.677 | 0.587 to 0.762 | +0.013 | -0.026 to +0.053 | 13 / 8 | 0.383 | 2.70 |
| adjudication (high) | 101 | 0.713 | 0.627 to 0.795 | +0.050 | +0.010 to +0.089 | 15 / 4 | 0.019 | 3.43 |
| early stopping (high) | 101 | 0.700 | 0.614 to 0.782 | +0.036 | +0.000 to +0.076 | 15 / 6 | 0.078 | 2.71 |

| Questions | n | one attempt | adjudication (default) | adjudication (high) |
|---|---|---|---|---|
| attempts agree | 61 | 0.787 | 0.787 | 0.787 |
| attempts disagree | 40 | 0.475 | 0.550 | 0.600 |

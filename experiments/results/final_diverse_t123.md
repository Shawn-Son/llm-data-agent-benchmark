# Policies on diverse: attempts runs-diverse/attempts trials [1, 2, 3]

101 questions; the attempts disagree on 45 (first two attempts: 34). One attempt costs $0.0174 on average.

| Policy | questions | pass@1 | 95% interval | difference from one attempt | 95% interval | up / down | sign test p | cost (attempts) |
|---|---|---|---|---|---|---|---|---|
| one attempt | 101 | 0.657 | 0.574 to 0.736 | | | | | 1.00 |
| vote over 3 | 101 | 0.668 | 0.579 to 0.754 | +0.012 | -0.015 to +0.038 | 11 / 9 | 0.824 | 3.00 |
| any attempt | 101 | 0.752 | 0.663 to 0.832 | +0.096 | +0.059 to +0.135 | 22 / 0 | 0.000 | 3.00 |
| adjudication (diverse) | 101 | 0.706 | 0.620 to 0.789 | +0.050 | +0.013 to +0.086 | 17 / 4 | 0.007 | 3.43 |
| early stopping (diverse) | 101 | 0.701 | 0.616 to 0.785 | +0.045 | +0.012 to +0.079 | 16 / 6 | 0.052 | 2.65 |

| Questions | n | one attempt | adjudication (diverse) |
|---|---|---|---|
| attempts agree | 56 | 0.804 | 0.804 |
| attempts disagree | 45 | 0.474 | 0.585 |

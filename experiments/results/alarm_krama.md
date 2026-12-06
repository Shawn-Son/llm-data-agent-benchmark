# Telling right from wrong attempts without the ground truth: krama

104 questions, attempts [1, 2, 3] of runs-derived/probe-silent; pass rate 0.696.

| Signal | attempts | AUROC | 95% interval | pass rate of the most confident 50% | 60% | 75% | 90% |
|---|---|---|---|---|---|---|---|
| agreement, 3 attempts | 312 | 0.633 | 0.558 to 0.722 | 0.765 | 0.765 | 0.765 | 0.737 |
| agreement, 2 attempts | 208 | 0.638 | 0.563 to 0.722 | 0.786 | 0.786 | 0.786 | 0.749 |
| rules (no finding in the session) | 312 | 0.542 | 0.454 to 0.623 | 0.728 | 0.717 | 0.706 | 0.699 |
| self-check by the same model | 312 | 0.746 | 0.664 to 0.821 | 0.848 | 0.825 | 0.773 | 0.733 |
| agreement, ties broken by self-check | 312 | 0.751 | 0.670 to 0.834 | 0.850 | 0.818 | 0.765 | 0.739 |

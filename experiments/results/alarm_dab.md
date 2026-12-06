# Telling right from wrong attempts without the ground truth: dab

101 questions, attempts [1, 2, 3] of runs-derived/probe-silent; pass rate 0.663.

| Signal | attempts | AUROC | 95% interval | pass rate of the most confident 50% | 60% | 75% | 90% |
|---|---|---|---|---|---|---|---|
| agreement, 3 attempts | 303 | 0.695 | 0.602 to 0.783 | 0.787 | 0.787 | 0.758 | 0.701 |
| agreement, 2 attempts | 202 | 0.636 | 0.550 to 0.722 | 0.746 | 0.746 | 0.714 | 0.674 |
| rules (no finding in the session) | 303 | 0.564 | 0.487 to 0.642 | 0.710 | 0.710 | 0.688 | 0.672 |
| agreement, 5 attempts | 505 | 0.708 | 0.614 to 0.795 | 0.805 | 0.762 | 0.728 | 0.681 |
| self-check by the same model | 303 | 0.674 | 0.575 to 0.763 | 0.759 | 0.751 | 0.739 | 0.714 |
| agreement, ties broken by self-check | 303 | 0.747 | 0.647 to 0.837 | 0.847 | 0.792 | 0.760 | 0.716 |

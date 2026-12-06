# Method 1 and method 2 on every question (krama)

Baseline: runs-derived/probe-silent trials 1-3; methods: runs-full104, trials 1-3. Pass@1 = mean over questions of the pass rate over three trials. Up / down: questions whose pass rate rose / fell.

## method 1 (card + probes)

Sessions cost $2.25.

| Questions | n | baseline | method | difference | 95% interval | up / down | sign test p |
|---|---|---|---|---|---|---|---|
| all | 104 | 0.696 | 0.702 | +0.006 | -0.038 to +0.051 | 13 / 12 | 1.000 |
| baseline 3/3 | 62 | 1.000 | 0.957 | -0.043 | -0.086 to -0.011 | 0 / 6 | 0.031 |
| baseline 1-2/3 | 18 | 0.574 | 0.593 | +0.019 | -0.130 to +0.167 | 8 / 6 | 0.791 |
| baseline 0/3 | 24 | 0.000 | 0.125 | +0.125 | +0.028 to +0.250 | 5 / 0 | 0.062 |

| Dataset | n | baseline | method | difference | 95% interval | up / down | sign test p |
|---|---|---|---|---|---|---|---|
| archeology | 12 | 0.444 | 0.417 | -0.028 | -0.083 to +0.000 | 0 / 1 | 1.000 |
| astronomy | 12 | 0.667 | 0.750 | +0.083 | +0.000 to +0.167 | 3 / 0 | 0.250 |
| biomedical | 9 | 0.741 | 0.704 | -0.037 | -0.185 to +0.111 | 2 / 3 | 1.000 |
| environment | 20 | 0.717 | 0.717 | +0.000 | -0.133 to +0.150 | 3 / 4 | 1.000 |
| legal | 30 | 0.767 | 0.778 | +0.011 | -0.044 to +0.089 | 1 / 2 | 1.000 |
| wildfire | 21 | 0.714 | 0.714 | +0.000 | -0.127 to +0.095 | 4 / 2 | 0.688 |

## method 2 (derived tables)

Sessions cost $1.98.

| Questions | n | baseline | method | difference | 95% interval | up / down | sign test p |
|---|---|---|---|---|---|---|---|
| all | 104 | 0.696 | 0.670 | -0.026 | -0.071 to +0.019 | 10 / 14 | 0.541 |
| baseline 3/3 | 62 | 1.000 | 0.946 | -0.054 | -0.097 to -0.016 | 0 / 7 | 0.016 |
| baseline 1-2/3 | 18 | 0.574 | 0.500 | -0.074 | -0.241 to +0.093 | 6 / 7 | 1.000 |
| baseline 0/3 | 24 | 0.000 | 0.083 | +0.083 | +0.014 to +0.181 | 4 / 0 | 0.125 |
| table: generic | 71 | 0.732 | 0.718 | -0.014 | -0.070 to +0.042 | 9 / 9 | 1.000 |
| table: none | 33 | 0.616 | 0.566 | -0.051 | -0.111 to +0.000 | 1 / 5 | 0.219 |

| Dataset | n | baseline | method | difference | 95% interval | up / down | sign test p |
|---|---|---|---|---|---|---|---|
| archeology | 12 | 0.444 | 0.417 | -0.028 | -0.083 to +0.000 | 0 / 1 | 1.000 |
| astronomy | 12 | 0.667 | 0.667 | +0.000 | -0.111 to +0.111 | 2 / 2 | 1.000 |
| biomedical | 9 | 0.741 | 0.630 | -0.111 | -0.296 to +0.074 | 1 / 3 | 0.625 |
| environment | 20 | 0.717 | 0.750 | +0.033 | -0.100 to +0.150 | 5 / 2 | 0.453 |
| legal | 30 | 0.767 | 0.744 | -0.022 | -0.089 to +0.044 | 1 / 2 | 1.000 |
| wildfire | 21 | 0.714 | 0.651 | -0.063 | -0.159 to +0.016 | 1 / 4 | 0.375 |


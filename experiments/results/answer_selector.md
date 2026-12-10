# Learned answer selection over k=3 attempts (leave-one-dataset-out)

434 sessions (probe-silent, derived), 222 groups of 3. Accuracy of the kept answer:

| Method | accuracy |
|---|---|
| selector | 0.631 |
| agreement vote | 0.649 |
| random (pass@1) | 0.635 |
| oracle (any of k) | 0.712 |

| Held-out dataset | selector | agreement vote | random (pass@1) | oracle (any of k) |
|---|---|---|---|---|
| DEPS_DEV_V1 | 0.400 | 0.325 | 0.350 | 0.550 |
| GITHUB_REPOS | 0.391 | 0.391 | 0.391 | 0.391 |
| PANCANCER_ATLAS | 0.641 | 0.641 | 0.641 | 0.641 |
| bookreview | 0.833 | 1.000 | 0.889 | 1.000 |
| crmarenapro | 0.731 | 0.769 | 0.756 | 0.808 |
| googlelocal | 0.750 | 0.750 | 0.667 | 0.875 |
| imdb | 0.800 | 0.950 | 0.883 | 1.000 |
| krama | 0.800 | 0.900 | 0.867 | 0.950 |
| stockindex | 1.000 | 1.000 | 1.000 | 1.000 |
| usaspending | 0.400 | 0.400 | 0.383 | 0.450 |
| yelp | 1.000 | 1.000 | 1.000 | 1.000 |

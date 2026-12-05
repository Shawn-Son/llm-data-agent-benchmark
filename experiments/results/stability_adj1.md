# Run-to-run agreement as an alarm, and early stopping (offline)

101 questions, 303 baseline answers, 102 wrong. Mean cost: attempt $0.0154, adjudication $0.0141.

## Which answers are wrong? Four alarms

| Alarm | answers flagged | flagged that are wrong (precision) | wrong answers flagged (recall) | accuracy when flagged | accuracy when not flagged |
|---|---|---|---|---|---|
| attempts disagree (3 runs) | 120 | 0.53 | 0.62 | 0.47 | 0.79 |
| two attempts disagree (2 runs) | 91 | 0.58 | 0.52 | 0.42 | 0.77 |
| answer hedges (1 run) | 89 | 0.46 | 0.40 | 0.54 | 0.71 |
| no answer given (1 run) | 21 | 0.90 | 0.19 | 0.10 | 0.71 |

## Accuracy and cost per question

| Policy | pass@1 | cost per question | cost vs one attempt |
|---|---|---|---|
| one attempt | 0.663 | $0.0154 | 1.00x |
| three attempts, majority vote | 0.673 | $0.0462 | 3.00x |
| three attempts, adjudicate on disagreement | 0.693 | $0.0517 | 3.36x |
| two attempts; a third and adjudication only if they disagree | 0.689 | $0.0396 | 2.58x |

Two attempts agree on 70% of questions, so the early-stopping policy ends there for those.

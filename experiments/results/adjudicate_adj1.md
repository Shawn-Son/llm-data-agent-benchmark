# Adjudication of three attempts (adj1)

101 questions; adjudicating sessions cost $2.56. Disagreement trigger: an LLM judge finds more than one final answer among the attempts (40 questions).

| Questions | n | single attempt | vote | adjudicate (always) | pipeline (on disagreement) | oracle (any attempt) |
|---|---|---|---|---|---|---|
| all | 101 | 0.663 | 0.673 | 0.693 | 0.693 | 0.752 |
| attempts disagree | 40 | 0.475 | 0.500 | 0.550 | 0.550 | 0.650 |
| attempts agree | 61 | 0.787 | 0.787 | 0.787 | 0.787 | 0.820 |
| no attempt right | 25 | 0.000 | 0.000 | 0.107 | 0.067 | 0.000 |
| 1-2 attempts right | 18 | 0.500 | 0.556 | 0.593 | 0.593 | 1.000 |
| 3 attempts right | 58 | 1.000 | 1.000 | 0.977 | 0.994 | 1.000 |

## Questions the adjudication changed

| Question | attempts right | adjudicated | |
|---|---|---|---|
| DEPS_DEV_V1 q1 | 1/3 | 0/3 | loss |
| DEPS_DEV_V1 q2 | 1/3 | 3/3 | gain |
| agnews q2 | 0/3 | 1/3 | gain |
| agnews q4 | 2/3 | 3/3 | gain |
| bookreview q2 | 1/3 | 2/3 | gain |
| civic_unstructured q4 | 2/3 | 0/3 | loss |
| civic_unstructured q6 | 0/3 | 2/3 | gain |
| crmarenapro q4 | 3/3 | 2/3 | loss |
| crmarenapro q7 | 0/3 | 1/3 | gain |
| crmarenapro q13 | 3/3 | 0/1 | loss |
| cve q5 | 2/3 | 3/3 | gain |
| cve q7 | 2/3 | 3/3 | gain |
| cve q9 | 1/3 | 0/1 | loss |
| cve q10 | 1/3 | 0/3 | loss |
| googlelocal q2 | 1/3 | 1/1 | gain |
| googlelocal q3 | 2/3 | 0/3 | loss |
| imdb q6 | 1/3 | 3/3 | gain |
| imdb q9 | 2/3 | 3/3 | gain |
| imdb q10 | 2/3 | 3/3 | gain |
| krama q4 | 2/3 | 3/3 | gain |
| krama q8 | 1/3 | 3/3 | gain |
| music_brainz_20k q1 | 0/3 | 1/1 | gain |
| stockmarket q4 | 2/3 | 0/3 | loss |
| usaspending q2 | 0/3 | 1/3 | gain |
| usaspending q4 | 1/3 | 0/1 | loss |

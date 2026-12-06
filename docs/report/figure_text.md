<!--
Text for the figures in REPORT.md: the numbers behind each chart, or the content of each diagram in words.
One block for each figure label of report.tex ("## label"). make_md.py puts the block under its figure. It warns
when a number in a block is not in the source of that figure. A line "ok: ..." lists numbers that are right
but are not written in the figure source (they are checked by hand).
-->

## pipeline

Question → three attempts A, B and C (three separate sessions, same prompt) → “Same final answer?” (judged from the answers alone)

- **Yes: keep the answer.** 61 of 101 questions.
- **No: the adjudicator.** 40 of 101 questions. It does four things: (1) read the three attempts, (2) find where they split, (3) check that point on the data, (4) give one answer.

## hero

| Setting | One attempt | With the pipeline | Gain | *p* |
|---|--:|--:|--:|--:|
| DataAgentBench (DAB), 101 questions | 66.3% | **71.3%** | **+5.0** points | 0.019 |
| DAB, new attempts, 101 questions, cheaper form | \repBase% | **\repPipe%** | **\repGain** points | \repP |
| KramaBench, 104 tasks | 69.6% | **71.5%** | **+1.9** points | 0.27 |
| Both benchmarks, 205 questions | 68.0% | **71.4%** | **+3.4** points | 0.007 |

Sonnet, one attempt, on DAB: 73.0% (17× the cost).

## noise

| Run of the baseline | Pass@1 on DAB |
|---|--:|
| run 1 | 65.3% |
| run 2 | 65.3% |
| run 3 | 68.3% |
| run 4 | 58.4% |
| run 5 | 64.4% |
| mean of runs 1 to 3 (the baseline in this document) | 66.3% |
| mean of all five | 64.4% |

## warn

| Alarm | On wrong runs | On right runs |
|---|--:|--:|
| Card rules (162 recorded runs) | 24% (13 of 55) | 19% (20 of 107) |
| Card rules + LLM judge (the same runs) | 38% (21 of 55) | 31% (33 of 107) |
| **The three answers differ** (303 attempts on DAB) | **62%** (63 of 102) | 28% (57 of 201) |

## taxonomy

| What happens to the question | Questions | Note |
|---|--:|---|
| Haiku passes | 67 | |
| Benchmark or grader problem | 10 | amounts hidden in text, a grader that reads too little, no labels in the data |
| Sonnet fails in the same way | 9 | often the ground truth takes one of two fair readings |
| Sonnet passes | 8 | a stronger model fixes these |
| Neither model can do it | 7 | six are cve: keys in about 25 encodings |

The last four rows are the 34 questions that Haiku fails.

## alarm

| Setting | The three answers differ | The three answers are the same |
|---|--:|--:|
| Haiku on DAB (101 questions) | 47.5% right (40 questions) | 78.7% right (61 questions) |
| Sonnet on DAB (100 questions) | 55.6% right (42 questions) | 86.8% right (58 questions) |
| Haiku on KramaBench (104 tasks) | 48.7% right (26 tasks) | 76.5% right (78 tasks) |

## auroc

AUROC with its 95% interval. DAB: 303 attempts. KramaBench: 312 attempts. 0.5 is a coin.

| Signal | DAB | KramaBench |
|---|--:|--:|
| rule warnings | 0.564 (0.487 to 0.642) | 0.542 (0.454 to 0.623) |
| agreement, 2 attempts | 0.636 (0.550 to 0.722) | 0.638 (0.563 to 0.722) |
| **agreement, 3 attempts** (the alarm of the pipeline) | **0.695** (0.602 to 0.783) | **0.633** (0.558 to 0.722) |
| agreement, 5 attempts | 0.708 (0.614 to 0.795) | not run |
| self-check | 0.674 (0.575 to 0.763) | 0.746 (0.664 to 0.821) |
| agreement + self-check | 0.747 (0.647 to 0.837) | 0.751 (0.670 to 0.834) |

## example

**1. Read the three attempts.** Their steps and their answers. Each one gave a different top 5 (bold: where they differ).

| | Attempt A | Attempt B | Attempt C |
|--:|---|---|---|
| 1 | material-ui | material-ui | material-ui |
| 2 | **moment** | **semantic-ui** | **moment** |
| 3 | react-native-elements | react-native-elements | **semantic-ui** |
| 4 | svelte | svelte | react-native-elements |
| 5 | **tailwindcss** | **tailwindcss** | svelte |

**2. Find where they split.** In the steps, not in the wording of the answers. **A** links projects to packages through one link type only. **semantic-ui** is linked in another way, so A never sees it. **B** left out every project where it found no fork count in the text. **moment** is not in its list.

**3. Check that point on the data.** With its own queries. This is the output it got:

```
moment/moment  MIT  "...a forks count of 7201"

# MIT, release NPM package: 487 projects
30522  mui-org/material-ui
 7201  moment/moment
 4955  semantic-org/semantic-ui
 4623  react-native-elements/react-native-elements
 4091  sveltejs/svelte
 3848  tailwindcss/tailwindcss
```

moment has a fork count in the raw text. B missed it. With every link type, semantic-ui is third. The question does not name a link type, so it stays. tailwindcss is sixth.

**4. Give one answer.** Its own answer. It may differ from all three: **material-ui, moment, semantic-ui, react-native-elements, svelte**. Graded correct. A vote had nothing to count here: three attempts, three answers.

## waffle

| Group | Questions |
|---|--:|
| The attempts agree, the answer is kept (not touched) | 61 |
| Adjudicated | 40 |
| of these: better | 15 |
| of these: same | 21 |
| of these: worse | 4 |

## gains

Gain over one attempt in points of pass@1, with the 95% interval.

| Policy | Cost | Gain | 95% interval |
|---|--:|--:|--:|
| Vote over 3 attempts | 3.0 attempts | +0.5 | -1.8 to 2.8 |
| Vote over 5 attempts | 5.0 attempts | +0.9 | -1.4 to 3.3 |
| Answer again with more thinking (no adjudication) | 4.0 attempts | +2.0 | -0.8 to 5.4 |
| Adjudicate | 3.4 attempts | +3.0 | -1.0 to 7.3 |
| **Adjudicate, more thinking** | 3.4 attempts | **+5.0** | 1.0 to 8.9 |
| Stop early, then adjudicate | 2.7 attempts | +3.6 | 0.0 to 7.6 |

## datasets

“Split” is the number of questions where the three attempts disagree.

| Dataset | Questions | Split | One attempt | Pipeline | Change |
|---|--:|--:|--:|--:|--:|
| agnews | 4 | 3 | 41.7% | 75.0% | +33.3 |
| bookreview | 3 | 1 | 77.8% | 100.0% | +22.2 |
| DEPS | 2 | 2 | 33.3% | 50.0% | +16.7 |
| imdb | 10 | 3 | 86.7% | 100.0% | +13.3 |
| cve | 10 | 6 | 30.0% | 40.0% | +10.0 |
| krama | 10 | 3 | 90.0% | 96.7% | +6.7 |
| civic | 10 | 5 | 36.7% | 43.3% | +6.7 |
| crmarenapro | 13 | 4 | 76.9% | 76.9% | 0 |
| GITHUB_REPOS | 4 | 2 | 75.0% | 75.0% | 0 |
| PANCANCER | 3 | 0 | 66.7% | 66.7% | 0 |
| music_brainz | 3 | 1 | 66.7% | 66.7% | 0 |
| usaspending | 10 | 4 | 33.3% | 33.3% | 0 |
| stockindex | 3 | 1 | 100.0% | 100.0% | 0 |
| yelp | 7 | 3 | 100.0% | 100.0% | 0 |
| googlelocal | 4 | 1 | 75.0% | 66.7% | -8.3 |
| stockmarket | 5 | 1 | 93.3% | 80.0% | -13.3 |

## splits

| Group | Size | One attempt | Vote | Adjudicator | Some attempt is right |
|---|--:|--:|--:|--:|--:|
| DAB: attempts agree | 61 questions | 78.7% (answer kept) | | | 82.0% |
| DAB: two against one | 29 questions | 62.1% | 63.8% | **70.1%** | 82.8% |
| DAB: three different answers | 11 questions | 9.1% | 9.1% | **33.3%** | 18.2% |
| KramaBench: attempts agree | 78 tasks | 76.5% (answer kept) | | | 76.9% |
| KramaBench: two against one | 22 tasks | 47.0% | **61.4%** | 56.1% | 77.3% |
| KramaBench: three different | 4 tasks | 58.3% | not shown | not shown | 75.0% |

## ablation

Accuracy on the 40 DAB questions where the three attempts disagree.

| Last step | Accuracy |
|---|--:|
| One attempt | 47.5% |
| Answer again with more thinking | 52.5% |
| Adjudicate + probe warnings | 53.3% |
| Adjudicate | 55.0% |
| **Adjudicate, more thinking** | **60.0%** |
| Limit of choosing among the three attempts | 65.0% |

## cost

ok: 2.7 3.4

| Policy | Cost in Haiku attempts | Pass@1 on DAB |
|---|--:|--:|
| Haiku, one attempt | 1 | 66.3% |
| Vote over 3 | 3 | 66.8% |
| Stop early, then adjudicate | 2.7 | 70.0% |
| **Adjudicate** | 3.4 | **71.3%** |
| Sonnet, one attempt | 17 | 73.0% |

## replication

| Policy on the new attempts | One attempt | With the policy | Gain | 95% interval |
|---|--:|--:|--:|--:|
| Third attempt, no adjudication | \repBase% | \repRetry% | \repRetryGain | \repRetryLo to \repRetryHi |
| **Stop early, then adjudicate** | \repBase% | **\repPipe%** | **\repGain** | \repLo to \repHi |

## krama

Gain over one attempt in points of pass@1, with the 95% interval.

| Benchmark | One attempt | Vote over 3 | Adjudicate |
|---|--:|--:|--:|
| DAB, 101 questions | 66.3% | +0.5 (-1.8 to 2.8) | **+5.0** (1.0 to 8.9) |
| KramaBench, 104 tasks | 69.6% | +3.7 (1.1 to 6.4) | +1.9 (-0.6 to 4.5) |
| Both, 205 questions | 68.0% | +2.1 (0.4 to 3.8) | **+3.4** (1.1 to 5.7) |

## diffpipe

Attempts A, B, C (steps and answers) → **evidence session** (Haiku, one for each attempt: run the last computation again, change nothing, save the rows behind the answer) → three tables → **program, no model** → report (plain text) → adjudicator (starts from these rows).

The program does five things: (1) match columns by shared values, (2) choose the row key, (3) who holds which rows, (4) compare the values, (5) look up the raw records.

## report

```
Rows are matched on A.ProjectName = B.ProjectName = C.ProjectName
  (unique in 100% of rows, 98% of values shared).
499 distinct keys over all attempts. Who has which rows:
  all of A, B, C:  307 rows
  A and C, not B:  161 rows
  B and C, not A:   13 rows
  only A:           17 rows
  only C:            1 rows

SEPARATING ROWS (192 in total; the first 6 of each group)
  held by A, C; missing from B:
    moment/moment  [fork_count=7201; in_answer=1]
    sortablejs/vue.draggable  [fork_count=2890; in_answer=0]
  held by B, C; missing from A:
    semantic-org/semantic-ui  [fork_count=4955; in_answer=1]
    mobxjs/mobx  [fork_count=1783; in_answer=0]

RAW RECORDS of the rows above, from project_packageversion
  moment/moment: ...; RelationType=SOURCE_REPO_TYPE
  semantic-org/semantic-ui: ...; RelationType=ISSUE_TRACKER_TYPE
```

My notes on it:

- **The key.** The three tables name the project in the same way, so the rows can be lined up.
- **Who holds what.** B lost 161 rows that A and C keep. A lost 13 that B and C keep.
- **Rows of the answer.** *moment* is in the top 5 of A and C. *semantic-ui* is in the top 5 of B and C.
- **The cause.** The raw records give the link type. A used one link type only.

## funnel

| Step | DAB | KramaBench |
|---|--:|--:|
| Attempts disagree | 40 | 26 |
| Rows lined up | 38 | 24 |
| A difference found | 32 | 18 |
| Raw records found | 31 | 18 |
| All three line up (row vote possible) | 29 | 16 |

## causes

| Where the split starts | DAB (40 split questions) | KramaBench (26 split tasks) |
|---|--:|--:|
| Different rows | 28 (70%) | 16 (61.5%) |
| Same rows, different values | 4 (10%) | 2 (7.7%) |
| Same rows and values (the split is in the last step) | 6 (15%) | 6 (23.1%) |
| Could not line up | 2 (5%) | 2 (7.7%) |

## effect

Accuracy of the adjudicator, mean over three runs.

| Benchmark | Group of split questions | Questions | Adjudicator | With the report | Change |
|---|---|--:|--:|--:|--:|
| DAB | two against one | 29 | 70.1% | 72.4% | +2.3 |
| DAB | three different answers | 11 | 33.3% | 18.2% | -15.2 |
| DAB | the report shows a difference | 32 | 60.4% | 61.5% | +1.0 |
| DAB | the report shows nothing | 8 | 58.3% | 41.7% | -16.7 |
| KramaBench | two against one | 22 | 56.1% | 59.1% | +3.0 |
| KramaBench | three different answers | 4 | 58.3% | 58.3% | 0 |
| KramaBench | the report shows a difference | 18 | 66.7% | 68.5% | +1.9 |
| KramaBench | the report shows nothing | 8 | 33.3% | 37.5% | +4.2 |

## rowvote

A sketch with seven rows. “x” means that the attempt holds the row.

| | row 1 | row 2 | row 3 | row 4 | row 5 | row 6 | row 7 |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Attempt A | x | x | x | x | x | | |
| Attempt B | x | x | x | x | | x | |
| Attempt C | x | x | x | | x | | x |
| held by | 3 | 3 | 3 | 2 | 2 | 1 | 1 |
| **Kept** | yes | yes | yes | yes | yes | dropped | dropped |

A row is kept when at least two attempts hold it. Then a short session gets the kept rows and does only the last step of the question.

## verify

Questions where the three attempts agree. Accuracy of the answer.

| Group | DAB | KramaBench |
|---|--:|--:|
| Not doubted | 83.7% (41 questions) | 88.5% (52 tasks) |
| Doubted, answer kept | 68.3% (20) | 52.6% (26) |
| Doubted, after verify | 61.7% (20) | 52.6% (26) |

## metamorph

- Data as it is → commands of the attempt → answer values.
- Data, rewritten (same meaning, other writing) → the same commands → answer values.
- Compare the two sets of answer values. Same: pass. Changed: flag.

## mmresult

| Outcome | Attempts |
|---|--:|
| The answer does not change | 209 |
| Flagged (word matches, not real changes) | 3 |
| Without an answer step to compare | 7 |
| All | 219 |

## extensions

Gain over one attempt in points of pass@1, with the 95% interval.

| Last step | DAB (101 questions) | KramaBench (104 tasks) | Both (205 questions) |
|---|--:|--:|--:|
| adjudicate | **+5.0** (1.0 to 8.9) | +1.9 (-0.6 to 4.5) | **+3.4** (1.1 to 5.7) |
| + differential report | +4.0 (0.0 to 7.9) | +2.6 (-0.3 to 5.4) | +3.3 (0.8 to 5.7) |
| row-level vote | +1.3 (-2.6 to 5.3) | **+3.5** (1.0 to 6.4) | +2.4 (0.0 to 4.7) |
| + second alarm | +3.6 (-1.3 to 8.6) | +1.9 (-0.6 to 4.8) | +2.8 (0.0 to 5.5) |

## failed

Change against one normal attempt, in points of pass@1.

| What I changed | Change |
|---|--:|
| Checklist of rules for messy data (in the prompt) | -2.5 |
| “Do it in SQL first” (in the prompt) | -2.0 |
| More thinking (one attempt, high effort) | -0.5 |
| “Do it in pandas first” (in the prompt) | +1.0 |
| Notes from sessions on other questions (one run only) | +2.0 |
| **Adjudicate, more thinking** (for comparison) | **+5.0** |

## tables

| Policy on the 39 questions | Accuracy |
|---|--:|
| One attempt | 59.8% |
| Adjudicate only | 63.2% |
| Tables only | 68.4% |
| **Adjudicate with tables** | **73.5%** |

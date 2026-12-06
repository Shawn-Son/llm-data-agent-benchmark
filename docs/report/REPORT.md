# When three attempts disagree, go back to the data

**Full notes for the team** · Fu-Shiang Yang · for Minhyeok and Kevin · 5 December 2026

> This is the text version of [report.pdf](report.pdf). The content is the same. It is written by `make_md.py` from `report.tex`, so please change the `.tex` file and run the script again. The figures are in [figures/](figures/) as PNG and as PDF. Under each figure, “Figure N as text” opens the numbers behind it.

## The short version

Our checkers (card, probes, tables, profile) did not move the total score. So I tried a different idea. It is simple, and it works. The agent is Claude Haiku 5.5 everywhere, and all numbers are pass@1.

- Let the agent answer each question **three times**.
- If the three answers are the same, keep the answer.
- If they are different, start **one more session**. It reads the three attempts, finds where they split, checks that point on the data, and answers. I call this session the *adjudicator*.

<a id="fig-pipeline"></a>

![Figure 1](figures/fig01-pipeline.png)

**Figure 1.** The pipeline. The fourth session runs only when the attempts disagree. It is told not to vote, and it gets more thinking budget (`--effort high`).

<details>
<summary>Figure 1 as text</summary>

Question → three attempts A, B and C (three separate sessions, same prompt) → “Same final answer?” (judged from the answers alone)

- **Yes: keep the answer.** 61 of 101 questions.
- **No: the adjudicator.** 40 of 101 questions. It does four things: (1) read the three attempts, (2) find where they split, (3) check that point on the data, (4) give one answer.

</details>

[Figure 2](#fig-hero) shows what this gives.

<a id="fig-hero"></a>

![Figure 2](figures/fig02-hero.png)

**Figure 2.** Pass@1 of Haiku with one attempt and with the pipeline. The pipeline costs about 3.4 attempts per question (2.7 in the cheaper form). The *p* values are sign tests over the questions that moved.

<details>
<summary>Figure 2 as text</summary>

| Setting | One attempt | With the pipeline | Gain | *p* |
|---|--:|--:|--:|--:|
| DataAgentBench (DAB), 101 questions | 66.3% | **71.3%** | **+5.0** points | 0.019 |
| DAB, new attempts, 101 questions, cheaper form | 61.4% | **67.0%** | **+5.6** points | 0.021 |
| KramaBench, 104 tasks | 69.6% | **71.5%** | **+1.9** points | 0.27 |
| Both benchmarks, 205 questions | 68.0% | **71.4%** | **+3.4** points | 0.007 |

Sonnet, one attempt, on DAB: 73.0% (17× the cost).

</details>

### Five things to remember

1. **Disagreement is a good alarm.** When three attempts give the same answer, the agent is right about 8 times out of 10. When they differ, about half the time. This holds for Haiku and Sonnet, and on two benchmarks.
2. **One more session on the alarmed questions gives +5.0 points on DAB** (66.3% to 71.3%, *p* = 0.019). The same gain comes back on attempts that were not used to build the method (+5.6 points, *p* = 0.021).
3. **A vote is not enough.** On DAB a majority vote over the same three attempts gives +0.5 points. The gain comes from going back to the data, not from more attempts.
4. **On a second benchmark the pipeline is positive but small** (+1.9 points on KramaBench). On the two benchmarks together it gives +3.4 points (*p* = 0.007).
5. **I added five more technical parts to the last step. None of them beats the simple version on both benchmarks.** They tell us *why*: the errors are about meaning (which rows, which join), not about format.

### What is in this document

|   |   |
|---|---|
| [Section 1](#1-setup-what-we-measure-and-how) | The two benchmarks, the agent, and how every number is computed |
| [Section 2](#2-what-we-tried-before-and-why-it-did-not-work) | What we tried before (the intent card and the data checks) and why it did not work |
| [Section 3](#3-the-idea) | The idea: disagreement as an alarm, and what the adjudicator does |
| [Sections 4](#4-result-on-dataagentbench) to [6](#6-what-it-costs) | The result on DAB, which part does the work, and the cost |
| [Sections 7](#7-does-it-hold-on-attempts-it-has-never-seen), [8](#8-does-it-hold-on-another-benchmark) | Two checks: attempts never seen before, and a second benchmark |
| [Section 9](#9-can-more-technique-at-the-last-step-do-better) | Five technical additions to the last step, each with its reason and its result |
| [Sections 10](#10-what-did-not-help) to [12](#12-what-i-think-we-can-claim) | What did not help, the limits, what we can claim, and related work |
| [Section 13](#13-a-possible-outline-for-our-final-report) | A possible outline for our final report, with the figures to use |
| Appendix | Every experiment in one table, and a list of the words I use |

## 1. Setup: what we measure and how

### Two benchmarks

|  | DataAgentBench (DAB) | KramaBench |
|---|---|---|
| Size | 101 questions in 16 datasets | 104 tasks in 6 domains |
| Data | Databases (SQLite, DuckDB, PostgreSQL, MongoDB). The data is messy on purpose: keys written in two ways, dates in several formats, numbers inside text. | Raw files from real sources (CSV, Excel, text). The agent has to find the right files first. |
| The agent gets | The question, a description of the databases, and hints | The task and the files of its domain |
| Grading | The benchmark's own `validate.py` for each question, not changed | A small model pulls the final value out of the free-text answer (it does not see the truth). Then the official rule compares it. |
| One attempt | 66.3% | 69.6% |
| Role here | The method was developed here | A test with code that was not changed |

DAB has 104 questions in 17 datasets. We score 101 of them. The three PATENTS questions are left out.

### The agent

- **Model.** Claude Haiku 5.5 for every attempt and for every extra session. Sonnet 5.5 appears only as a reference that we recorded earlier.
- **Harness.** One attempt is one Claude Code session (`claude -p`). The tools are Bash, Read, Edit, Write, Glob and Grep. There are no web tools.
- **Isolation.** Each session runs in a jail (bubblewrap). It sees the databases of its question and Python. The ground truth, the graders, the other sessions and their grades are hidden.
- **No memory.** A session starts fresh. Two attempts at the same question share nothing.
- **Data format.** PostgreSQL and MongoDB data are given to the agent as SQLite files, because the cluster has no database server.

### How a number is computed

- **Pass@1 of a question** is the share of its attempts that the grader accepts. With three attempts it is 0, 1/3, 2/3 or 1. The score of a benchmark is the mean over its questions.
- **For the pipeline:** a question where the attempts agree keeps the mean of its three attempts. A question where they disagree gets the mean of *three runs of the adjudicator*. So the last step is measured three times too, and one lucky run cannot make the result.
- **95% interval:** a bootstrap over questions.
- **Up / down:** the number of questions whose score went up or down. ***p*** is a two-sided sign test on these questions.
- **Cost** is counted in attempts. One Haiku attempt costs \$0.016 on DAB and \$0.007 on KramaBench.

### How stable is the baseline?

Not very stable. [Figure 3](#fig-noise) shows five runs of the same baseline on DAB. They go from 58.4% to 68.3%. So a method that gives two points more in one run has shown nothing. I use two rules in this document: (1) a method is compared with the attempts it was built from, question by question, and (2) the main result is tested again on attempts that were never used before ([Section 7](#7-does-it-hold-on-attempts-it-has-never-seen)).

<a id="fig-noise"></a>

![Figure 3](figures/fig03-noise.png)

**Figure 3.** Five runs of the same Haiku baseline on DAB (101 questions each). Nothing differs between the runs. The spread is 10 points, and the mean of all five is 64.4%.

<details>
<summary>Figure 3 as text</summary>

| Run of the baseline | Pass@1 on DAB |
|---|--:|
| run 1 | 65.3% |
| run 2 | 65.3% |
| run 3 | 68.3% |
| run 4 | 58.4% |
| run 5 | 64.4% |
| mean of runs 1 to 3 (the baseline in this document) | 66.3% |
| mean of all five | 64.4% |

</details>

## 2. What we tried before, and why it did not work

This section is a summary. The details are in `docs/PROGRESS_NOTES.md`.

### The intent card (our midpoint method)

1. **Card.** Before the agent starts, a model writes a card from the question: the population, the date field, the window, the aggregate, the rank. Where the question allows two readings, the card records a “fork”.
2. **Check.** After each SQL or Python step, a rule compares the step with the card.
3. **Warn.** On a conflict, the agent gets a warning during the run.

It did not work. [Figure 4](#fig-warn) shows the reason. A good alarm must come much more often on wrong runs than on right runs. The card warnings came on 24% of the wrong runs and on 19% of the right runs. With an LLM judge on top: 38% and 31%. This is almost no signal. The last pair of bars is the alarm of this document, for comparison.

<a id="fig-warn"></a>

![Figure 4](figures/fig04-warn.png)

**Figure 4.** How often an alarm comes on wrong runs (red) and on right runs (grey). For the card the two bars are almost equal. For disagreement the gap is 34 points.

<details>
<summary>Figure 4 as text</summary>

| Alarm | On wrong runs | On right runs |
|---|--:|--:|
| Card rules (162 recorded runs) | 24% (13 of 55) | 19% (20 of 107) |
| Card rules + LLM judge (the same runs) | 38% (21 of 55) | 31% (33 of 107) |
| **The three answers differ** (303 attempts on DAB) | **62%** (63 of 102) | 28% (57 of 201) |

</details>

Why the card fails:

- **The card adds no information.** It is another model's reading of the same question. Where the card and the agent differ, the question is usually unclear, and the ground truth can be on either side.
- **It checks the plan, not the data.** Most failures come from what the data look like, and the question does not show this. The rules saw 0 of 9 text-extraction errors and 0 of 4 wrong joins.
- **A warning without evidence is easy to dismiss.** The agents wrote their reading again and kept it. On our own midpoint example (crmarenapro question 12) the warning was sent in every session and the score stayed at 0 of 3.

### Checks that go to the data

After the card, I moved the checks from the question to the data.

| Check | What it does | What happened |
|---|---|---|
| Probes | Runs the agent's own statement again with one change (keys made canonical, near spellings of a filter value, dates parsed, the LIMIT removed). It reports only if the result changes. | It fixes the question it targets: music_brainz question 1 went from 0/10 to 10/10. Over all questions: 18/24 against 16/24, then 14/16 against 11/16. |
| Derived tables | One more database with values that a program read out of the data and checked (fork counts from text, decoded keys). | DEPS question 2 went from 1/5 to 10/10. Tables written for one dataset: +2.7 questions of 10. Generic tables: +1.6 questions of 69. |
| Data profile | Before the question, the agent sees what each column looks like (placeholders, mixed spellings). | The agents did not act on it: 0/21 against 2/21 on the questions it was made for. |
| Fork notice at the answer | The notice is held back. It is sent only if the final answer depends on the reading. | 11/30 against 11/30 with ten trials. No effect. |

Each check fixes the questions it was built for, and the total does not move. The large effects come from code written for one dataset, and we cannot write such code for a new dataset.

### Where the failures are

To see the ceiling, I ran Sonnet on all questions and sorted the 101 questions ([Figure 5](#fig-taxonomy)). Haiku fails 34 questions (it is right at most once in three attempts). Only about 15 of them can be fixed at all. The others are problems of the benchmark, or questions that Sonnet also cannot do.

<a id="fig-taxonomy"></a>

![Figure 5](figures/fig05-taxonomy.png)

**Figure 5.** The 101 DAB questions by what happens to them (Haiku baseline, with Sonnet as a reference). Orange: the 34 questions that Haiku fails.

<details>
<summary>Figure 5 as text</summary>

| What happens to the question | Questions | Note |
|---|--:|---|
| Haiku passes | 67 | |
| Benchmark or grader problem | 10 | amounts hidden in text, a grader that reads too little, no labels in the data |
| Sonnet fails in the same way | 9 | often the ground truth takes one of two fair readings |
| Sonnet passes | 8 | a stronger model fixes these |
| Neither model can do it | 7 | six are cve: keys in about 25 encodings |

The last four rows are the 34 questions that Haiku fails.

</details>

Two more facts from this analysis:

- **Most failures are silent.** Of the failed Haiku sessions, 83 gave an answer and 19 said that they could not answer.
- **A checker inside one run has a hard job.** The error is a choice that looks reasonable (this join, this reading of the question). The checker has the same information as the agent, so it has no reason to choose better.

This is why I looked for a signal that comes from *outside* one run.

## 3. The idea

A silent failure is a wrong answer that looks fine. The agent does not know it is wrong. But the agent is not stable: ask the same question again and it often takes another path. When the paths end at different answers, at least one of them is wrong. That is a free alarm. It needs no ground truth and no rules about the data. The pipeline in [Figure 1](#fig-pipeline) is built on it.

### Is disagreement a good alarm?

Yes. [Figure 6](#fig-alarm) shows it. When the three answers are the same, the agent is right about 8 times out of 10. When they differ, it is right about half the time. The gap is about 30 points in every setting I tried, also with Sonnet and also on a second benchmark.

<a id="fig-alarm"></a>

![Figure 6](figures/fig06-alarm.png)

**Figure 6.** Accuracy of one attempt, split by whether the three attempts agree. Agreement is judged by a small model that sees only the answers, never the grades.

<details>
<summary>Figure 6 as text</summary>

| Setting | The three answers differ | The three answers are the same |
|---|--:|--:|
| Haiku on DAB (101 questions) | 47.5% right (40 questions) | 78.7% right (61 questions) |
| Sonnet on DAB (100 questions) | 55.6% right (42 questions) | 86.8% right (58 questions) |
| Haiku on KramaBench (104 tasks) | 48.7% right (26 tasks) | 76.5% right (78 tasks) |

</details>

### How good is the alarm, as one number?

I also measured each signal as a ranking of attempts. The number is the AUROC: 0.5 is a coin and 1.0 is perfect. It answers this: take one right attempt and one wrong attempt, how often does the signal put the right one first? [Figure 7](#fig-auroc) compares four signals. None of them uses the ground truth.

- **Rule warnings** (our old checkers): 0.56 and 0.54. Close to a coin.
- **Agreement among three attempts** (the alarm we use): 0.70 on DAB and 0.63 on KramaBench. Two attempts are already useful (0.64). Five attempts add little (0.71).
- **Self-check:** the same model reads the question and one answer, and says how sure it is that the answer is right. 0.67 on DAB and 0.75 on KramaBench.
- **Agreement, with ties broken by the self-check:** 0.75 on both. The two signals see different things.

<a id="fig-auroc"></a>

![Figure 7](figures/fig07-auroc.png)

**Figure 7.** How well each signal tells right attempts from wrong ones. Orange: the old rule warnings. Blue: the alarm of the pipeline. Dark blue: the alarm together with the self-check.

<details>
<summary>Figure 7 as text</summary>

AUROC with its 95% interval. DAB: 303 attempts. KramaBench: 312 attempts. 0.5 is a coin.

| Signal | DAB | KramaBench |
|---|--:|--:|
| rule warnings | 0.564 (0.487 to 0.642) | 0.542 (0.454 to 0.623) |
| agreement, 2 attempts | 0.636 (0.550 to 0.722) | 0.638 (0.563 to 0.722) |
| **agreement, 3 attempts** (the alarm of the pipeline) | **0.695** (0.602 to 0.783) | **0.633** (0.558 to 0.722) |
| agreement, 5 attempts | 0.708 (0.614 to 0.795) | not run |
| self-check | 0.674 (0.575 to 0.763) | 0.746 (0.664 to 0.821) |
| agreement + self-check | 0.747 (0.647 to 0.837) | 0.751 (0.670 to 0.834) |

</details>

The self-check looks strong, so I tried to use it as a second alarm. That did not help ([Section 9](#9-can-more-technique-at-the-last-step-do-better)).

### How agreement is judged

One Haiku call for each question decides if the three attempts agree. This **agreement judge** sees the question and the three final answers. It does not see the steps or any grade. It groups the attempts that give the same final answer, for example [A, B] [C]. One group means “agree”. Its rules:

> - Compare only what answers the question: the values, names or list it asks for. Ignore wording, explanations and extra detail.
> - Numbers are the same when they agree at the precision the question asks for, or to three significant figures when it names none.
> - An attempt that gives no final answer is a group of its own.

### What the adjudicator does, on one real question

The adjudicator is one more Haiku session. It gets the question, the data, and the steps and answers of the three attempts. It does not get grades, and it is told not to vote. [Figure 8](#fig-example) follows it on a real case, question 2 of the DEPS dataset: *“Among all NPM packages with project license MIT and marked as release, which 5 projects have the highest GitHub fork count?”*

<a id="fig-example"></a>

![Figure 8](figures/fig08-example.png)

**Figure 8.** The four steps of the adjudicator on DEPS question 2. All names and numbers are from the real sessions. Two of the three attempts were wrong. The adjudicator ran three times on this question and was right each time.

<details>
<summary>Figure 8 as text</summary>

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

</details>

This is a case where it works. It does not always work: on the 40 questions where the attempts disagree, the adjudicator is right on 60%, against 47.5% for one attempt.

### What the adjudicator is told

**The adjudicator** gets the normal prompt of the question. After it come the steps and answers of the three attempts (every command and the start of its output, up to 9,000 characters for one attempt), and this instruction (a little shortened):

> Nobody has checked the attempts: any of them may be wrong, and so may all three. **Do not vote** and do not trust an attempt because it is longer or more confident.
>
> 1. Compare the attempts and find where they diverge: a different filter value, join, parse of a text field, column, period, or reading of the question.
> 2. Check each point of divergence against the data yourself with your own queries. Also check any step all three share that looks unsafe.
> 3. Decide from what the data show. If the attempts differ only in how they read the question and the data cannot settle it, take the reading the wording of the question supports best.
> 4. Give your own final answer to the question.

Two settings matter. The adjudicator gets more thinking budget (`--effort high`), and it is the only session that does ([Section 5](#5-which-part-does-the-work)). And it never sees a grade or the ground truth.

## 4. Result on DataAgentBench

[Figure 9](#fig-waffle) shows what happens to the 101 questions. On 61 of them the attempts agree and nothing changes. On the other 40 the adjudicator answers. Of these, 15 get better and 4 get worse.

<a id="fig-waffle"></a>

![Figure 9](figures/fig09-waffle.png)

**Figure 9.** One square is one question. “Better” and “worse” compare the adjudicator's pass rate (three runs) with the pass rate of a single attempt on that question.

<details>
<summary>Figure 9 as text</summary>

| Group | Questions |
|---|--:|
| The attempts agree, the answer is kept (not touched) | 61 |
| Adjudicated | 40 |
| of these: better | 15 |
| of these: same | 21 |
| of these: worse | 4 |

</details>

Is this only because we spend more attempts? No. [Figure 10](#fig-gains) compares the pipeline with the simple ways to spend the same money. A majority vote over three attempts gives almost nothing. A vote over five gives almost nothing. The adjudicator gives +5.0 points, and its interval stays above zero.

<a id="fig-gains"></a>

![Figure 10](figures/fig10-gains.png)

**Figure 10.** DAB, 101 questions, three runs of each adjudication. The colours mean the same in every figure: orange is one attempt, blue is adjudication, green is a vote, yellow is answering again without adjudication. “Stop early” makes two attempts first and makes the third only when the two disagree.

<details>
<summary>Figure 10 as text</summary>

Gain over one attempt in points of pass@1, with the 95% interval.

| Policy | Cost | Gain | 95% interval |
|---|--:|--:|--:|
| Vote over 3 attempts | 3.0 attempts | +0.5 | −1.8 to 2.8 |
| Vote over 5 attempts | 5.0 attempts | +0.9 | −1.4 to 3.3 |
| Answer again with more thinking (no adjudication) | 4.0 attempts | +2.0 | −0.8 to 5.4 |
| Adjudicate | 3.4 attempts | +3.0 | −1.0 to 7.3 |
| **Adjudicate, more thinking** | 3.4 attempts | **+5.0** | 1.0 to 8.9 |
| Stop early, then adjudicate | 2.7 attempts | +3.6 | 0.0 to 7.6 |

</details>

### Where the gain comes from: datasets

[Figure 11](#fig-datasets) shows the 16 datasets. Seven go up, seven stay, two go down. The gain is not from one dataset. The two that go down are small (4 and 5 questions), and in each of them one question was adjudicated.

<a id="fig-datasets"></a>

![Figure 11](figures/fig11-datasets.png)

**Figure 11.** Pass@1 by DAB dataset: one attempt and the pipeline. “Split” is the number of questions where the three attempts disagree, so only these can change.

<details>
<summary>Figure 11 as text</summary>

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
| googlelocal | 4 | 1 | 75.0% | 66.7% | −8.3 |
| stockmarket | 5 | 1 | 93.3% | 80.0% | −13.3 |

</details>

### Where the gain comes from: kinds of split

A split can be “two against one” or “three different answers”. [Figure 12](#fig-splits) shows both, next to the questions where the attempts agree.

- **Two against one** (29 DAB questions). A vote keeps the two. This is right on 63.8%, about the same as one attempt (62.1%). So the majority is often wrong on DAB. The adjudicator reaches 70.1%.
- **Three different answers** (11 DAB questions). These are the hard ones: one attempt is right on 9.1%. A vote has nothing to count. The adjudicator reaches 33.3%. This is more than “some attempt is right” (18.2%), because it can write an answer that no attempt gave.
- **On KramaBench the picture is different.** With two against one, the vote (61.4%) is better than the adjudicator (56.1%). There a wrong attempt is usually a slip of one session, and the other two are right.

<a id="fig-splits"></a>

![Figure 12](figures/fig12-splits.png)

**Figure 12.** Accuracy by kind of split. The right column is the share of questions where at least one of the three attempts is right: the limit of every method that only chooses among them. With three different answers on KramaBench (4 tasks) the vote and the adjudicator are not shown: the group is too small to read.

<details>
<summary>Figure 12 as text</summary>

| Group | Size | One attempt | Vote | Adjudicator | Some attempt is right |
|---|--:|--:|--:|--:|--:|
| DAB: attempts agree | 61 questions | 78.7% (answer kept) | | | 82.0% |
| DAB: two against one | 29 questions | 62.1% | 63.8% | **70.1%** | 82.8% |
| DAB: three different answers | 11 questions | 9.1% | 9.1% | **33.3%** | 18.2% |
| KramaBench: attempts agree | 78 tasks | 76.5% (answer kept) | | | 76.9% |
| KramaBench: two against one | 22 tasks | 47.0% | **61.4%** | 56.1% | 77.3% |
| KramaBench: three different | 4 tasks | 58.3% | not shown | not shown | 75.0% |

</details>

## 5. Which part does the work?

I looked only at the 40 questions where the attempts disagree ([Figure 13](#fig-ablation)).

<a id="fig-ablation"></a>

![Figure 13](figures/fig13-ablation.png)

**Figure 13.** Accuracy on the 40 DAB questions where the three attempts disagree. No method that only chooses among the three attempts can pass the dashed line. The adjudicator can, because it writes its own answer.

<details>
<summary>Figure 13 as text</summary>

Accuracy on the 40 DAB questions where the three attempts disagree.

| Last step | Accuracy |
|---|--:|
| One attempt | 47.5% |
| Answer again with more thinking | 52.5% |
| Adjudicate + probe warnings | 53.3% |
| Adjudicate | 55.0% |
| **Adjudicate, more thinking** | **60.0%** |
| Limit of choosing among the three attempts | 65.0% |

</details>

- More thinking alone helps a little: 47.5% to 52.5%. This is a fourth attempt that does not see the others.
- Reading the three attempts and checking the data helps more: 55.0%.
- Both together give the best result: 60.0%.
- Our old probe warnings add nothing on top. The adjudicator already goes back to the data.

One more thing. More thinking for a normal single attempt does *not* help (65.8% against 66.3%). Thinking harder only pays off at the step where the agent has something concrete to compare.

## 6. What it costs

The pipeline costs about 3.4 attempts per question. Three for the attempts, and the adjudicator runs on 40% of the questions. If we stop early (two attempts, a third only when they disagree), the cost falls to 2.7 attempts and the score is 70.0%.

[Figure 14](#fig-cost) puts this next to Sonnet. One Sonnet attempt scores 73.0% and costs about 17 Haiku attempts. Our pipeline gets most of the way there for one fifth of that price. On the 40 questions where the Haiku attempts disagree, the Haiku adjudicator is right on 60.0% and a fresh Sonnet attempt on 60.8%. On the whole benchmark the difference between the pipeline and Sonnet is 1.7 points, and its 95% interval (−7.3 to +3.6) includes zero.

<a id="fig-cost"></a>

![Figure 14](figures/fig14-cost.png)

**Figure 14.** Score against cost on DAB. Costs come from the token counts of the sessions (one Haiku attempt: \$0.016, one Sonnet attempt: \$0.26).

<details>
<summary>Figure 14 as text</summary>

| Policy | Cost in Haiku attempts | Pass@1 on DAB |
|---|--:|--:|
| Haiku, one attempt | 1 | 66.3% |
| Vote over 3 | 3 | 66.8% |
| Stop early, then adjudicate | 2.7 | 70.0% |
| **Adjudicate** | 3.4 | **71.3%** |
| Sonnet, one attempt | 17 | 73.0% |

</details>

The same in a table, with the cost in dollars. The last but one row is a mixed policy that I computed from the recorded Sonnet runs: three Haiku attempts, and one Sonnet attempt when they disagree.

| Policy on DAB | Pass@1 | Cost in Haiku attempts | Cost of one question |
|---|--:|--:|--:|
| One Haiku attempt | 66.3% | 1.00 | \$0.016 |
| Vote over three attempts | 66.8% | 3.00 | \$0.047 |
| Stop early, then adjudicate (two attempts, a third only on a split) | 70.0% | 2.71 | \$0.042 |
| **The pipeline** (three attempts, adjudicate on a split) | **71.3%** | 3.43 | \$0.054 |
| The pipeline with the differential report ([Section 9](#9-can-more-technique-at-the-last-step-do-better)) | 70.3% | 3.85 | \$0.060 |
| Three Haiku attempts, then Sonnet on a split | 71.6% | 9.58 | \$0.150 |
| One Sonnet attempt | 73.0% | 16.6 | \$0.260 |

Sending the split questions to Sonnet costs almost three times more than the Haiku adjudicator and gives the same score (71.6% against 71.3%). So on the hard questions, a small model that sees three attempts does as well as a large model that starts from nothing.

## 7. Does it hold on attempts it has never seen?

This matters. I wrote the adjudicator's prompt while looking at trials 1 to 3. So the 71.3% could be too good. I ran the baseline again (trials 4 and 5), and ran the pipeline on these new attempts without changing anything. I used the cheaper “stop early” form: a third attempt and the adjudicator only where trials 4 and 5 disagree (39 of 101 questions).

<a id="fig-replication"></a>

![Figure 15](figures/fig15-replication.png)

**Figure 15.** The same pipeline on new attempts (DAB trials 4–6, 101 questions, three adjudication runs). It costs 2.83 attempts per question.

<details>
<summary>Figure 15 as text</summary>

| Policy on the new attempts | One attempt | With the policy | Gain | 95% interval |
|---|--:|--:|--:|--:|
| Third attempt, no adjudication | 61.4% | 63.4% | +2.0 | −3.0 to 6.9 |
| **Stop early, then adjudicate** | 61.4% | **67.0%** | **+5.6** | 1.8 to 9.7 |

</details>

The gain holds: +5.6 points on the new attempts (13 questions better, 3 worse, sign test *p* = 0.021). On the old attempts this form gave +3.6. The new attempts are a weaker draw of the baseline (61.4% for one attempt), and the pipeline still lifts them to 67.0%.

On the 39 questions where the two attempts disagree, one attempt is right 35.9% of the time. A third attempt alone gives 41.0%. The adjudicator gives 50.4%. So it is the adjudication that helps, not the extra attempt.

There is a second check. I also built the three attempts in a different way: one normal, one told to work in SQL first, one told to work in pandas first. Two of these three are new sessions. The adjudicator gives the same gain again: 65.7% to 70.6% (+5.0 points, 17 better, 4 worse, *p* = 0.007).

## 8. Does it hold on another benchmark?

I ran the same code, with no changes, on KramaBench (104 tasks over raw files in six domains). The agent gets the files of the domain and has to find the right ones. [Figure 16](#fig-krama) shows the result.

<a id="fig-krama"></a>

![Figure 16](figures/fig16-krama.png)

**Figure 16.** Vote over three attempts against adjudication, on both benchmarks and on the two together.

<details>
<summary>Figure 16 as text</summary>

Gain over one attempt in points of pass@1, with the 95% interval.

| Benchmark | One attempt | Vote over 3 | Adjudicate |
|---|--:|--:|--:|
| DAB, 101 questions | 66.3% | +0.5 (−1.8 to 2.8) | **+5.0** (1.0 to 8.9) |
| KramaBench, 104 tasks | 69.6% | +3.7 (1.1 to 6.4) | +1.9 (−0.6 to 4.5) |
| Both, 205 questions | 68.0% | +2.1 (0.4 to 3.8) | **+3.4** (1.1 to 5.7) |

</details>

- **Using three attempts helps on both benchmarks.** Nothing got worse.
- **Which rule is best changes.** On DAB the vote is useless and the adjudicator wins. On KramaBench the vote is a bit better than the adjudicator (73.2% against 71.5%). The difference is about two tasks, so it may be noise.
- **Why?** On KramaBench only 26 tasks have disagreeing attempts, and a wrong attempt is often a one-off slip that the other two do not share. A vote removes it. On DAB two attempts often make the same mistake, so the vote keeps the mistake.
- **Together** (205 questions) the adjudicator gives +3.4 points (*p* = 0.007) and the vote +2.1 (*p* = 0.05).

We should not write “adjudication is always the best rule”. We can write that it is the safer one: it helps on both benchmarks, and the vote helps on only one.

| KramaBench domain | Tasks | Split | One attempt | Vote | Adjudicate |
|---|--:|--:|--:|--:|--:|
| archeology | 12 | 2 | 44.4% | 45.8% | **50.0%** |
| astronomy | 12 | 6 | 66.7% | **75.0%** | 69.4% |
| biomedical | 9 | 4 | 74.1% | **77.8%** | 70.4% |
| environment | 20 | 6 | 71.7% | **75.0%** | 73.3% |
| legal | 30 | 2 | **76.7%** | **76.7%** | 75.6% |
| wildfire | 21 | 6 | 71.4% | **79.4%** | 77.8% |
| All | 104 | 26 | 69.6% | **73.2%** | 71.5% |

The attempts disagree on 26 of 104 tasks (25%). On DAB it is 40 of 101 (40%). So there is less to repair on KramaBench, and this also makes the gain smaller.

## 9. Can more technique at the last step do better?

The pipeline is simple: three attempts, and one more session when they disagree. I added five technical parts to see if the last step can do more. This section gives, for each part, the reason, how it works, and the result. The short answer is in the table. The details follow.

| Part | Why I added it | Result |
|---|---|---|
| 1. Differential report | The adjudicator has to find the split by reading. A program can find it exactly. | No gain overall. A small gain when two attempts agree and one does not. |
| 2. Row-level vote | An answer vote throws away everything but the last line. | Best rule on KramaBench, weakest on DAB. |
| 3. Second alarm (verify) | Some answers agree and are wrong. The first alarm cannot see them. | Finds where they are. Cannot fix them. |
| 4. Metamorphic test | It needs no second attempt and no model. | The attempts pass it. The errors are not about format. |
| 5. Notes from the splits | What explains a split is a fact about the data. It should help other questions. | No gain. |

### Part 1. A program that finds the rows behind the split

**Why.** When three attempts give different answers, they used different rows, or different values for the same rows, or a different last step. The adjudicator has to find this by reading three transcripts. A program can find it exactly, and it cannot invent anything.

**How** ([Figure 17](#fig-diffpipe)).

1. **Evidence sessions.** For each attempt, a short Haiku session runs the last computation of the attempt again and changes nothing. It saves the rows that the answer is computed from, before the last step (for “the top 5” it saves every candidate, not only the five). One such session costs about \$0.006.
2. **Match columns.** The three tables can have different column names. The program pairs the columns by the values they share.
3. **Choose the key.** It picks the column that names a row: unique in each table and shared between them.
4. **Who holds which rows.** It sorts every key by the attempts that hold it: all three, A and C only, only B. Rows that not all attempts hold are the *separating rows*.
5. **Compare values.** For rows that several attempts hold, it compares the values they give.
6. **Raw records.** It looks the separating rows up in the databases and prints the full records.

Steps 2 to 6 are a program (`dabcheck/diffwit.py`). There is no model in them and no ground truth.

<a id="fig-diffpipe"></a>

![Figure 17](figures/fig17-diffpipe.png)

**Figure 17.** The differential report. Only the first box after the attempts calls a model. The program in the middle is the new technical part.

<details>
<summary>Figure 17 as text</summary>

Attempts A, B, C (steps and answers) → **evidence session** (Haiku, one for each attempt: run the last computation again, change nothing, save the rows behind the answer) → three tables → **program, no model** → report (plain text) → adjudicator (starts from these rows).

The program does five things: (1) match columns by shared values, (2) choose the row key, (3) who holds which rows, (4) compare the values, (5) look up the raw records.

</details>

**A real report.** [Figure 18](#fig-report) is the report for DEPS question 2, the question of [Figure 8](#fig-example). It shows in a few lines what the adjudicator had to find by reading. Attempt B has 161 rows less than A and C, and *moment* is one of them. Attempt A lacks 13 rows that B and C hold, and *semantic-ui* is one of them. The raw records show the cause for A: the two projects are linked by different link types.

<a id="fig-report"></a>

![Figure 18](figures/fig18-report.png)

**Figure 18.** The report of the program for DEPS question 2, shortened (some lines and columns are left out). All names and numbers are from the real file. The notes on the right are mine.

<details>
<summary>Figure 18 as text</summary>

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

</details>

**What the program can do.** [Figure 19](#fig-funnel) counts it. On DAB it lines up the rows of 38 of the 40 split questions, finds a difference in 32, and finds raw records for 31. The re-run gave the answer of its attempt again in 102 of 120 cases on DAB and in 76 of 78 on KramaBench.

<a id="fig-funnel"></a>

![Figure 19](figures/fig19-funnel.png)

**Figure 19.** How far the program gets, in number of questions. The length of a bar is the share of the first bar.

<details>
<summary>Figure 19 as text</summary>

| Step | DAB | KramaBench |
|---|--:|--:|
| Attempts disagree | 40 | 26 |
| Rows lined up | 38 | 24 |
| A difference found | 32 | 18 |
| Raw records found | 31 | 18 |
| All three line up (row vote possible) | 29 | 16 |

</details>

**A first use: what the splits are made of.** The program sorts every split by where it starts ([Figure 20](#fig-causes)). On DAB, 28 of the 40 splits (70%) are about *which rows* are used: a different filter or a different join. On KramaBench it is 16 of 26 (62%). Only a small part is about the last step. This is a result by itself. It needs no model, and anybody can run it again.

<a id="fig-causes"></a>

![Figure 20](figures/fig20-causes.png)

**Figure 20.** Where the split between the three attempts starts, as found by the program. The numbers are questions.

<details>
<summary>Figure 20 as text</summary>

| Where the split starts | DAB (40 split questions) | KramaBench (26 split tasks) |
|---|--:|--:|
| Different rows | 28 (70%) | 16 (61.5%) |
| Same rows, different values | 4 (10%) | 2 (7.7%) |
| Same rows and values (the split is in the last step) | 6 (15%) | 6 (23.1%) |
| Could not line up | 2 (5%) | 2 (7.7%) |

</details>

**The result on the adjudicator.** I gave the report to the adjudicator, with one line that tells it to start from these rows. [Figure 21](#fig-effect) compares it with the plain adjudicator on the same questions.

- **Overall there is no gain.** DAB: 60.0% without the report, 57.5% with it (4 questions better, 6 worse). KramaBench: 56.4% and 59.0% (3 better, 1 worse). Over both: 7 better and 7 worse.
- **It helps when two attempts agree and one does not.** DAB: 70.1% to 72.4%. KramaBench: 56.1% to 59.1%. Over both, 7 questions better and 3 worse.
- **It hurts when all three answers differ** (DAB: 33.3% to 18.2%, 0 better and 4 worse), and when the program has nothing to show (DAB: 58.3% to 41.7%).
- **A rule that I set after seeing this:** send the report only when it shows a difference. This gives 71.6% on DAB and 71.8% on KramaBench, a little above the plain pipeline. Because I chose the rule after the results, it is not a test. It needs new attempts.

<a id="fig-effect"></a>

![Figure 21](figures/fig21-effect.png)

**Figure 21.** Accuracy of the adjudicator without and with the differential report, on groups of the split questions. Each number is a mean over three runs.

<details>
<summary>Figure 21 as text</summary>

Accuracy of the adjudicator, mean over three runs.

| Benchmark | Group of split questions | Questions | Adjudicator | With the report | Change |
|---|---|--:|--:|--:|--:|
| DAB | two against one | 29 | 70.1% | 72.4% | +2.3 |
| DAB | three different answers | 11 | 33.3% | 18.2% | −15.2 |
| DAB | the report shows a difference | 32 | 60.4% | 61.5% | +1.0 |
| DAB | the report shows nothing | 8 | 58.3% | 41.7% | −16.7 |
| KramaBench | two against one | 22 | 56.1% | 59.1% | +3.0 |
| KramaBench | three different answers | 4 | 58.3% | 58.3% | 0 |
| KramaBench | the report shows a difference | 18 | 66.7% | 68.5% | +1.9 |
| KramaBench | the report shows nothing | 8 | 33.3% | 37.5% | +4.2 |

</details>

**Other things I checked.** The report does not make the adjudicator cheaper or shorter: 7.2 steps against 7.6 on DAB, and the same cost. It costs more in total, because of the three evidence sessions (about one attempt more for a split question). The three runs of the adjudicator agree a little more often with the report (85.0% of the questions against 82.5% on DAB, 88.5% against 80.8% on KramaBench), but this is one or two questions.

**Why it does not help more** (my reading). The adjudicator already goes back to the data and finds the split. The report saves it this step. It does not give it something new. And the report says *where* the attempts differ. It cannot say *who is right*. That still needs the meaning of the question, and this is where the model fails.

### Part 2. A vote on rows, not on answers

**Why.** An answer vote looks only at the last line of each attempt. When all three final answers differ, it has nothing to count. But the attempts may still agree on most of the rows. With the rows lined up, we can vote row by row.

**How** ([Figure 22](#fig-rowvote)). Keep each row that at least two attempts hold. For its value, take what most of them give (the median for numbers). Then a short session gets this table and does only the last step of the question (the top 5, the count, the sum). It is told not to build the rows again. This session is cheap: about 0.3 attempts on DAB.

<a id="fig-rowvote"></a>

![Figure 22](figures/fig22-rowvote.png)

**Figure 22.** The row-level vote, as a sketch. An orange cell means that the attempt holds the row.

<details>
<summary>Figure 22 as text</summary>

A sketch with seven rows. “x” means that the attempt holds the row.

| | row 1 | row 2 | row 3 | row 4 | row 5 | row 6 | row 7 |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Attempt A | x | x | x | x | x | | |
| Attempt B | x | x | x | x | | x | |
| Attempt C | x | x | x | | x | | x |
| held by | 3 | 3 | 3 | 2 | 2 | 1 | 1 |
| **Kept** | yes | yes | yes | yes | yes | dropped | dropped |

A row is kept when at least two attempts hold it. Then a short session gets the kept rows and does only the last step of the question.

</details>

**Result.** The vote is possible when all three tables line up: 29 DAB questions and 16 KramaBench tasks. Elsewhere the plain adjudicator answers.

- **KramaBench: the best rule of all.** 73.1% (+3.5 points over one attempt, 12 tasks better and 3 worse, *p* = 0.035). On the 16 tasks: 68.8% against 58.3% for the adjudicator.
- **DAB: the weakest rule.** 67.7% (+1.3 points). On the 29 questions: 49.4% against 62.1% for the adjudicator.
- **Why the two differ.** It is the same story as the answer vote. On DAB two attempts often share the mistake, so they share the wrong rows too, and the vote keeps them. On KramaBench the wrong attempt is usually alone.

### Part 3. A second alarm for answers that agree

**Why.** On DAB, 14 questions have three equal answers that are wrong. On KramaBench there are 18. The first alarm cannot see them. The self-check of [Figure 7](#fig-auroc) can: the third of the agreeing questions with the lowest self-check holds 7 of the 14 on DAB and 12 of the 18 on KramaBench.

**How.** I sent this third (20 DAB questions, 26 KramaBench tasks) to a *verify* session. It gets the three attempts and is told: they agree, but they may share a mistake; list what all three assume and never tested; test it on the data; keep the answer unless the data show a mistake.

**Result** ([Figure 23](#fig-verify)). The self-check finds the right place: the doubted questions are much less accurate than the others. But the verify session cannot repair them. On DAB the accuracy of the doubted questions falls from 68.3% to 61.7% (1 better, 3 worse). On KramaBench it stays at 52.6%. A second look by the same model, at an answer that three attempts share, changes right answers as often as wrong ones.

<a id="fig-verify"></a>

![Figure 23](figures/fig23-verify.png)

**Figure 23.** Questions where the three attempts agree. “Doubted” is the third with the lowest self-check. The self-check separates the groups well. The verify session does not raise the doubted group.

<details>
<summary>Figure 23 as text</summary>

Questions where the three attempts agree. Accuracy of the answer.

| Group | DAB | KramaBench |
|---|--:|--:|
| Not doubted | 83.7% (41 questions) | 88.5% (52 tasks) |
| Doubted, answer kept | 68.3% (20) | 52.6% (26) |
| Doubted, after verify | 61.7% (20) | 52.6% (26) |

</details>

### Part 4. A metamorphic test on the data

**Why.** All parts above need three attempts. A metamorphic test needs one. The idea comes from software testing: change the input in a way that must not change the output, and look if the output changes.

**How** ([Figure 24](#fig-metamorph)). Many DAB columns hold one value in several written forms: a date in three formats, a name with and without spaces at the end, “DOD” and “DoD”. I rewrite each value into *another form that the same column already uses*. The meaning of the data stays the same. A program that handles the column as it is must handle the rewritten column too. Then I run the commands of the attempt again, without any change, on the original data and on the rewritten data, and compare the values of the answer. No model is called.

<a id="fig-metamorph"></a>

![Figure 24](figures/fig24-metamorph.png)

**Figure 24.** The metamorphic test. The commands are the ones the session ran (Bash, Write, Edit), in the same order, in the same jail. Nothing is sent to a model.

<details>
<summary>Figure 24 as text</summary>

- Data as it is → commands of the attempt → answer values.
- Data, rewritten (same meaning, other writing) → the same commands → answer values.
- Compare the two sets of answer values. Same: pass. Changed: flag.

</details>

A scan of the DAB databases found 29 columns that can be rewritten, in 10 datasets:

| Dataset | Columns | Example of a rewrite (both forms are in the column) | Attempts | Flagged |
|---|--:|---|--:|--:|
| crmarenapro | 13 | `'Not Started'` ↔ `'Not Started␣␣'` (spaces at the end) | 32 | 0 |
| imdb | 5 | `'kW00001'` ↔ `'kw00001'` | 30 | 0 |
| yelp | 3 | `'August 01, 2016 at 03:44 AM'` ↔ `'2016-08-01 03:44:00'` | 21 | 1 |
| usaspending | 2 | `'DOD'` ↔ `'DoD'` | 30 | 1 |
| cve | 1 | `'d-link'` ↔ `'D-Link'` | 30 | 1 |
| krama | 1 | `'2002/10/20'` ↔ `'2002-10-20'` | 30 | 0 |
| googlelocal | 1 | `'September 03, 2020 at 04:15 PM'` ↔ `'2020-09-03 16:15:00'` | 12 | 0 |
| stockindex | 1 | `'31 Dec 1986, 00:00'` ↔ `'December 31, 1986 at 12:00 AM'` | 9 | 0 |
| music_brainz | 1 | `'English'` ↔ `'ENGLISH'` | 9 | 0 |
| PANCANCER | 1 | `'ann arbor'` ↔ `'Ann Arbor'` | 9 | 0 |
| All | 29 |  | 212 | 3 |

**Result** ([Figure 25](#fig-mmresult)). I ran 219 attempts again on both versions of the data. For 212 of them I could find the step that prints the answer. In **209 of the 212 the answer stays the same**. The three flagged attempts are not real: in each of them a common word of the answer (“found”, “only”, the number 22) was printed by chance in one run and not in the other. In 39 attempts the output of the answer step did change (other date strings, another row order), and the values of the answer still stayed.

<a id="fig-mmresult"></a>

![Figure 25](figures/fig25-mmresult.png)

**Figure 25.** The metamorphic test on 219 Haiku attempts of the 10 datasets.

<details>
<summary>Figure 25 as text</summary>

| Outcome | Attempts |
|---|--:|
| The answer does not change | 209 |
| Flagged (word matches, not real changes) | 3 |
| Without an answer step to compare | 7 |
| All | 219 |

</details>

**What this means.** It is a negative result, and a useful one. The programs of the agent do not depend on how a value is written. Haiku parses the three date formats and folds the case. So the silent failures on DAB are not format errors. They are errors of *meaning*: which rows belong to the result, which join is right, how to read the question. A fixed rule cannot see such errors, because the wrong program is as well-formed as the right one. This explains why our rule checkers found nothing ([Section 2](#2-what-we-tried-before-and-why-it-did-not-work)), and it agrees with [Figure 20](#fig-causes): most splits are about which rows are used.

One caution: I tested two kinds of rewrite (date formats, and case or spacing). Other kinds, for example a number written in words, are not covered.

### Part 5. Notes from the splits

**Why.** What explains a split is often a fact about the data: this join drops rows, this column has three date formats. Such a fact holds for the other questions on the same data too. If the first attempt knows it, it may not make the mistake.

**How.** A small model reads each differential report and writes up to three facts about the data. Each fact has to quote values from the report. A first attempt on *another* question of the same dataset gets these facts in its prompt (the facts from its own question are left out). It is told that nobody has verified them. Two real notes for yelp:

> - The review table's date column is written in several formats, for example “March 03, 2016 at 03:45 AM”, “09 Jun 2016, 12:46” and “2016-03-13 00:55:00”. Dates must be parsed into one format before filtering by date range, or records will be silently dropped or misdated.
> - Many review rows reference a business_ref that has no matching row in the business table. Any join from reviews to businesses on business_ref silently drops those reviews (346 versus 778 here).

The 40 DAB reports gave 87 facts, and the 26 KramaBench reports gave 51.

**Result.** No gain. I stopped the runs at their cost limit, so they cover the first datasets only.

| One attempt, with and without the notes | Questions | Without | With | Better / worse | *p* |
|---|--:|--:|--:|--:|--:|
| DAB | 39 | 56.4% | 53.0% | 3 / 6 | 0.51 |
| KramaBench | 47 | 63.8% | 61.0% | 4 / 7 | 0.55 |

The notes are true and they read well. The agent still does not do better with them. This is the same as with the data profile in [Section 2](#2-what-we-tried-before-and-why-it-did-not-work): general knowledge about the data, given before the work, does not change what the agent does. An earlier form of notes (written from whole sessions, one run) gave +2.0 points, which is inside the noise.

### All parts side by side

[Figure 26](#fig-extensions) puts the last step with each new part on one scale.

- **No new part beats the plain adjudicator on both benchmarks.** On the two together: adjudicate 71.4%, with the report 71.2%, row-level vote 70.4%, second alarm 70.7%.
- **Two results are worth a new test:** the report on two-against-one splits (better on both benchmarks), and the row-level vote on KramaBench.
- **Two results explain the method:** most splits are about which rows are used ([Figure 20](#fig-causes)), and the attempts pass the metamorphic test ([Figure 25](#fig-mmresult)). So the errors are about meaning, and that is the kind of error that a second look at the data can repair and a fixed rule cannot.

<a id="fig-extensions"></a>

![Figure 26](figures/fig26-extensions.png)

**Figure 26.** The last step with the new parts. “Row-level vote” uses the vote where the rows line up for all three attempts (29 DAB questions, 16 KramaBench tasks) and the adjudicator elsewhere.

<details>
<summary>Figure 26 as text</summary>

Gain over one attempt in points of pass@1, with the 95% interval.

| Last step | DAB (101 questions) | KramaBench (104 tasks) | Both (205 questions) |
|---|--:|--:|--:|
| adjudicate | **+5.0** (1.0 to 8.9) | +1.9 (−0.6 to 4.5) | **+3.4** (1.1 to 5.7) |
| + differential report | +4.0 (0.0 to 7.9) | +2.6 (−0.3 to 5.4) | +3.3 (0.8 to 5.7) |
| row-level vote | +1.3 (−2.6 to 5.3) | **+3.5** (1.0 to 6.4) | +2.4 (0.0 to 4.7) |
| + second alarm | +3.6 (−1.3 to 8.6) | +1.9 (−0.6 to 4.8) | +2.8 (0.0 to 5.5) |

</details>

My reading: the gain comes from the alarm and from going back to the data. More machinery at the last step tells us *why* the method works and where it fails. It does not add points yet. For the final report this is still useful. We can say that the simple method held against five stronger-looking versions of itself.

## 10. What did not help

<a id="fig-failed"></a>

![Figure 27](figures/fig27-failed.png)

**Figure 27.** Other things I tried on DAB. All are single attempts with a changed prompt or setting. None is outside the noise of the baseline (about ±2.5 points between runs).

<details>
<summary>Figure 27 as text</summary>

Change against one normal attempt, in points of pass@1.

| What I changed | Change |
|---|--:|
| Checklist of rules for messy data (in the prompt) | −2.5 |
| “Do it in SQL first” (in the prompt) | −2.0 |
| More thinking (one attempt, high effort) | −0.5 |
| “Do it in pandas first” (in the prompt) | +1.0 |
| Notes from sessions on other questions (one run only) | +2.0 |
| **Adjudicate, more thinking** (for comparison) | **+5.0** |

</details>

- **General advice in the prompt does not help.** The checklist even breaks questions that the agent always got right (their accuracy fell to 90%).
- **Different styles do not make the attempts more useful.** Some attempt is right on 75.2% of the questions, with mixed styles or with the same prompt three times.
- **The earlier checkers** (intent card, probes, derived tables, profile) are in `docs/PROGRESS_NOTES.md`. Short version: each fixes the questions it was built for, and the total does not move.

### One thing that does combine: tables for the dataset

On the five datasets where we wrote derived tables (39 questions), I gave the tables to the adjudicator. Both parts add something ([Figure 28](#fig-tables)). But the tables are written by hand for each dataset, so this is not a general method. I report it apart.

<a id="fig-tables"></a>

![Figure 28](figures/fig28-tables.png)

**Figure 28.** 39 questions of DEPS, civic, cve, krama and yelp. Every question is adjudicated here (default thinking budget). With 39 questions, none of the differences between the bars is significant.

<details>
<summary>Figure 28 as text</summary>

| Policy on the 39 questions | Accuracy |
|---|--:|
| One attempt | 59.8% |
| Adjudicate only | 63.2% |
| Tables only | 68.4% |
| **Adjudicate with tables** | **73.5%** |

</details>

## 11. Limits you should know

- **One agent model.** The pipeline was run with Haiku only. For Sonnet I only checked the alarm ([Figure 6](#fig-alarm)), not the adjudicator.
- **It costs 2.7 to 3.4 attempts.** If the budget is one attempt, this method is not an option.
- **The adjudicator can overrule a correct majority.** This is most of its losses on KramaBench.
- **KramaBench grading is ours.** Our agent answers in free text. A small model first pulls out the final value (it does not see the truth), then the official rule compares it. So 69.6% is not comparable with the leaderboard (best published: about 56%). The comparison between our own rows is fair. Also, the official rule accepts any very small number for two astronomy tasks. I kept the rule as it is.
- **DAB has 8 questions that we mark as benchmark problems.** Without them (93 questions): 71.3% for one attempt and 76.7% for the pipeline. The gain is the same (+5.4 points, *p* = 0.019).
- **The baseline moves between runs.** Five runs give 65.3, 65.3, 68.3, 58.4 and 64.4%. The mean of the five is 64.4%. I always compare the pipeline with the attempts it was built from.
- **The numbers are small.** Five points on DAB are five questions. The intervals are wide, and the result on KramaBench alone is not significant.
- **14 DAB questions stay invisible.** Their three attempts agree and are wrong. The second alarm finds half of them and cannot repair them ([Section 9](#9-can-more-technique-at-the-last-step-do-better)).
- **The new parts were tested once.** The rule “report only when it shows a difference” and the row-level vote on KramaBench were not tested on new attempts.
- **The evidence tables come from a model.** The session that saves the rows of an attempt gave the answer of the attempt again in 102 of 120 cases on DAB. In the other cases its rows may be incomplete. The report says so.

### A fair objection

The method does not make one run better. It needs several runs, and inside one run nothing changes. I think this is the honest state of the project, and the document gives the reason. Checks inside one run did not work ([Section 2](#2-what-we-tried-before-and-why-it-did-not-work)), and the metamorphic test shows why: the errors are choices that look fine, not mistakes of form ([Section 9](#9-can-more-technique-at-the-last-step-do-better)). One run has no way to see such a choice as wrong. A second and a third run can, because they often choose in another way. So the method does not repair the agent. It tells us *when to doubt it*, and this is the problem of silent failures.

## 12. What I think we can claim

1. Disagreement between repeated attempts is a cheap alarm for silent failures. It works for two models and two benchmarks, with no rules about the data.
2. Spending one more session on the alarmed questions, to check the split on the data, is positive on both benchmarks. On DAB it is better than a vote (+4.5 points, *p* = 0.09). On KramaBench the vote is a little better. So we should say “better than one attempt”, not “better than a vote”.
3. A small model with this pipeline comes close to a model that costs 17 times more per attempt.

As far as I could find, nobody has reported this on DAB or KramaBench. The closest work: Universal Self-Consistency (an LLM picks among answers, without going back to the data), CodeMonkeys and Trae Agent (selection among many patches on SWE-bench), DS-STAR (a verifier inside one run), and “Fail Loudly” (silent errors in data agents). We should cite them.

For the five technical parts I ran a search on arXiv on 5 December. The table lists what came closest. **I have not read all of these papers closely. Please open each one before we cite it**, above all the ones marked with a star, which are from 2026 and which I could not check.

| Our part | Closest work found | What is different here |
|---|---|---|
| Agreement as an alarm, adjudication | Universal Self-Consistency; Atomic Self-Consistency (arXiv 2405.13131); Fine-Grained Self-Consistency (2407.02056) | They choose or merge among the answers. They do not go back to the data. |
| Row-level vote | SIRIUS-SQL (2606.01246)\*; Query and Conquer (2503.24364)\* | Agreement on cells is used there to pick one candidate. I found no vote that builds one table from keyed rows. |
| Differential report | RATest (1904.04467); APEL (2205.12422); BigSift (SoCC 2017); DPC (2604.15163)\* | They explain the difference between two queries with small example data. Ours compares the rows of three agent runs. |
| Metamorphic test | MT-Teql (2012.11163); Dr.Spider; SQLHD (2512.22250)\* | They rewrite the question or the schema. I found none that rewrites stored values and runs the same program again. |
| Notes from the splits | Tk-Boost (2602.13521)\*; MIRA (2608.06950)\*; AgentSM (2601.15709)\*; a study of memory in Text-to-SQL (2608.07213)\* | A crowded area. Our source of notes (rows that separate attempts) is new, and the result is negative. |

## 13. A possible outline for our final report

This follows the flow that Minhyeok proposed. First, three sentences that I would not write, because the data do not support them:

- “Running the agent several times reduces randomness, and this raises the score.” A vote over the same attempts gives +0.5 points on DAB. The gain needs the step that goes back to the data.
- “Adjudication is better than a vote.” It is on DAB (+4.5 points, *p* = 0.09). On KramaBench the vote is a little better.
- “The new technical parts improve the method.” None of them does on both benchmarks.

The table gives, for each part, the message in one sentence and where the material is in this document.

| Part of the report | Message | Material |
|---|---|---|
| 1. Problem and baseline | Data agents fail silently. Haiku gets 66.3% on DAB, and the same baseline moves by 10 points between runs. | [Section 1](#1-setup-what-we-measure-and-how); [Figures 3](#fig-noise), [5](#fig-taxonomy) |
| 2. What we tried first | The intent card warns on right runs as often as on wrong ones. Checks on the data fix the questions they target, and the total does not move. | [Section 2](#2-what-we-tried-before-and-why-it-did-not-work); [Figure 4](#fig-warn) |
| 3. The method | Disagreement between attempts is an alarm. On an alarm, one session goes back to the data. | [Section 3](#3-the-idea); [Figures 1](#fig-pipeline), [6](#fig-alarm), [7](#fig-auroc), [8](#fig-example) |
| 4. Main results | +5.0 points on DAB. A vote gives nothing there. The gain holds on new attempts and is positive on a second benchmark. | [Sections 4](#4-result-on-dataagentbench) to [8](#8-does-it-hold-on-another-benchmark); [Figures 2](#fig-hero), [10](#fig-gains), [12](#fig-splits), [13](#fig-ablation), [14](#fig-cost), [15](#fig-replication), [16](#fig-krama) |
| 5. Analysis | Five technical additions do not beat the simple method. Most splits are about which rows are used, and the errors are about meaning. | [Section 9](#9-can-more-technique-at-the-last-step-do-better); [Figures 20](#fig-causes), [21](#fig-effect), [25](#fig-mmresult), [26](#fig-extensions) |
| 6. Limits and related work | One model, several runs for one question, small numbers. | [Sections 11](#11-limits-you-should-know), [12](#12-what-i-think-we-can-claim) |

### Where things are

|   |   |
|---|---|
| Branch | `adjudicate` |
| Run a condition | `experiments/live_probe.py` with `--conditions adjudicate`, `DAB_EFFORT=high` |
| Agreement judge | `experiments/answer_agreement.py` |
| Tables in this note | `experiments/exp_final.py`, `exp_pool.py`, `exp_replication.py`; outputs in `experiments/results/` |
| KramaBench | `experiments/kramabench_live.py` (setup), `experiments/krama_grade.py` (grader) |
| New parts | `dabcheck/diffwit.py` (rows behind a split, row-level vote), `dabcheck/metamorph.py` and `experiments/exp_metamorph.py` (metamorphic test), `experiments/exp_alarm.py`, `exp_resolve.py`, `make_witness_notes.py` |
| This document | `docs/report/report.tex` (PDF), `docs/report/REPORT.md` (the same as text), `docs/report/figures/` (each figure as PNG and PDF). How to build them: `docs/report/README.md` |
| Plan and status | `docs/EXPERIMENT_PLAN.md` |

## Appendix: every experiment so far

One row for one experiment, old ones too. All runs use Haiku. Numbers are pass@1 in percent. “Before” is one plain attempt on the same questions. “Up / down” counts the questions that got better or worse, and *p* is the sign test on them. The mark in front is my reading of the row:

▲ better, and unlikely to be noise (*p* < 0.05) · △ better, but could be noise · – no real change (within 1 point) · ▽ worse

**A. Warnings and extra data inside one attempt (early work, small samples)**

|  | Experiment | Size | Before | After | Change | Up / down | *p* |
|:-:|---|--:|--:|--:|--:|:-:|--:|
| △ | Probe warnings during the run, round 2 | 24 runs | 66.7 | 75.0 | +8.3 | – | – |
| △ | Probe warnings during the run, round 3 | 16 runs | 68.8 | 87.5 | +18.8 | – | – |
| ▽ | Also check the wording of the final answer | 24 runs | 66.7 | 50.0 | −16.7 | – | – |
| △ | Derived tables, generic | 69 q | 75.4 | 77.8 | +2.4 | 8 / 6 | 0.79 |
| △ | Derived tables written for the dataset, first version | 10 q | 46.7 | 63.3 | +16.7 | 4 / 1 | 0.38 |
| ▽ | Data profile shown before the question | 14 q | 57.1 | 52.4 | −4.8 | 0 / 2 | 0.50 |
| △ | Fork notices held until the answer | 14 q | 57.1 | 61.9 | +4.8 | 3 / 2 | 1.00 |
| – | ↳ the same, ten trials on the questions that moved | 30 runs | 36.7 | 36.7 | 0.0 | – | 1.00 |
| – | Profile, fork notices and tables together | 14 q | 57.1 | 57.1 | 0.0 | 2 / 3 | 1.00 |

**B. One attempt with a changed prompt or setting (DAB, 101 questions)**

|  | Experiment | Size | Before | After | Change | Up / down | *p* |
|:-:|---|--:|--:|--:|--:|:-:|--:|
| △ | Notes from earlier runs in the prompt | 101 q | 66.3 | 68.3 | +2.0 | 15 / 10 | 0.42 |
| ▽ | Checklist before the final answer | 101 q | 66.3 | 63.9 | −2.5 | 13 / 17 | 0.58 |
| ▽ | SQL-first style | 101 q | 66.3 | 64.4 | −2.0 | 11 / 12 | 1.00 |
| – | pandas-first style | 101 q | 66.3 | 67.3 | +1.0 | 12 / 11 | 1.00 |
| – | More thinking budget | 101 q | 66.3 | 65.8 | −0.5 | 12 / 15 | 0.70 |

**C. Several attempts (DAB, 101 questions, attempts 1 to 3)**

|  | Experiment | Size | Before | After | Change | Up / down | *p* |
|:-:|---|--:|--:|--:|--:|:-:|--:|
| – | Majority vote over 3 attempts | 101 q | 66.3 | 66.8 | +0.5 | 8 / 7 | 1.00 |
| – | Majority vote over 5 attempts | 101 q | 64.4 | 65.2 | +0.9 | – | – |
| △ | On a split: answer again with more thinking, no adjudication | 101 q | 66.3 | 68.3 | +2.0 | 9 / 8 | 1.00 |
| △ | On a split: adjudicate, default thinking | 101 q | 66.3 | 69.3 | +3.0 | 14 / 6 | 0.12 |
| △ | On a split: adjudicate, with probe warnings | 101 q | 66.3 | 68.6 | +2.3 | 13 / 7 | 0.26 |
| ▲ | **On a split: adjudicate, more thinking (the pipeline)** | 101 q | 66.3 | **71.3** | **+5.0** | 15 / 4 | 0.019 |
| △ | Stop early: 2 attempts first, then the pipeline | 101 q | 66.3 | 70.0 | +3.6 | 15 / 6 | 0.078 |
|  | *Ceiling: any of the 3 attempts is right* | 101 q | 66.3 | 75.2 | +8.9 | 18 / 0 |  |

**D. Checks of the main result (DAB)**

|  | Experiment | Size | Before | After | Change | Up / down | *p* |
|:-:|---|--:|--:|--:|--:|:-:|--:|
| ▲ | Pipeline on attempts with three different styles | 101 q | 65.7 | 70.6 | +5.0 | 17 / 4 | 0.007 |
| ▲ | Pipeline without the 8 benchmark-problem questions | 93 q | 71.3 | 76.7 | +5.4 | 15 / 4 | 0.019 |
| △ | Fresh attempts 4 to 6: third attempt, no adjudication | 101 q | 61.4 | 63.4 | +2.0 | 9 / 6 | 0.61 |
| ▲ | **Fresh attempts 4 to 6: stop early, then adjudicate** | 101 q | 61.4 | **67.0** | **+5.6** | 13 / 3 | 0.021 |

**E. With tables written for the dataset (39 questions, every question adjudicated)**

|  | Experiment | Size | Before | After | Change | Up / down | *p* |
|:-:|---|--:|--:|--:|--:|:-:|--:|
| △ | Adjudicate only | 39 q | 59.8 | 63.2 | +3.4 | 6 / 4 | 0.75 |
| △ | Tables only | 39 q | 59.8 | 68.4 | +8.5 | 9 / 8 | 1.00 |
| △ | Adjudicate with tables | 39 q | 59.8 | 73.5 | +13.7 | 11 / 4 | 0.12 |

**F. Another benchmark: KramaBench (104 tasks), and both benchmarks together**

|  | Experiment | Size | Before | After | Change | Up / down | *p* |
|:-:|---|--:|--:|--:|--:|:-:|--:|
| ▲ | KramaBench: majority vote over 3 attempts | 104 q | 69.6 | 73.2 | +3.7 | 14 / 3 | 0.013 |
| △ | KramaBench: the pipeline | 104 q | 69.6 | 71.5 | +1.9 | 9 / 4 | 0.27 |
| △ | KramaBench: stop early, then adjudicate | 104 q | 69.6 | 72.4 | +2.9 | 12 / 4 | 0.077 |
|  | *Ceiling: any of the 3 attempts is right* | 104 q | 69.6 | 76.9 | +7.4 | 18 / 0 |  |
| △ | Both: majority vote over 3 attempts | 205 q | 68.0 | 70.1 | +2.1 | 22 / 10 | 0.050 |
| ▲ | **Both: the pipeline** | 205 q | 68.0 | **71.4** | **+3.4** | 24 / 8 | 0.007 |
| ▲ | Both: stop early, then adjudicate | 205 q | 68.0 | 71.2 | +3.3 | 27 / 10 | 0.008 |

**H. New technical parts at the last step (5 December)**

|  | Experiment | Size | Before | After | Change | Up / down | *p* |
|:-:|---|--:|--:|--:|--:|:-:|--:|
| ▲ | DAB: adjudicate with the differential report | 101 q | 66.3 | 70.3 | +4.0 | 13 / 4 | 0.049 |
| △ | KramaBench: adjudicate with the differential report | 104 q | 69.6 | 72.1 | +2.6 | 12 / 4 | 0.077 |
| ▲ | Both: adjudicate with the differential report | 205 q | 68.0 | 71.2 | +3.3 | 25 / 8 | 0.005 |
| △ | DAB: row-level vote, adjudicate where rows do not line up | 101 q | 66.3 | 67.7 | +1.3 | 10 / 6 | 0.45 |
| ▲ | KramaBench: row-level vote, adjudicate elsewhere | 104 q | 69.6 | 73.1 | +3.5 | 12 / 3 | 0.035 |
| ▲ | Both: row-level vote, adjudicate elsewhere | 205 q | 68.0 | 70.4 | +2.4 | 22 / 9 | 0.029 |
| △ | DAB: pipeline plus the second alarm (verify) | 101 q | 66.3 | 70.0 | +3.6 | 16 / 7 | 0.093 |
| ▽ | ↳ verify alone, on the 20 doubted questions | 20 q | 68.3 | 61.7 | −6.7 | 1 / 3 | 0.63 |
| – | ↳ verify alone, KramaBench, 26 doubted tasks | 26 q | 52.6 | 52.6 | 0.0 | 1 / 1 | 1.00 |
| – | DAB: adjudicate with generic derived tables (24 split questions) | 24 q | 70.8 | 68.1 | −2.8 | 0 / 2 | 0.50 |
| ▽ | DAB: one attempt with notes from the splits (stopped early) | 39 q | 56.4 | 53.0 | −3.4 | 3 / 6 | 0.51 |
| ▽ | KramaBench: one attempt with notes from the splits (stopped early) | 47 q | 63.8 | 61.0 | −2.8 | 4 / 7 | 0.55 |

**G. Checks without a before and after**

|   |   |
|---|---|
| Rule warnings from the intent card (162 recorded runs) | A warning on 24% of the wrong runs and on 19% of the right runs. No signal. |
| The same with an LLM judge | 38% of the wrong runs, 31% of the right runs. No signal. |
| Disagreement as an alarm, Haiku on DAB | 61 questions agree: 78.7% right. 40 disagree: 47.5% right. |
| Disagreement as an alarm, Sonnet on DAB | 58 agree: 86.8% right. 42 disagree: 55.6% right. |
| Disagreement as an alarm, Haiku on KramaBench | 78 agree: 76.5% right. 26 disagree: 48.7% right. |
| Answer-time fork on recorded answers | Fires on 8 of 617 answers, all from one question. Too rare to matter. |
| Step warnings on reference solutions | KramaBench: 0 tasks. BIRD Mini-Dev: 8 of 500 questions (1.7%). Few false alarms. |
| Reference: Sonnet, one attempt, DAB | 73.0%, at about 17 times the cost of one Haiku attempt. Not rerun. |
| Alarm as a ranking of attempts (AUROC), DAB / KramaBench | Agreement 0.70 / 0.63. Self-check 0.67 / 0.75. Both 0.75 / 0.75. Rule warnings 0.56 / 0.54. |
| Differential report: what the program can do | Rows lined up on 38 of 40 (DAB) and 24 of 26 (KramaBench). A difference found on 32 and 18. |
| Metamorphic test, 219 attempts on rewritten data | The answer stays for 209 of 212. The 3 others are word matches. |

Notes. Rows in A are small and came first. They pointed us to the idea, and they are not evidence by themselves. “Runs” means the size is counted in sessions, not in questions. The vote over 5 is compared with the mean of five attempts (64.4%). In E every question is adjudicated, so the rows there do not use the alarm. In H, “before” for the row with 24 questions is the plain adjudicator on the same questions; the two rows with notes were stopped at the cost limit, so they cover the first datasets only.

## Appendix: the words I use

| Word | Meaning in this document |
|---|---|
| Attempt | One full session of the agent on one question, from the prompt to the final answer |
| Session | One run of Claude Code. An attempt is a session. The adjudicator is a session too. |
| Pass@1 | The share of attempts that the grader accepts. For a question: 0, 1/3, 2/3 or 1 with three attempts. |
| Agree / split | The three attempts give the same final answer, or not. Judged by a small model from the answers alone. |
| Two against one | A split where two attempts give the same answer and the third another one |
| Adjudicator | The extra session on a split. It reads the three attempts, checks the split on the data, and answers. |
| Vote | Take the answer that most attempts give. With three different answers, the first attempt is taken. |
| Stop early | Run two attempts. Run the third, and then the adjudicator, only when the two disagree. |
| Up / down | The number of questions whose score is higher or lower than with one attempt |
| Sign test | A test on up and down only. It asks: could this many more ups than downs be chance? |
| 95% interval | From a bootstrap over questions: the range in which the number falls in 95% of the resamples |
| AUROC | How well a signal ranks right attempts before wrong ones. 0.5 is a coin, 1.0 is perfect. |
| Self-check | The same model reads the question and one answer, and says how sure it is that the answer is right |
| Evidence table | The rows that the answer of an attempt is computed from, saved before its last step |
| Separating rows | Rows that some attempts hold and others do not |
| Differential report | The text that the program writes about the separating rows, the different values and the raw records |
| Row-level vote | Keep the rows that at least two attempts hold, then do the last step of the question on them |
| Metamorphic test | Rewrite the data into another form with the same meaning, run the same program, and look if the answer changes |

# Data-verified extraction-program search (offline)

Programs are chosen by data-only objectives (`dabcheck/extractsearch.py`); the answers are computed with the chosen programs and only then compared with `ground_truth.csv` and the question's `validate.py`. Baselines are the agents' programs named in `results/failure-review/*.json`, run through the same pipeline.

## Summary

| question | program found | coverage on the data | computed answer | validator | verdict |
|---|---|---|---|---|---|
| DEPS_DEV_V1 q1 | stars: `[comma] N star(s) \| star(s) count of N \| starred by N` | 770/770 rows, 0 truncated, 0 conflicts | top 4 + lodash tie (95 packages at 57779) | PASS | fixed; `(\d+) stars` reads 599/770 with 52 truncations -> FAIL |
| DEPS_DEV_V1 q2 | forks: `[comma] N fork(s) \| fork(s) count of N \| forked N` | 770/770 rows, 0 truncated, 0 conflicts | mui-org/material-ui 30522, moment/moment 7201, semantic-org/semantic-ui 4955, react-native-elements/react-native-elements 4623, sveltejs/svelte 4091 | PASS | fixed; comma grammar with one phrasing loses moment/moment (FAIL) |
| krama q4 | grammar `comma_space_dec` + date shapes + pairing by population table / phrasing | 4022/4022 rows paired; roles check 4022/4022 | Miami-Fort Lauderdale-West Palm Beach 903/100K -> 319655 | PASS | fixed; comma-only grammar -> Orlando-Kissimmee-Sanford (H2's answer) |
| krama q6 | date shape -> field order (12-digit = yymmdd by distribution); labels by level threshold | 103 samples, 0 undated; thresholds ecoli/fresh=235.0, enterococci/marine=104.0, enterococci/fresh=61.0 | 4/103 = 3.88% | PASS | fixed; substring label -> 21.36% (H1/H2's 21.36) |
| yelp q4 | `segment=runs2-noloc, vocabulary pass=ci (71 labels)` | coverage 0.99, recurrence 0.75 | Restaurants, 3.6337 (27 businesses, 778 reviews) | PASS | fixed; tail-after-cue splitter -> Restaurants, 3.6793 (FAIL) |
| yelp q7 | same label program; dates by shape | user/review dates unread 0/0 | Restaurants, Food, American (New), Shopping, Breakfast & Brunch | PASS | fixed; tail-after-cue drops Breakfast & Brunch (FAIL) |
| usaspending | parse_amount (exact formats) | 522/10266 rows exact; 9744 prose rows with no digit | - | - | not recoverable by extraction: prose is a magnitude band |

## DEPS_DEV_V1 q1 / q2 (stars, forks in `project_info.Project_Information`)

Rows: 770. Project name: slash token [\w.-]+/[\w.-]+ looked up in project_packageversion.ProjectName; exactly one name in 768 rows, several in 0, slash token outside the vocabulary in 1.

| anchor | program found | rows mentioning | read | multi-value | truncated | claimed by other anchor |
|---|---|---:|---:|---:|---:|---:|
| stars | `[comma] N star(s) \| star(s) count of N \| starred by N` | 770 | 770 | 0 | 0 | 0 |
| forks | `[comma] N fork(s) \| fork(s) count of N \| forked N` | 770 | 770 | 0 | 0 | 0 |
| issues | `[comma] N open issue(s) \| issue(s) count of N` | 770 | 770 | 0 | 0 | 0 |

Same objectives for the agents' programs:

| program | anchor | read | truncated |
|---|---|---:|---:|
| found | stars | 770/770 | 0 |
| found | forks | 770/770 | 0 |
| agent_naive | stars | 599/770 | 52 |
| agent_naive | forks | 548/770 | 18 |
| agent_comma_one_phrasing | stars | 599/770 | 0 |
| agent_comma_one_phrasing | forks | 548/770 | 0 |

| program | q1 top-5 (stars) | q1 validator | q2 top-5 (forks) | q2 validator |
|---|---|---|---|---|
| found | @dmrvos/infrajs>0.0.5>typescript 2.6.2 (94931); @dmrvos/infrajs>0.0.6>typescript 2.6.2 (94931); @dylanvann/svelte 3.25.4 (73499); @dumc11/tailwindcss 0.4.0 (73464); @dollarshaveclub/cli>1.0.0>lodash 4.17.4 (57779) [5th place: 95-way tie] | PASS | mui-org/material-ui (30522); moment/moment (7201); semantic-org/semantic-ui (4955); react-native-elements/react-native-elements (4623); sveltejs/svelte (4091) | PASS |
| agent_naive | @ec-nordbund/leaflet 1.7.1 (38715); @dongjiang/textmate-grammars 0.0.5 (18526); @dpoineau/react-scripts>1.0.0>node-sass 3.10.1 (8498); @dollarshaveclub/cli>1.0.0>qs 6.4.0 (8073); @dollarshaveclub/cli>1.1.0>qs 6.4.0 (8073) [5th place: 42-way tie] | FAIL: Missing or mis-versioned above-cutoff package: @dmrvos/infrajs>0.0.6>typescript  | semantic-org/semantic-ui (4955); react-native-community/react-native-webview (2962); react-native-device-info/react-native-device-info (1449); sass/node-sass (1326); mbrn/material-table (1035) | FAIL: Missing project name: mui-org/material-ui |
| agent_comma_one_phrasing | @dylanvann/svelte 3.25.4 (73499); @dumc11/tailwindcss 0.4.0 (73464); @dman777/shadow-dom-quill-temp 1.0.0 (42407); @dothq/styled-components 1.0.0 (39660); @dynasty/styled-components 3.2.1 (39660) [5th place: 2-way tie] | FAIL: Missing or mis-versioned above-cutoff package: @dmrvos/infrajs>0.0.6>typescript  | mui-org/material-ui (30522); semantic-org/semantic-ui (4955); react-native-elements/react-native-elements (4623); sveltejs/svelte (4091); tailwindcss/tailwindcss (3848) | FAIL: Missing project name: moment/moment |

Ground truth q1: `['@dmrvos/infrajs>0.0.6>typescript,2.6.2', '@dmrvos/infrajs>0.0.5>typescript,2.6.2', '@dylanvann/svelte,3.25.4', '@dumc11/tailwindcss,0.4.0', '@dwarvesf/react-scripts>0.7.0>lodash.indexof,4.0.5']`; q2: `['mui-org/material-ui,0.2.0,30522', 'moment/moment,2.22.2,7201', 'semantic-org/semantic-ui,2.2.11,4955', 'react-native-elements/react-native-elements,4.0.2,4623', 'sveltejs/svelte,3.25.4,4091']`

## krama q4 (identity-theft rate per 100K in MSA report prose)

Rows: 4022; rows with exactly one date: 4022. Date program: `M99, 9999 -> month-name; 9999/9999 -> mdY/dmY; 99999999 -> Ymd; 999999/99 -> Ymd; 99M-9999 -> month-name; 9999-9999 -> Ymd`.

Number grammar chosen: `comma_space_dec`; constants removed (values in >=30% of rows): [100000].

| grammar | rows whose 4 numbers pair into (count, rate) with one count/rate ratio | rows with truncated numbers | numbers per row |
|---|---:|---:|---|
| digits | 1293/4022 | 2741 | {4: 1942, 6: 847, 5: 797, 7: 252, 8: 135, 9: 39} |
| comma | 2678/4022 | 1344 | {4: 2678, 5: 1122, 6: 206, 7: 16} |
| comma_dec | 2678/4022 | 1344 | {4: 2678, 5: 1122, 6: 206, 7: 16} |
| comma_space_dec | 4022/4022 | 0 | {4: 4022} |

The ratio invariant fixes the grammar but not the roles (c1/r1 = c2/r2 also means c1/c2 = r1/r2). Pairing: rule A (implied population count/rate*100K vs the population table in domain_assets, where decisive) on 3473 rows; rule P (same phrasing -> same number positions, learned from A's rows) on 4022 rows over 33/33 phrasings; A and P agree on 3473/3473; undecided 0.
Role rule: identity-theft pair = the pair in the position of the word "identity" relative to "fraud"; independent check: identity count < fraud count in 4022/4022 rows.

Highest 2024 identity-theft rate: **Miami-Fort Lauderdale-West Palm Beach, FL Metropolitan Statistical Area** at 903 per 100K (row: "As of September02, 2024, Miami-Fort Lauderdale-West Palm Beach, FL Metropolitan Statistical Area recorded fraud and identity theft rates of 2 793 and 903 per 100K, with counts of 171462 and 55 457, respectively.").
Population 2024 / 2020 (Wikipedia table in domain_assets): 6457988 / 6138333; change **319655**; ground truth 319655; validator: PASS.

Baseline (comma-only grammar, as in H2): 2678 rows paired; Miami 2024 row paired: False; answer Orlando-Kissimmee-Sanford, FL Metropolitan Statistical Area -> 267137. Baseline (right grammar, ratio-only pairing, no second source): New York-Newark-Jersey City, NY-NJ Metropolitan Statistical Area at 67819 -> -141661.

## krama q6 (compact timestamps in bacterial-sample prose)

Water temperature: units seen {'degrees Fahrenheit': 1870, '°F': 1942, 'K': 1914, '°C': 3838, 'F': 1944, 'C': 1940, 'degrees Celsius': 1890, 'celsius': 1936}; median in Celsius per unit after the hint's conversions {'degrees Fahrenheit': 19.2, '°F': 19.1, 'K': 19.3, '°C': 19.2, 'F': 19.15, 'C': 19.4, 'degrees Celsius': 19.1, 'celsius': 19.4} (agreement across units is the check). Temperature dates: `99/99/9999 -> mdY/dmY; M 99, 9999 -> month-name; 99-99-9999 -> dmY; 9999/99/99 -> Ymd; 9999-99-99 -> Ymd; 99 M 9999 -> month-name` (unread 0). Coldest beach 2008-2016: **Ocean @ Squibnocket Beach** (10.55 C over 2 readings).

Bacterial sample lines: 319911; lines for that beach: 221. Date program learned on all lines: `9999-99-99 99:99:99 -> Ymd; 99 M 9999 99:99:99 -> month-name; 99999999 99-99-99 -> Ymd; 99999999T999999 -> Ymd; M 99, 9999 99:99:99 -> month-name; 999999999999 -> ymd; 99999999999999 -> Ymd; 99-99-99 99-99-99 -> ymd`.

| shape | example | values | order(s) chosen | unread | year-ambiguous | best alternatives (valid, distribution distance) |
|---|---|---:|---|---:|---:|---|
| `99999999T999999` | `20040603T000000` | 40108 | Ymd | 0 | 0 | Ymd (40108, 0.009); Ydm (14903, 0.685); dYm (1435, 1.509) |
| `M 99, 9999 99:99:99` | `June 14, 2010 00:00:00` | 39936 | month-name | 0 | 0 | month-name (39936, 0.011) |
| `99999999 99-99-99` | `20110803 00-00-00` | 40122 | Ymd | 0 | 0 | Ymd (40122, 0.01); Ydm (14901, 0.688); dYm (1461, 1.521) |
| `999999999999` | `220810000000` | 39796 | ymd | 0 | 0 | ymd (39796, 0.012); dmy (39796, 0.343); mdy (18356, 0.978) |
| `99-99-99 99-99-99` | `21-07-19 00-00-00` | 39586 | ymd | 0 | 0 | ymd (39586, 0.015); dmy (39586, 0.342); mdy (18330, 0.974) |
| `99999999999999` | `20130620000000` | 39704 | Ymd | 0 | 0 | Ymd (39704, 0.01); Ydm (14694, 0.69); dYm (1416, 1.516) |
| `9999-99-99 99:99:99` | `2015-09-01 00:00:00` | 40505 | Ymd | 0 | 0 | Ymd (40505, 0.013); Ydm (14896, 0.7) |
| `99 M 9999 99:99:99` | `01 Jul 2008 00:00:00` | 40154 | month-name | 0 | 0 | month-name (40154, 0.013) |

Label program: the 16 result templates (numbers and indicator masked) are put on the violation or compliant side by a level threshold per (indicator, water type), chosen so that the fewest samples fall on the wrong side of their template:

| group | threshold learned | samples | samples on the wrong side | violation / compliant templates |
|---|---:|---:|---:|---|
| ecoli/fresh | 235.0 | 131203 | 10 | 8 / 8 |
| enterococci/marine | 104.0 | 165827 | 1 | 8 / 8 |
| enterococci/fresh | 61.0 | 22797 | 0 | 8 / 8 |
| ecoli/marine | 1500.0 | 84 | 0 | 1 / 11 |

Template labels (majority over groups) agree with a negation-aware keyword reading on 16/16 templates (disagreements: []).

Answer: 4 violations / 103 samples = **3.88%**; ground truth 3.88; validator: PASS.
Baselines: T0/T1 year reader (no 12/14-digit stamps) {'samples': 68, 'violations': 2, 'rate_pct': 2.94}; H1/H2 'violation recorded' substring label {'samples': 103, 'violations': 22, 'rate_pct': 21.36}.

## yelp q4 / q7 (categories only in free-text descriptions)

Label program chosen: `segment=runs2-noloc, vocabulary pass=ci (71 labels)`; metrics {'coverage': 0.99, 'recurrence': 0.75, 'label_like': 1.0, 'labels_per_row': 4.44, 'distinct_labels': 182, 'score': 2.74, 'non_label_samples': []}.

| program | coverage | recurrence | label-like | labels/row | score |
|---|---:|---:|---:|---:|---:|
| segment=tail, vocabulary pass=none (56 labels) | 1.0 | 0.582 | 0.8251 | 3.66 | 2.4071 |
| segment=tail, vocabulary pass=cs (56 labels) | 1.0 | 0.6645 | 0.8596 | 4.56 | 2.5241 |
| segment=tail, vocabulary pass=ci (56 labels) | 1.0 | 0.6667 | 0.8606 | 4.59 | 2.5272 |
| segment=runs1, vocabulary pass=none (98 labels) | 1.0 | 0.7227 | 0.884 | 8.62 | 2.6067 |
| segment=runs1, vocabulary pass=cs (98 labels) | 1.0 | 0.7339 | 0.8886 | 8.98 | 2.6225 |
| segment=runs1, vocabulary pass=ci (98 labels) | 1.0 | 0.7353 | 0.8893 | 9.03 | 2.6246 |
| segment=runs2, vocabulary pass=none (86 labels) | 1.0 | 0.7558 | 0.8454 | 6.47 | 2.6012 |
| segment=runs2, vocabulary pass=cs (86 labels) | 1.0 | 0.7591 | 0.8476 | 6.56 | 2.6067 |
| segment=runs2, vocabulary pass=ci (86 labels) | 1.0 | 0.7606 | 0.8485 | 6.6 | 2.6091 |
| segment=runs2-noloc, vocabulary pass=none (71 labels) | 0.94 | 0.7436 | 1.0 | 4.33 | 2.6836 |
| segment=runs2-noloc, vocabulary pass=cs (71 labels) | 0.99 | 0.7483 | 1.0 | 4.41 | 2.7383 |
| segment=runs2-noloc, vocabulary pass=ci (71 labels) | 0.99 | 0.75 | 1.0 | 4.44 | 2.74 |

Review dates: `9999-99-99 99:99:99 -> Ymd; 99 M 9999, 99:99 -> month-name; M 99, 9999 at 99:99 PM -> month-name; M 99, 9999 at 99:99 AM -> month-name` (unread 0); user dates: `9999-99-99 99:99:99 -> Ymd; 99 M 9999, 99:99 -> month-name; M 99, 9999 at 99:99 PM -> month-name; M 99, 9999 at 99:99 AM -> month-name` (unread 0).

| program | q4 answer | q4 detail | q4 validator | q7 answer | q7 detail | q7 validator |
|---|---|---|---|---|---|---|
| found | Restaurants, 3.6337 | 27 businesses, 778 reviews | PASS | Restaurants, Food, American (New), Shopping, Breakfast & Brunch | [('Restaurants', 58), ('Food', 38), ('American (New)', 24), ('Shopping', 20), ('Breakfast & Brunch', 19), ('Automotive', 17), ('Local Services', 17)] | PASS |
| baseline_tail_after_cue | Restaurants, 3.6793 | 15 businesses, 449 reviews | FAIL Value '3.63' not found in LLM output. | Restaurants, Food, Shopping, Local Services, American (New) | [('Restaurants', 29), ('Food', 21), ('Shopping', 16), ('Local Services', 16), ('American (New)', 12), ('Active Life', 10), ('Home Services', 10)] | FAIL Missing category: Breakfast & Brunch |

Ground truth q4: `Restaurant,3.633676092544987`; q7: `Restaurants / Food / American (New) / Shopping / Breakfast & Brunch`

## usaspending (amounts as prose)

`contract_amounts.amount_text`: 10266 rows; exact numeric formats 522, spelled-out numbers 0, prose 9744 (of which 0 contain any digit). Most frequent band phrases: [('five-figure', 4590), ('six-figure', 1897), ('seven-figure', 396), ('low-to-mid millions', 373), ('hundreds of thousands', 352), ('four-figure', 279), ('mid-six-figure', 209), ('eight-figure', 140), ('million', 107), ('tens of millions', 44), ('nine-figure', 26), ('sub-million', 26)].

Not recoverable by extraction: the prose states a magnitude band, not a number, so no extraction program can read the exact amount. The questions need a band classifier calibrated on the exact rows and recipient totals (a semantic step).

Run time: 62.4 s.

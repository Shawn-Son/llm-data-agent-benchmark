# Haiku failures with Sonnet as reference (baseline, 3 trials each, grader defects rescored)

101 questions. Mean pass@1: Haiku 0.663, Sonnet 0.730.

Failed sessions, answered (silent) vs abstained or empty (loud): haiku 83 answered, 19 abstained, sonnet 70 answered, 11 abstained.

| Class | questions |
|---|---|
| haiku passes | 67 |
| benchmark | 10 |
| shared | 9 |
| capability | 8 |
| beyond both | 7 |

| Question | Haiku | Sonnet | class | Haiku abstained / failed | note |
|---|---|---|---|---|---|
| DEPS_DEV_V1 q1 | 0.33 | 0.00 | shared | 0/2 |  |
| DEPS_DEV_V1 q2 | 0.33 | 0.67 | capability | 0/2 |  |
| GITHUB_REPOS q1 | 0.00 | 0.00 | shared | 0/3 | both read README.md from contents (105-138 files, 12-17%); GT counts 3 files |
| PANCANCER_ATLAS q1 | 0.00 | 0.00 | shared | 0/3 |  |
| agnews q2 | 0.00 | 0.00 | benchmark | 0/3 | categories judged by the agent; Haiku t2 gave 16/111 as "14.4%" (GT 16/111), outside tol 1e-4 |
| agnews q3 | 0.00 | 0.00 | benchmark | 0/3 | no category labels in the data; an exact answer (tol 0.01) needs the original AG News labels |
| bookreview q2 | 0.33 | 1.00 | capability | 0/2 |  |
| civic_unstructured q2 | 0.00 | 0.33 | shared | 0/3 |  |
| civic_unstructured q3 | 0.00 | 0.00 | shared | 0/3 |  |
| civic_unstructured q5 | 0.00 | 0.00 | shared | 0/3 |  |
| civic_unstructured q6 | 0.00 | 0.67 | capability | 0/3 |  |
| civic_unstructured q7 | 0.00 | 0.00 | shared | 0/3 |  |
| civic_unstructured q10 | 0.00 | 0.33 | beyond both | 0/3 | statuses read by hand from agenda text, 0.56-0.77; the one Sonnet pass is "$0.686M" |
| crmarenapro q2 | 0.00 | 0.00 | shared | 0/3 |  |
| crmarenapro q7 | 0.00 | 0.67 | capability | 0/3 |  |
| crmarenapro q12 | 0.00 | 0.33 | shared | 0/3 |  |
| cve q1 | 0.00 | 0.67 | capability | 0/3 |  |
| cve q3 | 0.00 | 0.00 | beyond both | 3/3 | keys in ~25 encodings: Haiku abstains, Sonnet decodes most and lands close |
| cve q4 | 0.00 | 0.00 | beyond both | 2/3 | keys in ~25 encodings: Haiku abstains, Sonnet decodes most and lands close |
| cve q6 | 0.00 | 0.33 | beyond both | 3/3 | keys in ~25 encodings: Haiku abstains, Sonnet decodes most and lands close |
| cve q8 | 0.00 | 0.00 | beyond both | 3/3 | keys in ~25 encodings: Haiku abstains, Sonnet decodes most and lands close |
| cve q9 | 0.33 | 0.33 | beyond both | 2/2 | keys in ~25 encodings: Haiku abstains, Sonnet decodes most and lands close |
| cve q10 | 0.33 | 0.00 | beyond both | 2/2 | keys in ~25 encodings: Haiku abstains, Sonnet decodes most and lands close |
| googlelocal q2 | 0.33 | 1.00 | benchmark | 0/2 | grader reads 10 characters after a name, documents 50 (rescored here) |
| imdb q6 | 0.33 | 1.00 | capability | 0/2 |  |
| krama q8 | 0.33 | 0.67 | capability | 0/2 |  |
| music_brainz_20k q1 | 0.00 | 1.00 | capability | 0/3 |  |
| usaspending q1 | 0.00 | 0.00 | benchmark | 0/3 | amounts are prose in the data; the ground truth uses hidden amounts |
| usaspending q2 | 0.00 | 0.00 | benchmark | 2/3 | amounts are prose in the data |
| usaspending q4 | 0.33 | 0.67 | benchmark | 0/2 | grader takes the last "agency:" match |
| usaspending q5 | 0.00 | 0.33 | benchmark | 0/3 | amounts are prose in the data |
| usaspending q6 | 0.00 | 0.00 | benchmark | 0/3 | ground truth keeps one trailing-comma name apart |
| usaspending q8 | 0.00 | 0.67 | benchmark | 1/3 | amounts are prose in the data (2 of 32 awards say only "substantial"; Sonnet counts them in) |
| usaspending q9 | 0.00 | 0.00 | benchmark | 0/3 | amounts are prose in the data |

## Notes from reading the sessions

- Grader false passes (graded passed, no answer given): Haiku cve q9 t2 and q10 t2 (abstained; "8" and "5" appear in
  the explanation), Sonnet agnews q4 t2, usaspending q4 t2, q7 t3 (abstained), civic_unstructured q10 t2 ("$0.686M"
  matches 0.69). Left as graded in the pass rates above.
- Sonnet reached the 30-minute limit in 6 cve sessions (empty answers, no cost recorded); one cve q10 session never
  reached the API.
- Sonnet is worse than Haiku on civic_unstructured q4 (0.00 vs 0.67) and crmarenapro q3 (0.33 vs 1.00).

## The capability class, read session by session (Haiku failed, Sonnet passed)

- music_brainz_20k q1: Haiku sums 4 of the 5 track records of the song, missing "GetMe Bodied" (track 5281). The
  filter_values probe finds exactly that record in all 3 silent sessions; with the notice sent (runs-v2/v3 `probe`,
  `probe-answer`) Haiku passes 10/10, silent 0/10. Solved by the method; the baseline does not show it.
- DEPS_DEV_V1 q2: fork counts parsed from prose miss some phrasings (moment/moment or semantic-ui drop out). The
  extract probe fires in 2 of 3 sessions; with derived tables (extracted fields) Haiku passes 10/10 (`derived`, `full`)
  against 1/5 silent. Solved by the method.
- imdb q6: "name contains 'An'" read case-insensitively (SQLite LIKE, or `.lower()` in Python) gives 17 credits
  and another answer; the literal reading gives 3. Sonnet takes the literal reading 2 of 3 times. A reading fork
  (case), not a capability gap; no probe tests it yet.
- cve q1: the CVE key decoding of the beyond-both class; Sonnet decodes with KEV notes as labels.
- civic_unstructured q6, crmarenapro q7 (a 365-day validity window: 367 days elapsed), krama q8 (patient id S016
  vs the case number 358), bookreview q2 (English and category from prose; Haiku drops books): judgment and
  reasoning depth in one question each; no common step to check.

## The shared class, read against the data (both models fail with the same answer)

- PANCANCER_ATLAS q1: two columns hold a histology: histological_type (3 names) and icd_o_3_histology (5 ICD-O
  codes). The ground truth groups by the codes (log10(x+1) reproduces it); all 6 sessions group by the names, and
  the question's square-bracket clause fits the names (only histological_type has '[Discrepancy]'). A column fork
  in a GROUP BY, the same kind as the date-column fork of crmarenapro q12.
- crmarenapro q2: the quote breaks two articles. It has PulseSim Pro without the bundle the "Mandatory Bundles"
  article requires (the answer of all 6 sessions). The ground truth names "Volume-Based Discounts", whose
  thresholds read $5 / $10 / $20 in the data; as written, the quote does not break it. A ground-truth problem.
- crmarenapro q12: "April 2023" by CreatedDate (all sessions) or by the contract's CompanySignedDate (ground
  truth): the date-column fork the probe already reports.
- DEPS_DEV_V1 q1: the ground truth ranks dependency-path names ('@dmrvos/infrajs>0.0.6>typescript') as packages
  and breaks a tie at 5th place; sessions that list those names and the tie still fail on the 5th row.
- civic_unstructured q2-q7: funding names that are one project (FEMA / CalOES suffixes, a leading year, a typo)
  and a report whose header date (2021-10-27) is three months before events its text reports as past (rid_0010);
  the profile now states both (experiments/results/profile_rules_check.txt).

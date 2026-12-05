# Card -> Check -> Warn: offline replay (stepcheck_digest_probes)

243 finished runs of 61 questions; no agent was run. A warning counts when the monitor would have sent it during the run.

## rules

| Runs graded | Runs | Defect | Fork | Conflict | Absent | Any | Warnings (field/kind) |
|---|---|---|---|---|---|---|---|
| wrong | 166 | 0 | 0 | 0 | 0 | 0 | - |
| right | 77 | 0 | 0 | 0 | 0 | 0 | - |

## resolved

| Runs graded | Runs | Defect | Fork | Conflict | Absent | Any | Warnings (field/kind) |
|---|---|---|---|---|---|---|---|
| wrong | 166 | 0 | 0 | 0 | 0 | 0 | - |
| right | 77 | 0 | 0 | 0 | 0 | 0 | - |

## probes

| Runs graded | Runs | Defect | Fork | Conflict | Absent | Any | Warnings (field/kind) |
|---|---|---|---|---|---|---|---|
| wrong | 166 | 20 (12%), median at 62% of the run | 11 (7%), median at 57% of the run | 0 | 0 | 28 (17%), median at 60% of the run | extraction/defect 10, population/defect 13, population/fork 12, window/defect 2 |
| right | 77 | 8 (10%), median at 53% of the run | 4 (5%), median at 53% of the run | 0 | 0 | 12 (16%), median at 53% of the run | extraction/defect 3, population/defect 3, population/fork 4, window/defect 3 |

Open at the answer: wrong: 1 of 166 runs answer on a date filter that still drops or adds rows.

## Wrong runs by labelled failure category (rules)

| Category | Wrong runs | Defect | Fork | Conflict | Absent | Any | Any at or before the labelled root-cause turn |
|---|---|---|---|---|---|---|---|
| Identifier joins and identity | 39 | 0 | 0 | 0 | 0 | 0 | 0 |
| Cohort and aggregation | 30 | 0 | 0 | 0 | 0 | 0 | 0 |
| Extraction and representation | 27 | 0 | 0 | 0 | 0 | 0 | 0 |
| Temporal state and status | 21 | 0 | 0 | 0 | 0 | 0 | 0 |
| Execution and unsupported result | 20 | 0 | 0 | 0 | 0 | 0 | 0 |
| Semantic classification | 17 | 0 | 0 | 0 | 0 | 0 | 0 |
| Answer format vs validator | 12 | 0 | 0 | 0 | 0 | 0 | 0 |

## Wrong runs by labelled failure category (resolved)

| Category | Wrong runs | Defect | Fork | Conflict | Absent | Any | Any at or before the labelled root-cause turn |
|---|---|---|---|---|---|---|---|
| Identifier joins and identity | 39 | 0 | 0 | 0 | 0 | 0 | 0 |
| Cohort and aggregation | 30 | 0 | 0 | 0 | 0 | 0 | 0 |
| Extraction and representation | 27 | 0 | 0 | 0 | 0 | 0 | 0 |
| Temporal state and status | 21 | 0 | 0 | 0 | 0 | 0 | 0 |
| Execution and unsupported result | 20 | 0 | 0 | 0 | 0 | 0 | 0 |
| Semantic classification | 17 | 0 | 0 | 0 | 0 | 0 | 0 |
| Answer format vs validator | 12 | 0 | 0 | 0 | 0 | 0 | 0 |

## Wrong runs by labelled failure category (probes)

| Category | Wrong runs | Defect | Fork | Conflict | Absent | Any | Any at or before the labelled root-cause turn |
|---|---|---|---|---|---|---|---|
| Identifier joins and identity | 39 | 8 | 4 | 0 | 0 | 10 | 8 |
| Cohort and aggregation | 30 | 1 | 7 | 0 | 0 | 7 | 7 |
| Extraction and representation | 27 | 3 | 0 | 0 | 0 | 3 | 3 |
| Temporal state and status | 21 | 2 | 0 | 0 | 0 | 2 | 2 |
| Execution and unsupported result | 20 | 1 | 0 | 0 | 0 | 1 | 0 |
| Semantic classification | 17 | 3 | 0 | 0 | 0 | 3 | 3 |
| Answer format vs validator | 12 | 2 | 0 | 0 | 0 | 2 | 0 |

## Per question (probes)

| Question | Card: date field / window / as-of | Wrong runs warned | Right runs warned | Warnings (field/kind) |
|---|---|---|---|---|
| DEPS_DEV_V1 q1 | - / - / - | 2/3 | 0/0 | extraction/defect 2 |
| DEPS_DEV_V1 q2 | - / - / - | 1/2 | 0/2 | extraction/defect 2 |
| GITHUB_REPOS q1 | - / - / - | 4/4 | 0/0 | population/fork 4 |
| GITHUB_REPOS q4 | - / - / - | 0/1 | 0/3 | - |
| PANCANCER_ATLAS q1 | - / - / - | 0/4 | 0/0 | - |
| PANCANCER_ATLAS q3 | - / - / - | 0/2 | 0/2 | - |
| PATENTS q2 | - / - / - | 0/2 | 0/2 | - |
| PATENTS q3 | - / - / - | 0/3 | 0/1 | - |
| agnews q2 | - / - / - | 0/3 | 0/1 | - |
| agnews q3 | - / - / - | 0/4 | 0/0 | - |
| agnews q4 | - / - / - | 0/2 | 0/2 | - |
| civic_unstructured q2 | - / - / - | 0/4 | 0/0 | - |
| civic_unstructured q3 | - / - / - | 0/4 | 0/0 | - |
| civic_unstructured q4 | - / - / - | 0/3 | 0/1 | - |
| civic_unstructured q5 | - / - / - | 0/4 | 0/0 | - |
| civic_unstructured q6 | - / - / - | 0/4 | 0/0 | - |
| civic_unstructured q7 | - / - / - | 0/2 | 0/2 | - |
| civic_unstructured q9 | - / - / - | 0/3 | 0/1 | - |
| civic_unstructured q10 | - / - / - | 0/3 | 0/1 | - |
| crmarenapro q2 | - / - / - | 1/2 | 0/2 | population/defect 1 |
| crmarenapro q3 | - / - / - | 0/1 | 0/3 | - |
| crmarenapro q7 | - / - / - | 1/3 | 1/1 | population/defect 2 |
| crmarenapro q12 | - / - / - | 0/4 | 0/0 | - |
| crmarenapro q13 | - / - / - | 0/3 | 0/1 | - |
| cve q1 | - / - / - | 2/3 | 1/1 | extraction/defect 3, population/defect 2 |
| cve q2 | - / - / - | 0/2 | 1/2 | extraction/defect 1 |
| cve q3 | - / - / - | 1/4 | 0/0 | extraction/defect 1 |
| cve q4 | - / - / - | 0/4 | 0/0 | - |
| cve q5 | - / - / - | 2/4 | 0/0 | population/defect 2 |
| cve q6 | - / - / - | 0/4 | 0/0 | - |
| cve q7 | - / - / - | 1/1 | 0/3 | extraction/defect 1 |
| cve q8 | - / - / - | 1/4 | 0/0 | population/defect 1 |
| cve q9 | - / - / - | 1/3 | 1/1 | extraction/defect 2 |
| cve q10 | - / - / - | 1/4 | 0/0 | extraction/defect 1, population/fork 2 |
| googlelocal q2 | - / - / - | 2/2 | 1/2 | population/defect 5 |
| googlelocal q3 | - / - / - | 0/3 | 0/1 | - |
| imdb q2 | - / - / - | 0/1 | 0/3 | - |
| imdb q5 | - / - / - | 0/2 | 0/2 | - |
| imdb q6 | - / - / - | 1/3 | 0/1 | population/defect 1 |
| imdb q9 | - / - / - | 3/4 | 0/0 | population/defect 1, population/fork 3 |
| imdb q10 | - / - / - | 1/1 | 2/3 | population/defect 1, population/fork 3 |
| krama q2 | - / - / - | 0/1 | 0/3 | - |
| krama q3 | - / - / - | 0/2 | 0/2 | - |
| krama q4 | - / - / - | 0/2 | 0/2 | - |
| krama q6 | - / - / - | 0/4 | 0/0 | - |
| krama q7 | - / - / - | 0/1 | 0/3 | - |
| krama q9 | - / - / - | 0/1 | 0/3 | - |
| krama q10 | - / - / - | 0/2 | 0/2 | - |
| music_brainz_20k q1 | - / - / - | 2/2 | 2/2 | population/fork 4 |
| stockmarket q4 | - / - / - | 0/4 | 0/0 | - |
| usaspending q1 | - / - / - | 0/4 | 0/0 | - |
| usaspending q2 | - / - / - | 0/3 | 0/1 | - |
| usaspending q4 | - / - / - | 0/1 | 0/3 | - |
| usaspending q5 | - / - / - | 0/4 | 0/0 | - |
| usaspending q6 | - / - / - | 0/4 | 0/0 | - |
| usaspending q8 | - / - / - | 0/2 | 0/2 | - |
| usaspending q9 | - / - / - | 0/4 | 0/0 | - |
| yelp q2 | - / - / - | 0/2 | 0/2 | - |
| yelp q3 | - / - / - | 1/1 | 3/3 | window/defect 5 |
| yelp q4 | - / - / - | 0/1 | 0/3 | - |
| yelp q7 | - / - / - | 0/2 | 0/2 | - |

## Date forks resolved against the data

| Question | Status | Readings (entities in the period) | Material pairs (shared, Jaccard) |
|---|---|---|---|

## Warnings sent

- DEPS_DEV_V1 q1 H1 (wrong, labelled Extraction and representation at turn 15), step 8/12 (turn 11), defect (rule): Your pattern (\d+) stars matches 571 of the 739 values of project_info.Project_Information that mention 'stars'. 168 mention 'stars' and do not match (for example 'an open issues count of 55, a stars count of 95'); in 52 the digits it captures are part of a longer number ('2,715' is read as 715). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+stars?\b|\bstars?\b(?:\s+(?:count|number|total))?(?:\s+(?:of|is|was|:))?\s*(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 739 of the 739 values in full. Use it, or state why those values do not count.
- DEPS_DEV_V1 q1 H2 (wrong, labelled Extraction and representation at turn 9), step 6/8 (turn 9), defect (rule): Your pattern ([\d,]+) stars matches 589 of the 739 values of project_info.Project_Information that mention 'stars'. 150 mention 'stars' and do not match (for example 'an open issues count of 55, a stars count of 95'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+stars?\b|\bstars?\b(?:\s+(?:count|number|total))?(?:\s+(?:of|is|was|:))?\s*(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 739 of the 739 values in full. Use it, or state why those values do not count.
- DEPS_DEV_V1 q2 H1 (wrong, labelled Extraction and representation at turn 11), step 7/7 (turn 11), defect (rule): Your pattern (\d+) forks matches 516 of the 670 values of project_info.Project_Information that mention 'forks'. 154 mention 'forks' and do not match (for example ', a stars count of 953, and a forks count of 12'); in 18 the digits it captures are part of a longer number ('2,137' is read as 137). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+forks?\b|\bforks?\b(?:\s+(?:count|number|total))?(?:\s+(?:of|is|was|:))?\s*(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 670 of the 670 values in full. Use it, or state why those values do not count.
- DEPS_DEV_V1 q2 H1 (wrong, labelled Extraction and representation at turn 11), step 7/7 (turn 11), defect (rule): Your pattern ([\d,]+) stars matches 589 of the 739 values of project_info.Project_Information that mention 'stars'. 150 mention 'stars' and do not match (for example 'an open issues count of 55, a stars count of 95'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+stars?\b|\bstars?\b(?:\s+(?:count|number|total))?(?:\s+(?:of|is|was|:))?\s*(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 739 of the 739 values in full. Use it, or state why those values do not count.
- GITHUB_REPOS q1 T0 (wrong, labelled Cohort and aggregation at turn 6), step 4/7 (turn 5), fork (rule): Your filter on contents.sample_path = 'README.md' keeps 128 rows. 5 more rows hold a value that differs from 'README.md' only in case (for example 'readme.md'). With those rows included your query returns 133, not 128. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- GITHUB_REPOS q1 T1 (wrong, labelled Cohort and aggregation at turn 10), step 6/9 (turn 6), fork (rule): Your filter on contents.sample_path = 'README.md' keeps 128 rows. 5 more rows hold a value that differs from 'README.md' only in case (for example 'readme.md'). With those rows included your query returns 133, 133, not 128, 128. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- GITHUB_REPOS q1 H1 (wrong, labelled Cohort and aggregation at turn 12), step 8/8 (turn 12), fork (rule): Your filter on contents.sample_path = 'README.md' keeps 128 rows. 5 more rows hold a value that differs from 'README.md' only in case (for example 'readme.md'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- GITHUB_REPOS q1 H2 (wrong, labelled Cohort and aggregation at turn 9), step 4/8 (turn 5), fork (rule): Your filter on contents.sample_path = 'README.md' keeps 128 rows. 5 more rows hold a value that differs from 'README.md' only in case (for example 'readme.md'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- crmarenapro q2 H1 (wrong, labelled Semantic classification at turn 18), step 10/11 (turn 15), defect (rule): Your filter on Knowledge__kav.Title LIKE '%Implementation%' keeps 0 rows. No value of Knowledge__kav.Title contains 'Implementation'; VoiceCallTranscript__c.Body__c does (1731 rows). Check whether the condition belongs on VoiceCallTranscript__c.Body__c.
- crmarenapro q7 H1 (wrong, labelled Temporal state and status at turn 22), step 10/15 (turn 15), defect (rule): Your filter on Knowledge__kav.Title = 'Product Quantity Limits' keeps 0 rows. 1 more row holds a value that differs from 'Product Quantity Limits' only in case (for example 'Product Quantity Limits   '). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- crmarenapro q7 H2 (right), step 12/12 (turn 20), defect (rule): Your filter on LiveChatTranscript.CaseId LIKE '%DDyznIAD%' keeps 0 rows. No value of LiveChatTranscript.CaseId contains 'DDyznIAD'; Case.Id does (1 rows). Check whether the condition belongs on Case.Id.
- cve q1 T0 (right), step 8/15 (turn 8), defect (rule): Your pattern CVE-2023-\d+ matches 165 of the 1583 values of kev_entries.notes that mention 'CVE'. 1418 mention 'CVE' and do not match (for example 'ps://nvd.nist.gov/vuln/detail/CVE-2025-47729'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+CVEs?\b|\bCVEs?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 1583 of the 1583 values in full. Use it, or state why those values do not count.
- cve q1 H1 (wrong, labelled Identifier joins and identity at turn 60), step 8/56 (turn 12), defect (rule): Your pattern ^CVE-\d{4}-\d{4,}$ matches 0 of the 4109 values of cves.cve_id that mention 'CVE'. 4109 mention 'CVE' and do not match (for example 'blob-aadko::id=(mlj@e6l~LECVE_2022_48828:'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+CVEs?\b|\bCVEs?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 1794 of the 4109 values in full. Use it, or state why those values do not count.
- cve q1 H2 (wrong, labelled Identifier joins and identity at turn 104), step 9/59 (turn 14), defect (rule): Your filter on vendor_aliases.alias LIKE '%apache%' keeps 0 rows. No value of vendor_aliases.alias contains 'apache'; kev_vendor_aliases.canonical_vendor does (4 rows). Check whether the condition belongs on kev_vendor_aliases.canonical_vendor.
- cve q1 H2 (wrong, labelled Identifier joins and identity at turn 104), step 10/59 (turn 16), defect (rule): Your filter on cpe_matches.criteria LIKE 'cpe:2.3:a:asf%' keeps 0 rows. 392 more rows hold a value that differs from 'cpe:2.3:a:asf' only in case (for example 'cpe:2.3:a:ASF:tomcat:11.0.0:*:*:*:*:*:*:*'). With those rows included your query returns 392 rows, not 0. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- cve q1 H2 (wrong, labelled Identifier joins and identity at turn 104), step 56/59 (turn 107), defect (rule): Your pattern tri(\d{4}) matches 585 of the 834 values of cves.cve_id that mention 'tri'. 249 mention 'tri' and do not match (for example 'blob-aekam$slot:epn/tri6HH~JIK074-1'). Widen the pattern, or state why those values do not count.
- cve q10 H1 (wrong, labelled Identifier joins and identity at turn 67), step 16/38 (turn 28), defect (rule): Your pattern (?i)cve[^0-9a-z]{0,3}(\d{4})[^0-9a-z]{0,3}(\d{4,7})(?!\d) matches 881 of the 4106 values of cvss_metadata.cve_id that mention 'cve'. 3225 mention 'cve' and do not match (for example 'blob-aadko::id=[dig@cve-2023630?JMO'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+cves?\b|\bcves?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 1793 of the 4106 values in full. Use it, or state why those values do not count.
- cve q10 H1 (wrong, labelled Identifier joins and identity at turn 67), step 26/38 (turn 48), fork (rule): Your filter on cpe_matches.criteria LIKE '%microsoft%' keeps 52 rows. 20 more rows hold a value that differs from 'microsoft' only in case (for example 'vnd_e68b07 Elite Slice G2 With Microsoft Teams Rooms -'). With those rows included your query returns 72, not 52. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- cve q10 H1 (wrong, labelled Identifier joins and identity at turn 67), step 26/38 (turn 48), fork (rule): Your filter on cpe_matches.criteria LIKE '%windows%' keeps 13848 rows. 6981 more rows hold a value that differs from 'windows' only in case (for example 'MSFT-Corp Windows -'). With those rows included your query returns 5000 rows, not 5000. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- cve q2 H1 (right), step 11/34 (turn 19), defect (rule): Your pattern CVE[-_ :]?(\d{4})[-_ :]?(\d{4,7}) matches 885 of the 4109 values of cves.cve_id that mention 'CVE'. 3224 mention 'CVE' and do not match (for example 'blob-aadko::id=[dig@cve-2023630?JMO'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+CVEs?\b|\bCVEs?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 1794 of the 4109 values in full. Use it, or state why those values do not count.
- cve q3 H1 (wrong, labelled Execution and unsupported result at turn 49), step 31/31 (turn 58), defect (rule): Your pattern CVE-(\d{4})-\d{4,} matches 219 of the 4109 values of cves.cve_id that mention 'CVE'. 3890 mention 'CVE' and do not match (for example 'blob-aadko::id=(mlj@e6l~LECVE_2022_48828:'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+CVEs?\b|\bCVEs?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 1794 of the 4109 values in full. Use it, or state why those values do not count.
- cve q5 H1 (wrong, labelled Answer format vs validator at turn 0), step 5/32 (turn 8), defect (rule): Your filter on kev_entries.cve_ref LIKE '%tomcat%' keeps 0 rows. No value of kev_entries.cve_ref contains 'tomcat'; kev_entries.products_csv does (5 rows). Check whether the condition belongs on kev_entries.products_csv.
- cve q5 H2 (wrong, labelled Answer format vs validator at turn 0), step 5/36 (turn 7), defect (rule): Your filter on kev_entries.cve_ref LIKE '%tomcat%' keeps 0 rows. No value of kev_entries.cve_ref contains 'tomcat'; kev_entries.products_csv does (5 rows). Check whether the condition belongs on kev_entries.products_csv.
- cve q7 H1 (wrong, labelled Identifier joins and identity at turn 68), step 16/46 (turn 27), defect (rule): Your pattern CVE[-_:]?(\d{4})[-_:]?(\d{4,7}) matches 20 of the 290 values of cpe_matches.cve_id that mention 'CVE' (sample). 270 mention 'CVE' and do not match (for example 'cpe-abgcj::id=slot:npfcve:2024:20d26@'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+CVEs?\b|\bCVEs?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 97 of the 290 values in full. Use it, or state why those values do not count.
- cve q8 H1 (wrong, labelled Identifier joins and identity at turn 53), step 29/32 (turn 54), defect (rule): Your filter on vendor_aliases.alias LIKE '%micro%' keeps 0 rows. No value of vendor_aliases.alias contains 'micro'; kev_entries.vendor_project does (276 rows). Check whether the condition belongs on kev_entries.vendor_project.
- cve q9 H1 (right), step 10/29 (turn 16), defect (rule): Your pattern CVE-\d{4}-\d+ matches 809 of the 4109 values of cves.cve_id that mention 'CVE'. 3300 mention 'CVE' and do not match (for example 'blob-aadko::id=(mlj@e6l~LECVE_2022_48828:'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+CVEs?\b|\bCVEs?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 1794 of the 4109 values in full. Use it, or state why those values do not count.
- cve q9 H2 (wrong, labelled Identifier joins and identity at turn 20), step 10/16 (turn 18), defect (rule): Your pattern cve[-_:]?(20\d\d)[-_:]+(\d{4,7})(?!\d) matches 876 of the 4109 values of cves.cve_id that mention 'cve'. 3233 mention 'cve' and do not match (for example 'blob-aadko::id=[dig@cve-2023630?JMO'). A wider pattern, r'(\d[\d,]*(?:\.\d+)?)\s+cves?\b|\bcves?\b[^.\d]{0,25}?(\d[\d,]*(?:\.\d+)?)' (take the first group that is not empty, remove the commas), reads 1794 of the 4109 values in full. Use it, or state why those values do not count.
- googlelocal q2 T0 (right), step 3/10 (turn 3), defect (rule): Your filter on business_description.description LIKE '%massage therapy%' keeps 0 rows. No value of business_description.description contains 'massage therapy'; review.text does (1 rows). Check whether the condition belongs on review.text.
- googlelocal q2 T0 (right), step 7/10 (turn 7), defect (rule): Your filter on business_description.description LIKE '%massage%' keeps 0 rows. No value of business_description.description contains 'massage'; business_description.name does (7 rows). Check whether the condition belongs on business_description.name.
- googlelocal q2 H1 (wrong, labelled Semantic classification at turn 6), step 5/7 (turn 6), defect (rule): Your filter on business_description.description LIKE '%massage%' keeps 0 rows. No value of business_description.description contains 'massage'; business_description.name does (7 rows). Check whether the condition belongs on business_description.name.
- googlelocal q2 H2 (wrong, labelled Semantic classification at turn 6), step 4/7 (turn 6), defect (rule): Your filter on business_description.description LIKE '%massage%' keeps 0 rows. No value of business_description.description contains 'massage'; business_description.name does (7 rows). Check whether the condition belongs on business_description.name.
- googlelocal q2 H2 (wrong, labelled Semantic classification at turn 6), step 5/7 (turn 8), defect (rule): Your filter on business_description.MISC LIKE '%massage%' keeps 0 rows. No value of business_description.MISC contains 'massage'; business_description.name does (7 rows). Check whether the condition belongs on business_description.name.
- imdb q10 T1 (right), step 8/15 (turn 9), fork (rule): Your filter on keyword.keyword = 'superhero' keeps 1 rows. 1 more row holds a value that differs from 'superhero' only in spacing, punctuation or case (for example 'super-hero'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- imdb q10 H1 (wrong, labelled Identifier joins and identity at turn 9), step 5/14 (turn 7), fork (rule): Your filter on keyword.keyword = 'superhero' keeps 1 rows. 1 more row holds a value that differs from 'superhero' only in spacing, punctuation or case (for example 'super-hero'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- imdb q10 H1 (wrong, labelled Identifier joins and identity at turn 9), step 6/14 (turn 9), defect (rule): Your join keyword.id = movie_keyword.keyword_id matches 1535 keys of a sample of 4025. With keys embedded integer id, 4025 match: 2490 keys are lost to formatting (for example 'kwd....10012' and 'kw10012'). Apply the same rule to both sides before joining (in Python: int(re.sub(r'\D', '', str(x)) or -1)), or state why the unmatched rows should be dropped.
- imdb q10 H2 (right), step 5/13 (turn 7), fork (rule): Your filter on keyword.keyword = 'superhero' keeps 1 rows. 1 more row holds a value that differs from 'superhero' only in spacing, punctuation or case (for example 'super-hero'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- imdb q6 H1 (wrong, labelled Identifier joins and identity at turn 18), step 12/19 (turn 20), defect (rule): Your join keyword.id = movie_keyword.keyword_id matches 1535 keys of a sample of 4025. With keys embedded integer id, 4025 match: 2490 keys are lost to formatting (for example 'kwd....10012' and 'kw10012'). Apply the same rule to both sides before joining (in Python: int(re.sub(r'\D', '', str(x)) or -1)), or state why the unmatched rows should be dropped.
- imdb q9 T0 (wrong, labelled Cohort and aggregation at turn 14), step 5/23 (turn 5), fork (rule): Your filter on company_name.name LIKE '%lionsgate%' keeps 10 rows. 13 more rows hold a value that differs from 'lionsgate' only in spacing, punctuation or case (for example 'Lions Gate Films'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- imdb q9 T1 (wrong, labelled Cohort and aggregation at turn 9), step 8/26 (turn 9), defect (rule): Your filter on role_type.role = 'head writer' keeps 0 rows; = 'written by' keeps 0 rows; = 'story' keeps 0 rows; = 'story editor' keeps 0 rows. No value of role_type.role contains 'head writer', 'written by', 'story editor'; person_info.info does (16, 1764, 14 rows in a sample of 200000 rows); no value of role_type.role contains 'story'; name.name does (73 rows in a sample of 400000 rows). Check whether the condition belongs on person_info.info; check whether the condition belongs on name.name.
- imdb q9 T1 (wrong, labelled Cohort and aggregation at turn 9), step 8/26 (turn 9), fork (rule): Your filter on company_name.name LIKE '%lionsgate%' keeps 10 rows. 13 more rows hold a value that differs from 'lionsgate' only in spacing, punctuation or case (for example 'Lions Gate Films'). With those rows included your query returns 23 rows, not 10. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- imdb q9 H1 (wrong, labelled Cohort and aggregation at turn 9), step 4/7 (turn 6), fork (rule): Your filter on company_name.name LIKE '%lionsgate%' keeps 10 rows. 13 more rows hold a value that differs from 'lionsgate' only in spacing, punctuation or case (for example 'Lions Gate Films'). With those rows included your query returns 23 rows, not 10. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- music_brainz_20k q1 T0 (right), step 3/4 (turn 3), fork (rule): Your filter on tracks.title LIKE '%get me bodied%' keeps 4 rows. 1 more row holds a value that differs from 'get me bodied' only in spacing, punctuation or case (for example 'GetMe Bodied'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- music_brainz_20k q1 T1 (right), step 3/6 (turn 3), fork (rule): Your filter on tracks.title LIKE '%get me bodied%' keeps 4 rows. 1 more row holds a value that differs from 'get me bodied' only in spacing, punctuation or case (for example 'GetMe Bodied'). Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- music_brainz_20k q1 H1 (wrong, labelled Identifier joins and identity at turn 3), step 3/4 (turn 3), fork (rule): Your filter on tracks.title LIKE '%get me bodied%' keeps 4 rows. 1 more row holds a value that differs from 'get me bodied' only in spacing, punctuation or case (for example 'GetMe Bodied'). With those rows included your query returns 5 rows, not 4. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- music_brainz_20k q1 H2 (wrong, labelled Identifier joins and identity at turn 3), step 3/5 (turn 3), fork (rule): Your filter on tracks.title LIKE '%get me bodied%' keeps 4 rows. 1 more row holds a value that differs from 'get me bodied' only in spacing, punctuation or case (for example 'GetMe Bodied'). With those rows included your query returns 5 rows, not 4. Whether they count is for the question and the database description to say: if the description says such values are noisy or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter.
- yelp q3 T0 (wrong, labelled Temporal state and status at turn 3), step 3/6 (turn 3), defect (rule): Your filter on review.date keeps 65 rows. 211 rows have a date from 2018-01-01 to 2018-12-31 once the values are parsed: the filter misses 146 of them (for example '01 May 2018, 16:14'). date mixes 3 date formats. The values parse with these formats: '%B %d, %Y at %I:%M %p', '%Y-%m-%d %H:%M:%S', '%d %b %Y, %H:%M'. On parsed dates your query returns 211, 67, not 65, 36. Parse with these formats before filtering, or state why the filter is right.
- yelp q3 T0 (wrong, labelled Temporal state and status at turn 3), step 7/6 (turn 7), defect (rule): Your answer rests on the filter of step 3 on review.date, which misses 146 rows. No later step parsed the dates. Redo the filter on parsed dates before answering, or state why the answer does not depend on it.
- yelp q3 T1 (right), step 3/6 (turn 3), defect (rule): Your filter on review.date keeps 81 rows. 211 rows have a date from 2018-01-01 to 2018-12-31 once the values are parsed: the filter misses 130 of them (for example '01 May 2018, 16:14'). date mixes 3 date formats. The values parse with these formats: '%B %d, %Y at %I:%M %p', '%Y-%m-%d %H:%M:%S', '%d %b %Y, %H:%M'. On parsed dates your query returns 67, 211, not 43, 81. Parse with these formats before filtering, or state why the filter is right.
- yelp q3 H1 (right), step 9/11 (turn 14), defect (rule): Your filter on review.date keeps 65 rows. 211 rows have a date from 2018-01-01 to 2018-12-31 once the values are parsed: the filter misses 146 of them (for example '01 May 2018, 16:14'). date mixes 3 date formats. The values parse with these formats: '%B %d, %Y at %I:%M %p', '%Y-%m-%d %H:%M:%S', '%d %b %Y, %H:%M'. On parsed dates your query returns 211, not 65. Parse with these formats before filtering, or state why the filter is right.
- yelp q3 H2 (right), step 5/8 (turn 7), defect (rule): Your filter on review.date (strptime with 3 formats in Python) keeps 150 rows. 211 rows have a date from 2018-01-01 to 2018-12-31 once the values are parsed: the filter misses 61 of them (for example '01 Nov 2018, 00:25'). date mixes 3 date formats. The values parse with these formats: '%B %d, %Y at %I:%M %p', '%Y-%m-%d %H:%M:%S', '%d %b %Y, %H:%M'. Parse with all of them before filtering, or state why those rows do not count.

Questions without a card (no API key and no card file): DEPS_DEV_V1 q1, DEPS_DEV_V1 q2, GITHUB_REPOS q1, GITHUB_REPOS q4, PANCANCER_ATLAS q1, PANCANCER_ATLAS q3, PATENTS q2, PATENTS q3, agnews q2, agnews q3, agnews q4, civic_unstructured q2, civic_unstructured q3, civic_unstructured q4, civic_unstructured q5, civic_unstructured q6, civic_unstructured q7, civic_unstructured q9, civic_unstructured q10, crmarenapro q2, crmarenapro q3, crmarenapro q7, crmarenapro q12, crmarenapro q13, cve q1, cve q2, cve q3, cve q4, cve q5, cve q6, cve q7, cve q8, cve q9, cve q10, googlelocal q2, googlelocal q3, imdb q2, imdb q5, imdb q6, imdb q9, imdb q10, krama q2, krama q3, krama q4, krama q6, krama q7, krama q9, krama q10, music_brainz_20k q1, stockmarket q4, usaspending q1, usaspending q2, usaspending q4, usaspending q5, usaspending q6, usaspending q8, usaspending q9, yelp q2, yelp q3, yelp q4, yelp q7

Probes executed: {'limit': 208, 'filter_values': 414, 'py_extract': 189, 'sampled': 43, 'join_keys': 112, 'impact': 21, 'py_join_keys': 20, 'py_filter_values': 87, 'date_parse': 104, 'py_date_parse': 13}. Defects dropped because repairing them changed nothing: {'date_parse': 2}. Skipped: {'not a SELECT': 90, 'no database for these tables': 204, 'py: join tables not located': 93, 'parse: ParseError': 11, 'too many distinct values': 11, 'timed out': 39, 'py: timed out': 16, 'impact: CatalogException': 1, 'py: column not located': 115, 'OperationalError': 7, 'py: key expression not interpreted': 8, 'py: too many distinct dates to emulate': 3, 'parse: TokenError': 1, 'py: column in several tables': 1, 'BinderException': 1, 'impact: timed out': 2, 'slow table': 68, 'impact: slow table': 2, 'impact: OperationalError': 1, 'py: pattern too slow': 1, 'py: pattern does not compile': 1, 'InvalidInputException': 1}.

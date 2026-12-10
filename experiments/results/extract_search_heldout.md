# Generic extraction profile: development re-run and held-out datasets

## Verdict (written after the runs; the numbers are in the tables below)

- **Development, generic version: 6/6 still pass** (DEPS q1/q2, krama q4/q6, yelp q4/q7). Nothing was lost, but this is not
  evidence of generalization: the FROZEN parameters were fixed on these datasets. The krama-specific steps are now generic and
  found their inputs without being told: the (count, rate) records link by name (rate 0.905, after dropping boilerplate words)
  to the population table inside an HTML blob and are cross-validated on its numeric columns. The level-threshold labeller
  picked the grouping enterococci|coli x fresh|marine by itself; the learned E. coli threshold is 228.2, against the 235 of
  the question-specific version.
- **Held-out, frozen version (extraction code and parameters fixed before the run; two crash fixes during the run, no
  parameter changes):** 7 held-out questions depend on a column the profile parses (GITHUB_REPOS q1-q4, bookreview q1/q3,
  googlelocal q4).
  - 4 pass with the first question code: GITHUB q3/q4, bookreview q3, googlelocal q4.
  - GITHUB q1/q2 failed with the first question code. They pass after the question code joins contents to the files table,
    as q2 says. The extraction programs did not change. This fix was made after seeing the validator, so these are not
    blind passes.
  - bookreview q1 is **lost**. The frozen version rejected the publication-date field of `details`: decimals such as '5.39 x
    0.71' were counted as unread date tokens (189/680 read). That is a bug in the acceptance metric. Used post hoc, the
    rejected field's program gives 2020s (PASS), but that is not counted.
- **What transferred:** anchor discovery and joint template search, keyed name/value lists, polar flags, quantity units, and
  mixed-format date fields. All found the right fields on GITHUB_REPOS (language bytes, copies, binary) and the right
  mixed-format date columns on googlelocal and stockindex.
- **What did not transfer:**
  - Acceptance lets wrong fields through: numbers inside identifiers ('uuid 61' from '61feee94-...' in PANCANCER), comma
    runs of names accepted as label lists (crmarenapro, usaspending, krama MSA names), and level labels on an ID column
    (crmarenapro Product2).
  - Nothing was parsed in civic_unstructured: its 19 agenda documents are below the 20-row minimum and contain no tables.
  - The ratio-record and level-label steps never fired on a held-out dataset, so they remain tested only on krama.
- **The held-out questions labelled E1/E2/E5 in the failure review could not be tested.** music_brainz q1 is fuzzy entity
  resolution, not extraction. PATENTS data is not downloaded (git-lfs pointer, 5.4 GB db missing).
- **Overall:** partial generalization. The extraction programs generalize to new phrasings and formats. The field
  acceptance rules do not, and they need a stronger check of what counts as a number or a label.

One dataset-agnostic profile (`dabcheck/extractprofile.py`, parameters in `FROZEN`, fixed on the development datasets before any held-out dataset was profiled) derives columns from every text column worth parsing. Question code only picks a derived field by the question's own words and applies its program to all rows; answers are checked with validate.py.

## Questions answered with the generic fields

| split | dataset | question | answer | validator | note |
|---|---|---|---|---|---|
| dev | DEPS_DEV_V1 | q1 | @dmrvos/infrajs>0.0.5>typescript 2.6.2 (94931 stars) @dmrvos/infrajs>0.0.6>typescript 2.6.2 (94931 stars) @dylanvann/svelte 3.25.4 (73499 st | PASS |  |
| dev | DEPS_DEV_V1 | q2 | mui-org/material-ui 0.1.381 30522 moment/moment 2.20.1 7201 semantic-org/semantic-ui 2.2.11 4955 react-native-elements/react-native-elements | PASS |  |
| dev | krama | q4 | 319655 | PASS |  |
| dev | krama | q6 | 3.88 | PASS |  |
| dev | yelp | q4 | Restaurants, 3.6337 | PASS |  |
| dev | yelp | q7 | Restaurants, Food, American (New), Shopping, Breakfast & Brunch | PASS |  |
| held-out | GITHUB_REPOS | q1_first_version_contents_only | 16/131 = 0.1221 | FAIL: No value in LLM output rounds to 0.33 |  |
| held-out | GITHUB_REPOS | q1 | 1/3 = 0.3333 | PASS |  |
| held-out | GITHUB_REPOS | q2_first_version_contents_only | uacaps/PageMenu (Demos/Demo 4/PageMenuDemoTabbar/PageMenuDemoTabbar/ContactTableViewCell.swift, copied 38 times) | FAIL: No fuzzy match found for 'swiftandroid/swift' within 3-character distance |  |
| held-out | GITHUB_REPOS | q2 | SwiftAndroid/swift (validation-test/compiler_crashers_fixed/27485-swift-bracestmt-create.swift, copied 23 times) | PASS |  |
| held-out | GITHUB_REPOS | q3 | 1077 | PASS |  |
| held-out | GITHUB_REPOS | q4 | apple/swift 1051 twbs/bootstrap 340 Microsoft/vscode 190 facebook/react 178 tensorflow/tensorflow 156 | PASS |  |
| held-out | bookreview | q1_post_hoc_with_rejected_field | 2020s | PASS |  |
| held-out | bookreview | q1 | - | - | lost: no publication date derived from details |
| held-out | bookreview | q3 | Monstrous Stories #4: The Day the Mice Stood Still The Old Man and the Pirate Princess Egypt (Enchantment of the World) Clark the Shark: Too | PASS |  |
| held-out | bookreview | q2 | - | - | not attempted: needs the book language ("written in English"), which no generic field derives |
| held-out | googlelocal | q4 | Encino Dermatology & Laser: Alex Khadavi MD, 19 The Boochyard @ Local Roots, 17 Aurora Massage, 14 | PASS |  |
| held-out | googlelocal | q1-q3 | - | - | not attempted: need location / business type read from description semantics or the hours JSON, not a derived field |

## Fields per dataset

| split | dataset | columns by kind | accepted derived fields | rejected | notes |
|---|---|---|---|---|---|
| dev | DEPS_DEV_V1 | {'key': 11, 'json': 8, 'few': 6, 'prose': 2} | project_info.Project_Information: numeric(fork); project_info.Project_Information: numeric(star); project_info.Project_Information: numeric(open) | Project_Information: numeric(time) |  |
| dev | krama | {'few': 15, 'key': 135, 'prose': 10, 'date': 9, 'name': 18, 'json': 1, 'quantity': 2, 'document': 1} | 3 x Timestamp: date; 2 x Date: date; 1 x Comments: labels; 1 x DateCurrent: date | Comments: numeric(censu); file_description: ratio_records; Report Summary: numeric(report); description: numeric(expres) |  |
| dev | yelp | {'key': 9, 'name': 2, 'few': 11, 'json': 2, 'prose': 4, 'date': 3} | business.description: labels; checkin.date: embedded_date; review.date: date; tip.date: date; user.yelping_since: date | text: numeric(minute) |  |
| dev | cve | {'name': 15, 'date': 4, 'key': 9, 'few': 1, 'prose': 3, 'json': 2} | cves.published: date; cves.last_modified: date; kev_entries.date_added: date; kev_entries.due_date: date | required_action: numeric(bod); required_action: numeric(guidance) |  |
| dev | usaspending | {'key': 11, 'name': 9, 'prose': 3, 'date': 2, 'few': 2, 'json': 1} | contracts.start_date: date; contracts.end_date: date; contract_amounts.amount_text: labels | - |  |
| held-out | GITHUB_REPOS | {'key': 29, 'prose': 12, 'few': 7, 'json': 5, 'document': 1, 'name': 8} | languages.language_description: keyed_numeric(byte); contents.repo_data_description: numeric(time); contents.repo_data_description: numeric(byte); contents.repo_data_description: flag; content#table[layer at (0 \| 0) size 480x.0) size 480x360: numeric(size); content#table[layer at (0 \| 0) size 480x.0) size 480x360: numeric(width) | message: numeric(caca); repo_data_description: numeric(mode); repo_data_description: numeric(appea); repo_data_description: numeric(code); repo_data_description: numeric(appear); repo_data_description: numeric(duplicat); repo_data_description: numeric(copi); Section: embedded_date; Description: flag; layer at (0: numeric(run); layer at (0: numeric(chunk); 0) size 480x360: numeric(chunk); 0) size 480x360: numeric(contain); 0) size 480x360: numeric(endoffset); 0) size 480x360: numeric(startoffset) |  |
| held-out | PANCANCER_ATLAS | {'prose': 5, 'few': 15, 'name': 32, 'key': 55, 'json': 9, 'quantity': 2, 'other': 1} | clinical_info.Patient_description: numeric(uuid); clinical_info.Patient_description: numeric(case); clinical_info.Patient_description: numeric(entry); clinical_info.Patient_description: labels; clinical_info.ethnicity: flag | system_version: quantity |  |
| held-out | PATENTS | {} | - | - | publication_database: query_dataset/patent_publication.db missing or a placeholder (0 bytes); CPCDefinition_database: query_dataset/patent_CPCDefinition.sql missing or a placeholder (134 bytes) |
| held-out | agnews | {'few': 4, 'prose': 2, 'name': 2, 'date': 1} | article_metadata.publication_date: date | - |  |
| held-out | bookreview | {'prose': 5, 'json': 4, 'few': 5, 'key': 2, 'other': 1, 'date': 1} | books_info.subtitle: embedded_date; books_info.details: keyed_numeric(number); books_info.details: numeric(page); books_info.details: numeric(weigh); books_info.details: numeric(isbn); review.review_time: date | details: embedded_date; details: numeric(inch); details: numeric(ounce); details: numeric(pound); details: numeric(span); details: flag |  |
| held-out | civic_unstructured | {'few': 3, 'key': 2, 'name': 1, 'date': 1} | Funding.grant_time: date | - |  |
| held-out | crmarenapro | {'key': 112, 'name': 12, 'prose': 16, 'few': 22, 'date': 19, 'document': 1, 'json': 3} | 6 x CreatedDate: date; 3 x Description: labels; 1 x StartDate: date; 1 x CustomerSignedDate: date | - |  |
| held-out | googlelocal | {'name': 3, 'key': 2, 'prose': 2, 'few': 2, 'json': 2, 'date': 1} | review.time: date | description: numeric(offer); description: numeric(specializ) |  |
| held-out | imdb | {'key': 32, 'name': 13, 'few': 60, 'quantity': 1, 'json': 1, 'prose': 1} | - | - |  |
| held-out | music_brainz_20k | {'few': 6, 'key': 3, 'prose': 1, 'name': 5} | - | - |  |
| held-out | stockindex | {'few': 8, 'key': 1, 'date': 1} | index_trade.Date: date | - |  |
| held-out | stockmarket | {'key': 7, 'prose': 2, 'few': 16522, 'date': 2750} | 2750 x Date: date | - |  |

## Development datasets in detail

### DEPS_DEV_V1

- ACCEPTED `project_database.project_info.Project_Information` numeric anchor=fork: `[comma] N fork(s) \| fork(s) count of N \| forked N`; {"mention_rows": 770, "covered": 770, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `project_database.project_info.Project_Information` numeric anchor=star: `[comma] N star(s) \| star(s) count of N \| starred by N`; {"mention_rows": 770, "covered": 770, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `project_database.project_info.Project_Information` numeric anchor=open: `[comma] N open(s) \| open(s) issues count of N`; {"mention_rows": 770, "covered": 770, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `project_database.project_info.Project_Information` numeric anchor=time: `[comma] `; {"mention_rows": 70, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- link mention: `project_database.project_info.Project_Information` -> `project_database.project_packageversion.ProjectName` (rate 0.9974)

```
{
 "fields": {
  "star": "[comma] N star(s) | star(s) count of N | starred by N",
  "fork": "[comma] N fork(s) | fork(s) count of N | forked N",
  "name_link": {
   "kind": "mention",
   "from": "project_database.project_info.Project_Information",
   "to": "project_database.project_packageversion.ProjectName",
   "rate": 0.9974,
   "exactly_one": 768,
   "several": 0
  }
 },
 "q1": {
  "answer": "@dmrvos/infrajs>0.0.5>typescript 2.6.2 (94931 stars)\n@dmrvos/infrajs>0.0.6>typescript 2.6.2 (94931 stars)\n@dylanvann/svelte 3.25.4 (73499 stars)\n@dumc11/tailwindcss 0.4.0 (73464 stars)\n@dollarshaveclub/cli>1.0.0>lodash 4.17.4 (57779 stars)",
  "validator": {
   "passed": true,
   "message": "All 4 above-cutoff packages validated; fifth place satisfied by 1 package(s) from the 95-way tie at 57779 stars."
  }
 },
 "q2": {
  "answer": "mui-org/material-ui 0.1.381 30522\nmoment/moment 2.20.1 7201\nsemantic-org/semantic-ui 2.2.11 4955\nreact-native-elements/react-native-elements 0.0.2 4623\nsveltejs/svelte 3.25.2 4091",
  "validator": {
   "passed": true,
   "message": "All project names found."
  }
 }
}
```

### krama

- rejected `geo_database.gacc_2025.Comments` numeric anchor=censu: `[digits] N censu(s)`; {"mention_rows": 118, "covered": 118, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `geo_database.gacc_2025.Comments` labels: `segment=runs1, vocabulary pass=none (20 labels)`; {"coverage": 1.0, "recurrence": 0.9952, "label_like": 0.992, "labels_per_row": 5.2, "distinct_labels": 24, "score": 2.9872, "non_label_samples": ["UT", "CO", "Mcinnis  MOU", "CO- Mcinnis  MOU"]}
- ACCEPTED `geo_database.gacc_2025.DateCurrent` date: `9999-99-99T99:99:99 -> Ymd`; {"values": 120, "read": 120, "year_ambiguous": 0}
- ACCEPTED `geo_database.usa_adm2.adm0_id` date: `99999999 -> Ymd`; {"values": 3142, "read": 3142, "year_ambiguous": 0}
- ACCEPTED `geo_database.usa_adm2.src_date` date: `9999-99-99 -> Ydm`; {"values": 3142, "read": 3142, "year_ambiguous": 0}
- ACCEPTED `geo_database.usa_adm2.src_update` date: `9999-99-99 -> Ymd`; {"values": 3142, "read": 3142, "year_ambiguous": 0}
- ACCEPTED `geo_database.usa_adm2.src_name` labels: `segment=tail, vocabulary pass=none (2 labels)`; {"coverage": 1.0, "recurrence": 1.0, "label_like": 1.0, "labels_per_row": 2.0, "distinct_labels": 2, "score": 3.0, "non_label_samples": []}
- ACCEPTED `geo_database.usa_adm2.adm_description` labels: `segment=runs2, vocabulary pass=cs (271 labels)`; {"coverage": 0.999, "recurrence": 0.872, "label_like": 1.0, "labels_per_row": 2.12, "distinct_labels": 1125, "score": 2.871, "non_label_samples": []}
- ACCEPTED `geo_database.beach_water_temperature.sample_date` date: `99/99/9999 -> dmY/mdY; M 99, 9999 -> month-name; 9999-99-99 -> Ymd; 99 M 9999 -> month-name; 9999/99/99 -> Ymd; 99-99-9999 -> dmY`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `geo_database.beach_water_temperature.water_temp` quantity: `reference unit '°C'; 'K': x-273.15; 'degrees Fahrenheit': (x-32)*5/9; 'C': x; 'F': (x-32)*5/9; '°C': x; 'degrees Celsius': x; 'celsius': x; '°F': (x-32)*5/9`; {"rows": 4000, "matched": 4000, "units": {"K": {"values": 411, "conversion": "x-273.15", "distance": 0.13}, "degrees Fahrenheit": {"values": 450, "conversion": "(x-32)*5/9", "distance": 0.065}, "C": {"values": 431, "conversion": "x", "distance": 0.113}, "F": {"values": 463, "conversion": "(x-32)*5/9", "distance": 0.083}, "\u00b0C": {"values": 872, "conversion": "x", "distance": 0.0}, "degrees Cels
- ACCEPTED `geo_database.beach_water_temperature.air_temp` quantity: `reference unit '°C'; 'degrees Celsius': x; 'F': (x-32)*5/9; '°C': x; 'K': x-273.15; 'celsius': x; '°F': (x-32)*5/9; 'degrees Fahrenheit': (x-32)*5/9; 'C': x`; {"rows": 4000, "matched": 4000, "units": {"degrees Celsius": {"values": 445, "conversion": "x", "distance": 0.088}, "F": {"values": 430, "conversion": "(x-32)*5/9", "distance": 0.077}, "\u00b0C": {"values": 900, "conversion": "x", "distance": 0.0}, "K": {"values": 443, "conversion": "x-273.15", "distance": 0.062}, "celsius": {"values": 419, "conversion": "x", "distance": 0.085}, "\u00b0F": {"value
- rejected `domain_assets.files.file_description` ratio_records: `grammar digits, constants [2, 3, 201, 235942], 2 (count, rate) pairs per row`; {"rows_paired": 74, "rows": 96}
  - cross-source: {"stats": {"unpaired": 22, "undecided": 74, "phrasings": 52, "phrasings_with_rule": 0}, "link": null, "multiplier": 235942, "linked_numeric_columns": []}
- ACCEPTED `domain_docs.files.content#table[Date \| 1-Day Rain \| 2-Day Rain \| 3-Day Rain \| Tag \| Enteroco].Date` date: `M 99, 9999 -> month-name; M 9, 9999 -> month-name`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `domain_docs.files.content#table[Date \| 1-Day Rain \| 2-Day Rain \| 3-Day Rain \| Tag \| Enteroco].Date` date: `M 99, 9999 -> month-name; M 9, 9999 -> month-name`; {"values": 2740, "read": 2740, "year_ambiguous": 0}
- ACCEPTED `domain_docs.files.content#table[Timestamp \| xrsa_flux \| xrsa_flux_observed \| xrsa_flux_elect].Timestamp` date: `9999-99-99 99:99:99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `domain_docs.files.content#table[Timestamp \| YEAR \| DOY \| Bartels_rotation_number \| ID_for_IM].Timestamp` date: `9999-99-99 99:99:99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `domain_docs.files.content#table[Timestamp \| Orbit Mean Density (kg/m^3)].Timestamp` date: `9999-99-99 99:99:99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Metropolitan Area` labels: `segment=runs1, vocabulary pass=none (501 labels)`; {"coverage": 1.0, "recurrence": 1.0, "label_like": 1.0, "labels_per_row": 2.02, "distinct_labels": 501, "score": 3.0, "non_label_samples": []}
- ACCEPTED `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Report Summary` embedded_date: `M99, 9999 -> month-name; 9999/9999 -> mdY/dmY; 999999/99 -> Ymd; 99999999 -> Ymd; 99M-9999 -> month-name; 9999-9999 -> Ymd`; {"rows_with_date_token": 4000, "tokens": 4254, "tokens_read": 4000, "rows_with_exactly_one_date": 4000, "rows": 4000, "year_ambiguous": 0}
- rejected `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Report Summary` numeric anchor=report: `[comma_space_dec] N report(s) \| N identity theft report(s) \| report(s) counts of N \| report(s) date N \| N underlying report(s) \| report(s) totals of N \| N total report(s)`; {"mention_rows": 2525, "covered": 2082, "coverage": 0.8245544554455445, "multi_value_rows": 108, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Report Summary` numeric anchor=resident: `[comma_space_dec] N resident(s)`; {"mention_rows": 694, "covered": 468, "coverage": 0.6743515850144092, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Report Summary` numeric anchor=fil: `[comma_space_dec] N filed \| N complaints were filed`; {"mention_rows": 474, "covered": 369, "coverage": 0.7784810126582279, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Report Summary` numeric anchor=saw: `[comma_space_dec] saw(s) N`; {"mention_rows": 257, "covered": 257, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Report Summary` labels: `segment=runs1, vocabulary pass=ci (886 labels)`; {"coverage": 1.0, "recurrence": 0.9588, "label_like": 1.0, "labels_per_row": 5.73, "distinct_labels": 1831, "score": 2.9587, "non_label_samples": ["Residents of Hilton Head Island-Bluffton-Port Royal"]}
- ACCEPTED `domain_docs.files.content#table[Metropolitan Area \| Report Summary].Report Summary` ratio_records: `grammar comma_space_dec, constants [100000], 2 (count, rate) pairs per row`; {"rows_paired": 4000, "rows": 4000}
  - cross-source: {"stats": {"P_only": 600, "A_and_P": 3422, "A_P_agree": 3422, "phrasings": 33, "phrasings_with_rule": 33}, "link": {"kind": "name", "from": "domain_docs.files.content#table[Metropolitan Area \| Report Summary].Metropolitan Area", "to": "domain_assets.files.content#html0.Metropolitan statistical area", "rate": 0.9052}, "multiplier": 100000, "linked_numeric_columns": ["2024estimate", "2020census"]}
- ACCEPTED `domain_docs.files.content#table[Community Code \| County Code \| Location \| Result].Location` embedded_date: `99 M 9999 99:99:99 -> month-name; 99999999999999 -> Ymd; M 99, 9999 99:99:99 -> month-name; 99999999T999999 -> Ymd; 99999999 99-99-99 -> Ymd; 9999-99-99 99:99:99 -> Ymd; 99-99-99 99-99-99 -> ymd; 999999999999 -> ymd`; {"rows_with_date_token": 4000, "tokens": 4000, "tokens_read": 4000, "rows_with_exactly_one_date": 4000, "rows": 4000, "year_ambiguous": 0}
- ACCEPTED `domain_docs.files.content#table[Community Code \| County Code \| Location \| Result].Location` labels: `segment=runs2-noloc, vocabulary pass=ci (258 labels)`; {"coverage": 1.0, "recurrence": 0.96, "label_like": 0.9999, "labels_per_row": 3.06, "distinct_labels": 748, "score": 2.9599, "non_label_samples": ["FAIR ACRES COUNTRY DAY SCHOOL (Fresh)"]}
- ACCEPTED `domain_docs.files.content#table[Community Code \| County Code \| Location \| Result].Result` flag: `'quality' -> True, 'non-/not /no quality' -> False`; {"flag": "quality", "true_rows": 2034, "false_rows": 484, "conflict_rows": 0, "rows": 4000}
- ACCEPTED `domain_docs.files.content#table[Community Code \| County Code \| Location \| Result].Result` level_labels: `32 wordings -> high/low; grouping ['enterococci\|coli', 'fresh\|marine']`; {"grouping": ["enterococci\|coli", "fresh\|marine"], "rows": 4000, "wrong_side": 1, "thresholds": {"enterococci/marine": {"threshold": 104.0, "next_level": 108.0, "wrong": 0}, "coli/fresh": {"threshold": 228.2, "next_level": 236.0, "wrong": 1}, "enterococci/fresh": {"threshold": 60.0, "next_level": 63.0, "wrong": 0}}}
- ACCEPTED `domain_docs.files.content#table[description \| group_id].description` numeric anchor=show: `[digits] N showed`; {"mention_rows": 86, "covered": 86, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `domain_docs.files.content#table[description \| group_id].description` numeric anchor=expres: `[digits] `; {"mention_rows": 0, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `domain_docs.files.content#table[description \| group_id].description` labels: `segment=tail, vocabulary pass=ci (151 labels)`; {"coverage": 1.0, "recurrence": 0.8295, "label_like": 0.9222, "labels_per_row": 40.38, "distinct_labels": 2621, "score": 2.7518, "non_label_samples": ["ps-0001", "ks-0203", "s3408", "s2308", "ks530", "s_02947", "ls-0389", "AS"]}
- link name: `domain_docs.files.content#table[Metropolitan Area | Report Summary].Metropolitan Area` -> `domain_assets.files.content#html0.Metropolitan statistical area` (rate 0.9052)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_assets.files.content#html0.%change` (rate 0.5225)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[start_year | region_ind | incident_number | avrh_mean | wind].start_day_of_year` (rate 0.6742)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[start_year | region_ind | incident_number | avrh_mean | wind].control_day_of_year` (rate 0.7135)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[start_year | region_ind | incident_number | avrh_mean | wind].hec` (rate 0.7163)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].DOY` (rate 0.7219)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].Lat_Angle_of_B_GSE` (rate 0.7219)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].Long_Angle_of_B_GSE` (rate 0.5534)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].SW_Proton_Density_N_cm3` (rate 0.5421)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].Flow_pressure` (rate 0.8624)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].E_electric_field` (rate 0.8792)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].Plasma_Beta` (rate 0.9045)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].Alfen_mach_number` (rate 0.5028)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].AE_index_nT` (rate 0.7219)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].AL_index_nT` (rate 0.7163)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].AU_index_nT` (rate 0.6236)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].Proton_flux_>10_Mev` (rate 0.6573)
- link name: `domain_docs.files.content#table[description | group_id].group_id` -> `domain_docs.files.content#table[Timestamp | YEAR | DOY | Bartels_rotation_number | ID_for_IM].Proton_flux_>30_Mev` (rate 0.6067)

```
{
 "q4": {
  "records": "grammar comma_space_dec, constants [100000], 2 (count, rate) pairs per row",
  "crossval": {
   "stats": {
    "P_only": 600,
    "A_and_P": 3422,
    "A_P_agree": 3422,
    "phrasings": 33,
    "phrasings_with_rule": 33
   },
   "link": {
    "kind": "name",
    "from": "domain_docs.files.content#table[Metropolitan Area | Report Summary].Metropolitan Area",
    "to": "domain_assets.files.content#html0.Metropolitan statistical area",
    "rate": 0.9052
   },
   "multiplier": 100000,
   "linked_numeric_columns": [
    "2024estimate",
    "2020census"
   ]
  },
  "role_check": "4022/4022",
  "msa": "Miami-Fort Lauderdale-West Palm Beach, FL Metropolitan Statistical Area",
  "rate": 903,
  "answer": "319655",
  "validator": {
   "passed": true,
   "message": "Found expected value: 319655"
  }
 },
 "q6_fields": {
  "sample_date": "99/99/9999 -> dmY/mdY; M 99, 9999 -> month-name; 9999-99-99 -> Ymd; 99 M 9999 -> month-name; 9999/99/99 -> Ymd; 99-99-9999 -> dmY",
  "water_temp": "reference unit '\u00b0C'; 'K': x-273.15; 'degrees Fahrenheit': (x-32)*5/9; 'C': x; 'F': (x-32)*5/9; '\u00b0C': x; 'degrees Celsius': x; 'celsius': x; '\u00b0F': (x-32)*5/9",
  "Location dates": "99 M 9999 99:99:99 -> month-name; 99999999999999 -> Ymd; M 99, 9999 99:99:99 -> month-name; 99999999T999999 -> Ymd; 99999999 99-99-99 -> Ymd; 9999-99-99 99:99:99 -> Ymd; 99-99-99 99-99-99 -> ymd; 999999999999 -> ymd",
  "Result levels": {
   "grouping": [
    "enterococci|coli",
    "fresh|marine"
   ],
   "rows": 4000,
   "wrong_side": 1,
   "thresholds": {
    "enterococci/marine": {
     "threshold": 104.0,
     "next_level": 108.0,
     "wrong": 0
    },
    "coli/fresh": {
     "threshold": 228.2,
     "next_level": 236.0,
     "wrong": 1
    },
    "enterococci/fresh": {
     "threshold": 60.0,
     "next_level": 63.0,
     "wrong": 0
    }
   }
  }
 },
 "q6": {
  "coldest_beach": "Ocean @ Squibnocket Beach",
  "samples": 103,
  "high_level_samples": 4,
  "undated": 0,
  "answer": "3.88",
  "validator": {
   "passed": true,
   "message": "Found expected value: 3.88"
  }
 }
}
```

### yelp

- ACCEPTED `businessinfo_database.business.description` labels: `segment=runs2-noloc, vocabulary pass=ci (71 labels)`; {"coverage": 0.99, "recurrence": 0.75, "label_like": 1.0, "labels_per_row": 4.44, "distinct_labels": 182, "score": 2.74, "non_label_samples": []}
- ACCEPTED `businessinfo_database.checkin.date` embedded_date: `9999-99-99 99:99:99 -> Ymd`; {"rows_with_date_token": 60, "tokens": 860, "tokens_read": 860, "rows_with_exactly_one_date": 4, "rows": 90, "year_ambiguous": 0}
- rejected `user_database.review.text` numeric anchor=minute: `[digits] N minute(s) \| N plus minute(s)`; {"mention_rows": 176, "covered": 129, "coverage": 0.7329545454545454, "multi_value_rows": 26, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `user_database.review.date` date: `M 99, 9999 -> month-name; 9999-99-99 99:99:99 -> Ymd; 99 M 9999 -> month-name`; {"values": 2000, "read": 2000, "year_ambiguous": 0}
- ACCEPTED `user_database.tip.date` date: `99 M 9999 -> month-name; 9999-99-99 99:99:99 -> Ymd; M 99, 9999 -> month-name`; {"values": 784, "read": 784, "year_ambiguous": 0}
- ACCEPTED `user_database.user.yelping_since` date: `9999-99-99 99:99:99 -> Ymd; M 99, 9999 -> month-name; 99 M 9999 -> month-name`; {"values": 1999, "read": 1999, "year_ambiguous": 0}

```
{
 "fields": {
  "labels": "segment=runs2-noloc, vocabulary pass=ci (71 labels)",
  "review.date": "M 99, 9999 -> month-name; 9999-99-99 99:99:99 -> Ymd; 99 M 9999 -> month-name",
  "user.yelping_since": "9999-99-99 99:99:99 -> Ymd; M 99, 9999 -> month-name; 99 M 9999 -> month-name"
 },
 "q4": {
  "answer": "Restaurants, 3.6337",
  "validator": {
   "passed": true,
   "message": "Found: Restaurant, 3.63"
  }
 },
 "q7": {
  "answer": "Restaurants, Food, American (New), Shopping, Breakfast & Brunch",
  "top7": [
   [
    "Restaurants",
    58
   ],
   [
    "Food",
    38
   ],
   [
    "American (New)",
    24
   ],
   [
    "Shopping",
    20
   ],
   [
    "Breakfast & Brunch",
    19
   ],
   [
    "Automotive",
    17
   ],
   [
    "Local Services",
    17
   ]
  ],
  "validator": {
   "passed": true,
   "message": "All categories are present."
  }
 }
}
```

### cve

- ACCEPTED `vulns_db.cves.published` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `vulns_db.cves.last_modified` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `kev_db.kev_entries.date_added` date: `9999-99-99 -> Ymd`; {"values": 1583, "read": 1583, "year_ambiguous": 0}
- rejected `kev_db.kev_entries.required_action` numeric anchor=bod: `[digits] bod(s) N`; {"mention_rows": 308, "covered": 308, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `kev_db.kev_entries.required_action` numeric anchor=guidance: `[digits] N guidance(s)`; {"mention_rows": 308, "covered": 306, "coverage": 0.9935064935064936, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `kev_db.kev_entries.due_date` date: `9999-99-99 -> Ymd`; {"values": 1583, "read": 1583, "year_ambiguous": 0}
- link mention: `kev_db.kev_entries.vulnerability_name` -> `cpe_db.vendor_aliases.canonical_vendor` (rate 0.7429)
- link mention: `kev_db.kev_entries.short_description` -> `cpe_db.vendor_aliases.canonical_vendor` (rate 0.6374)

### usaspending

- ACCEPTED `contracts_db.contracts.start_date` date: `9999-99-99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `contracts_db.contracts.end_date` date: `9999-99-99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `contracts_db.contract_amounts.amount_text` labels: `segment=runs1, vocabulary pass=ci (451 labels)`; {"coverage": 0.9635, "recurrence": 0.9446, "label_like": 0.9934, "labels_per_row": 7.84, "distinct_labels": 2202, "score": 2.9015, "non_label_samples": ["AT", "IT", "BIAGI CHANCE CUMMINS LONDON TITZER INC's", "For OPTIMUM PROSTHETICS & ORTHOTICS LLC", "Great Lakes Dredge & Dock Co", "ADAMS MANAGEMENT AND CONSULTING GROUP LLC", "CO", "For SEMPER FIDELIS CONSTRUCTION & DEVELOPMENT LLC"]}

## Held-out datasets in detail

### GITHUB_REPOS

- ACCEPTED `metadata_database.languages.language_description` keyed_numeric anchor=byte: `[comma] NAME ( N byte(s) ), repeated`; {"mention_rows": 3559, "covered": 3206, "coverage": 0.9008148356279854, "pairs": 9026, "rows_with_unnamed_or_repeated_name": 356, "truncated_rows": 0, "name_recurrence": 0.9936, "names": 210}
- rejected `artifacts_database.commits.message` numeric anchor=caca: `[digits] `; {"mention_rows": 0, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `artifacts_database.contents.repo_data_description` numeric anchor=time: `[digits] N time(s)`; {"mention_rows": 4000, "covered": 4000, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `artifacts_database.contents.repo_data_description` numeric anchor=byte: `[digits] N byte(s) \| N-byte(s)`; {"mention_rows": 4000, "covered": 4000, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.repo_data_description` numeric anchor=mode: `[digits] mode(s) N \| mode(s) code N`; {"mention_rows": 4000, "covered": 4000, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.repo_data_description` numeric anchor=appea: `[digits] `; {"mention_rows": 701, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.repo_data_description` numeric anchor=code: `[digits] `; {"mention_rows": 701, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.repo_data_description` numeric anchor=appear: `[digits] `; {"mention_rows": 1400, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.repo_data_description` numeric anchor=duplicat: `[digits] `; {"mention_rows": 688, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.repo_data_description` numeric anchor=copi: `[digits] `; {"mention_rows": 655, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `artifacts_database.contents.repo_data_description` flag: `'binary' -> True, 'non-/not /no binary' -> False`; {"flag": "binary", "true_rows": 596, "false_rows": 3404, "conflict_rows": 0, "rows": 4000}
- rejected `artifacts_database.contents.content#html0~3.Section` embedded_date: ``; {"rows_with_date_token": 56, "tokens": 56, "tokens_read": 0, "rows_with_exactly_one_date": 0, "rows": 65, "year_ambiguous": 0}
- rejected `artifacts_database.contents.content#html0~4.Description` flag: `'call' -> True, 'non-/not /no call' -> False`; {"flag": "call", "true_rows": 0, "false_rows": 22, "conflict_rows": 5, "rows": 34}
- rejected `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].layer at (0` numeric anchor=run: `[digits] run(s) N`; {"mention_rows": 21, "covered": 21, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].layer at (0` numeric anchor=chunk: `[digits] chunk(s) N`; {"mention_rows": 21, "covered": 21, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].0) size 480x360` numeric anchor=size: `[digits] size(s) N`; {"mention_rows": 72, "covered": 72, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].0) size 480x360` numeric anchor=chunk: `[digits] N chunk(s)`; {"mention_rows": 23, "covered": 23, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].0) size 480x360` numeric anchor=contain: `[digits] `; {"mention_rows": 23, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].0) size 480x360` numeric anchor=endoffset: `[digits] N endoffset(s)`; {"mention_rows": 21, "covered": 21, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].0) size 480x360` numeric anchor=startoffset: `[digits] `; {"mention_rows": 21, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `artifacts_database.contents.content#table[layer at (0 \| 0) size 480x360].0) size 480x360` numeric anchor=width: `[digits] N width(s)`; {"mention_rows": 24, "covered": 21, "coverage": 0.875, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- link mention: `artifacts_database.contents.content#html0~4.Description` -> `artifacts_database.contents.content#html0~2.Name` (rate 0.9118)

```
{
 "fields": {
  "languages": "[comma] NAME ( N byte(s) ), repeated",
  "copies": "[digits] N time(s)",
  "binary": "'binary' -> True, 'non-/not /no binary' -> False"
 },
 "q1_first_version_contents_only": {
  "readmes": 131,
  "with_copyright": 16,
  "answer": "16/131 = 0.1221",
  "validator": {
   "passed": false,
   "message": "No value in LLM output rounds to 0.33"
  }
 },
 "q1": {
  "readmes": 3,
  "with_copyright": 1,
  "answer": "1/3 = 0.3333",
  "validator": {
   "passed": true,
   "message": "Found matching value: 0.3333 \u2192 ~0.33"
  }
 },
 "q2_first_version_contents_only": {
  "top3": [
   [
    38,
    "uacaps/PageMenu",
    "Demos/Demo 4/PageMenuDemoTabbar/PageMenuDemoTabbar/ContactTableViewCell.swift",
    "6f4cdb70f044b0486a24a07403600cb964a02672"
   ],
   [
    35,
    "kostiakoval/Mirror",
    "Pods/Nimble/Nimble/Expectation.swift",
    "a34c3d906831a12ffffa1b5d0fc30505126e9b69"
   ],
   [
    31,
    "apple/swift",
    "test/Driver/Dependencies/bindings-build-record.swift",
    "c4d6ced29fbff41f82c1e9ebd9d4e5fe0c4fd795"
   ]
  ],
  "answer": "uacaps/PageMenu (Demos/Demo 4/PageMenuDemoTabbar/PageMenuDemoTabbar/ContactTableViewCell.swift, copied 38 times)",
  "validator": {
   "passed": false,
   "message": "No fuzzy match found for 'swiftandroid/swift' within 3-character distance"
  }
 },
 "q2": {
  "top3": [
   [
    23,
    "SwiftAndroid/swift",
    "validation-test/compiler_crashers_fixed/27485-swift-bracestmt-create.swift",
    "71a17ce92451858f3eb01aa8082551e48bc5550d"
   ]
  ],
  "answer": "SwiftAndroid/swift (validation-test/compiler_crashers_fixed/27485-swift-bracestmt-create.swift, copied 23 times)",
  "validator": {
   "passed": true,
   "message": "Fuzzy matched: 'swiftandroid/swift (v' with distance 3"
  }
 },
 "q3": {
  "repos": 1130,
  "answer": "1077",
  "validator": {
   "passed": true,
   "message": "Found 1077 in LLM output."
  }
 },
 "q4": {
  "top": [
   [
    "apple/swift",
    1051
   ],
   [
    "twbs/bootstrap",
    340
   ],
   [
    "Microsoft/vscode",
    190
   ],
   [
    "facebook/react",
    178
   ],
   [
    "tensorflow/tensorflow",
    156
   ]
  ],
  "main_language": {
   "torvalds/linux": null,
   "apple/swift": "C++",
   "twbs/bootstrap": "JavaScript",
   "Microsoft/vscode": "TypeScript",
   "facebook/react": "JavaScript",
   "tensorflow/tensorflow": "C++"
  },
  "answer": "apple/swift 1051\ntwbs/bootstrap 340\nMicrosoft/vscode 190\nfacebook/react 178\ntensorflow/tensorflow 156",
  "validator": {
   "passed": true,
   "message": "All repo names matched with fuzzy tolerance."
  }
 }
}
```

### PANCANCER_ATLAS

- ACCEPTED `clinical_database.clinical_info.Patient_description` numeric anchor=uuid: `[digits] uuid(s) N`; {"mention_rows": 2509, "covered": 1600, "coverage": 0.6377042646472698, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `clinical_database.clinical_info.Patient_description` numeric anchor=case: `[digits] case(s) N \| N is a male case(s) \| N is a female case(s)`; {"mention_rows": 1000, "covered": 639, "coverage": 0.639, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `clinical_database.clinical_info.Patient_description` numeric anchor=entry: `[digits] entry(s) N`; {"mention_rows": 522, "covered": 312, "coverage": 0.5977011494252874, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `clinical_database.clinical_info.Patient_description` labels: `segment=runs2-noloc, vocabulary pass=cs (7 labels)`; {"coverage": 1.0, "recurrence": 0.8342, "label_like": 1.0, "labels_per_row": 2.1, "distinct_labels": 1401, "score": 2.8342, "non_label_samples": []}
- ACCEPTED `clinical_database.clinical_info.ethnicity` flag: `'hispanic' -> True, 'non-/not /no hispanic' -> False`; {"flag": "hispanic", "true_rows": 130, "false_rows": 2918, "conflict_rows": 0, "rows": 4000}
- rejected `clinical_database.clinical_info.system_version` quantity: `reference unit 'th'; 'th': x`; {"rows": 2944, "matched": 2374, "units": {"th": {"values": 2365, "conversion": "x", "distance": 0.0}, "nd": {"values": 3, "conversion": "x*2.54", "distance": 22.643}, "rd": {"values": 6, "conversion": "x/0.453592", "distance": 21.109}}}
- link mention: `clinical_database.clinical_info.Patient_description` -> `molecular_database.Mutation_Data.ParticipantBarcode` (rate 0.9185)

### PATENTS


### agnews

- ACCEPTED `metadata_database.article_metadata.publication_date` date: `9999-99-99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}

### bookreview

- ACCEPTED `books_database.books_info.subtitle` embedded_date: `M 9, 9999 -> month-name; M 99, 9999 -> month-name`; {"rows_with_date_token": 155, "tokens": 155, "tokens_read": 155, "rows_with_exactly_one_date": 155, "rows": 200, "year_ambiguous": 0}
- rejected `books_database.books_info.details` embedded_date: `M 9, 9999 -> month-name; M 99, 9999 -> month-name`; {"rows_with_date_token": 195, "tokens": 680, "tokens_read": 189, "rows_with_exactly_one_date": 189, "rows": 200, "year_ambiguous": 0}
- ACCEPTED `books_database.books_info.details` keyed_numeric anchor=number: `[digits] NAME ( N number(s) \| number(s) of N ), repeated`; {"mention_rows": 45, "covered": 40, "coverage": 0.8888888888888888, "pairs": 100, "rows_with_unnamed_or_repeated_name": 39, "truncated_rows": 0, "name_recurrence": 1.0, "names": 6}
- ACCEPTED `books_database.books_info.details` numeric anchor=page: `[comma_dec] N page(s)`; {"mention_rows": 174, "covered": 174, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `books_database.books_info.details` numeric anchor=weigh: `[comma_dec] weigh(s) N \| weighing N`; {"mention_rows": 159, "covered": 159, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `books_database.books_info.details` numeric anchor=isbn: `[comma_dec] N and an isbn(s) \| isbn(s) of N \| N and the isbn(s) \| isbn(s) number of N`; {"mention_rows": 172, "covered": 132, "coverage": 0.7674418604651163, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `books_database.books_info.details` numeric anchor=inch: `[comma_dec] N inch(s)`; {"mention_rows": 150, "covered": 7, "coverage": 0.04666666666666667, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `books_database.books_info.details` numeric anchor=ounce: `[comma_dec] ounce(s) and measures N`; {"mention_rows": 110, "covered": 7, "coverage": 0.06363636363636363, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `books_database.books_info.details` numeric anchor=pound: `[comma_dec] pound(s) and measures N`; {"mention_rows": 66, "covered": 3, "coverage": 0.045454545454545456, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `books_database.books_info.details` numeric anchor=span: `[comma_dec] `; {"mention_rows": 31, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `books_database.books_info.details` flag: `'available' -> True, 'non-/not /no available' -> False`; {"flag": "available", "true_rows": 105, "false_rows": 0, "conflict_rows": 7, "rows": 200}
- ACCEPTED `review_database.review.review_time` date: `9999-99-99 99:99:99 -> Ymd`; {"values": 1833, "read": 1833, "year_ambiguous": 0}
- link name: `books_database.books_info.book_id` -> `review_database.review.purchase_id` (rate 1.0)

```
{
 "fields": {
  "details dates": null,
  "review_time": "9999-99-99 99:99:99 -> Ymd"
 },
 "q1_post_hoc_with_rejected_field": {
  "per_decade": {
   "1980": [
    4.2083,
    11
   ],
   "1990": [
    3.8382,
    17
   ],
   "2000": [
    4.2737,
    46
   ],
   "2010": [
    4.6086,
    88
   ],
   "2020": [
    4.6636,
    21
   ]
  },
  "rated_books_without_date": 11,
  "answer": "2020s",
  "validator": {
   "passed": true,
   "message": "Ground truth found in LLM output."
  },
  "note": "post-hoc: field was rejected by the frozen version"
 },
 "q1": {
  "verdict": "lost: no publication date derived from details"
 },
 "q3": {
  "answer": "Monstrous Stories #4: The Day the Mice Stood Still\nThe Old Man and the Pirate Princess\nEgypt (Enchantment of the World)\nClark the Shark: Tooth Trouble, No. 1\nFavorite Thorton W. Burgess Stories: 6 Books\nBehind the Wheel (Choose Your Own Adventure #35)(Paperback/Revised)\nCheer Up, Ben Franklin! (Young Historians)\nThe Library Book\nBenny Goes To The Moon: The great new book from Top Children's entertainer Gerry Ogilvie (1)\nLunaLu the Llamacorn\nTrouble in the CTC!: The Terra Prime Adventures Book 2\nAround the World Mazes\nCleo Porter and the Body Electric\nPok\u00e9mon: Sun & Moon, Vol. 8 (8)",
  "validator": {
   "passed": true,
   "message": "All book titles found in LLM output."
  }
 },
 "q2": {
  "verdict": "not attempted: needs the book language (\"written in English\"), which no generic field derives"
 }
}
```

### civic_unstructured

- ACCEPTED `funding_database.Funding.grant_time` date: `9999-99-99 -> Ymd`; {"values": 746, "read": 746, "year_ambiguous": 0}

### crmarenapro

- ACCEPTED `core_crm.Account.Description` labels: `segment=runs1, vocabulary pass=ci (43 labels)`; {"coverage": 1.0, "recurrence": 0.7839, "label_like": 0.9901, "labels_per_row": 7.01, "distinct_labels": 198, "score": 2.774, "non_label_samples": ["AI", "IT"]}
- ACCEPTED `sales_pipeline.Contract.StartDate` date: `9999-99-99 -> Ymd`; {"values": 163, "read": 163, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Contract.CustomerSignedDate` date: `9999-99-99 -> Ymd`; {"values": 163, "read": 163, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Contract.CompanySignedDate` date: `9999-99-99 -> Ymd`; {"values": 163, "read": 163, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Contract.Description` numeric anchor=month: `[digits] N-month(s) \| N month(s)`; {"mention_rows": 15, "covered": 15, "coverage": 1.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `sales_pipeline.Contract.Description` labels: `segment=runs1, vocabulary pass=ci (84 labels)`; {"coverage": 1.0, "recurrence": 0.8966, "label_like": 0.9949, "labels_per_row": 7.18, "distinct_labels": 206, "score": 2.8915, "non_label_samples": ["AI"]}
- ACCEPTED `sales_pipeline.Lead.CreatedDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 1465, "read": 1465, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Lead.ConvertedDate` date: `9999-99-99 -> Ymd`; {"values": 885, "read": 885, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Opportunity.Description` labels: `segment=runs1, vocabulary pass=ci (572 labels)`; {"coverage": 1.0, "recurrence": 0.9808, "label_like": 0.9963, "labels_per_row": 15.29, "distinct_labels": 917, "score": 2.9771, "non_label_samples": ["IT", "AI", "Leveraging TechPulse Solution's AI-enhanced CircuitAI Innovator"]}
- ACCEPTED `sales_pipeline.Opportunity.CreatedDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 1170, "read": 1170, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Opportunity.CloseDate` date: `9999-99-99 -> Ymd`; {"values": 1170, "read": 1170, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Quote.CreatedDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 704, "read": 704, "year_ambiguous": 0}
- ACCEPTED `sales_pipeline.Quote.ExpirationDate` date: `9999-99-99 -> Ymd`; {"values": 704, "read": 704, "year_ambiguous": 0}
- ACCEPTED `support.Case.CreatedDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 153, "read": 153, "year_ambiguous": 0}
- ACCEPTED `support.Case.ClosedDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 75, "read": 75, "year_ambiguous": 0}
- ACCEPTED `support.CaseHistory__c.CreatedDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 393, "read": 393, "year_ambiguous": 0}
- ACCEPTED `support.EmailMessage.TextBody` labels: `segment=runs2, vocabulary pass=ci (369 labels)`; {"coverage": 0.9985, "recurrence": 0.9895, "label_like": 0.9986, "labels_per_row": 13.87, "distinct_labels": 959, "score": 2.9866, "non_label_samples": ["Andrei Popescu\nOperations Manager\nDataWave Analytics", "MedTech Advances\n\nTimestamp", "TechPulse Solutions\n\nTimestamp", "Pricing\n\nHi Chen", "TechPulse Solutions\n\nContact", "Finalization of Contract Terms\n\nHello Svetlana", "Insights\n\
- ACCEPTED `support.EmailMessage.MessageDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `support.LiveChatTranscript.EndTime` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 58, "read": 58, "year_ambiguous": 0}
- ACCEPTED `products_orders.Product2.External_ID__c` labels: `segment=tail, vocabulary pass=none (12 labels)`; {"coverage": 0.9804, "recurrence": 0.5984, "label_like": 1.0, "labels_per_row": 2.49, "distinct_labels": 63, "score": 2.5788, "non_label_samples": []}
- ACCEPTED `products_orders.Product2.External_ID__c` level_labels: `27 wordings -> high/low; grouping []`; {"grouping": [], "rows": 50, "wrong_side": 2, "thresholds": {"all": {"threshold": 47.0, "next_level": 48.0, "wrong": 2}}}
- ACCEPTED `products_orders.Order.EffectiveDate` date: `9999-99-99 -> Ymd`; {"values": 163, "read": 163, "year_ambiguous": 0}
- ACCEPTED `activities.Event.StartDateTime` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 54, "read": 54, "year_ambiguous": 0}
- ACCEPTED `activities.Task.ActivityDate` date: `9999-99-99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `activities.VoiceCallTranscript__c.CreatedDate` date: `9999-99-99T99:99:99.999 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- ACCEPTED `activities.VoiceCallTranscript__c.EndTime__c` date: `9999-99-99 -> Ymd`; {"values": 4000, "read": 4000, "year_ambiguous": 0}
- link mention: `sales_pipeline.Contract.Description` -> `core_crm.User.LastName` (rate 0.5521)
- link mention: `sales_pipeline.Opportunity.Description` -> `core_crm.User.FirstName` (rate 0.5)
- link mention: `sales_pipeline.Quote.Name` -> `sales_pipeline.Opportunity.StageName` (rate 0.5611)
- link mention: `sales_pipeline.Quote.Description` -> `sales_pipeline.Opportunity.StageName` (rate 0.7514)
- link mention: `support.EmailMessage.TextBody` -> `sales_pipeline.Lead.LastName` (rate 0.622)
- link name: `sales_pipeline.Contract.Id` -> `sales_pipeline.Opportunity.ContractID__c` (rate 1.0)
- link name: `sales_pipeline.Contract.AccountId` -> `core_crm.Account.Id` (rate 1.0)
- link name: `sales_pipeline.Contract.AccountId` -> `sales_pipeline.Lead.ConvertedAccountId` (rate 1.0)
- link name: `sales_pipeline.Contract.AccountId` -> `sales_pipeline.Opportunity.AccountId` (rate 1.0)

### googlelocal

- rejected `business_database.business_description.description` numeric anchor=offer: `[digits] N offer(s)`; {"mention_rows": 47, "covered": 19, "coverage": 0.40425531914893614, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- rejected `business_database.business_description.description` numeric anchor=specializ: `[digits] `; {"mention_rows": 25, "covered": 0, "coverage": 0.0, "multi_value_rows": 0, "truncated_rows": 0, "claimed_by_other_anchor_rows": 0, "agreeing_rows": 0}
- ACCEPTED `review_database.review.time` date: `9999-99-99 99:99:99 -> Ymd; 99 M 9999 -> month-name; M 99, 9999 -> month-name`; {"values": 2000, "read": 2000, "year_ambiguous": 0}

```
{
 "fields": {
  "review.time": "9999-99-99 99:99:99 -> Ymd; 99 M 9999 -> month-name; M 99, 9999 -> month-name"
 },
 "q4": {
  "answer": "Encino Dermatology & Laser: Alex Khadavi MD, 19\nThe Boochyard @ Local Roots, 17\nAurora Massage, 14",
  "validator": {
   "passed": true,
   "message": "All names and numbers matched."
  }
 },
 "q1-q3": {
  "verdict": "not attempted: need location / business type read from description semantics or the hours JSON, not a derived field"
 }
}
```

### imdb


### music_brainz_20k


### stockindex

- ACCEPTED `indextrade_database.index_trade.Date` date: `9999-99-99 99:99:99 -> Ymd; 99 M 9999 -> month-name; M 99, 9999 -> month-name`; {"values": 4000, "read": 4000, "year_ambiguous": 0}

### stockmarket

- 2750 x ACCEPTED date on column `Date`: `9999-99-99 -> Ymd`


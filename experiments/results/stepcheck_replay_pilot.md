# Card -> Check -> Warn: offline replay (stepcheck_replay_pilot)

162 finished runs of 54 questions; no agent was run. A warning counts when the monitor would have sent it during the run.

## rules

| Runs graded | Runs | With a conflict warning | With a fork notice | With an absence reminder | With any | Card fields (warnings) |
|---|---|---|---|---|---|---|
| wrong | 55 | 0 | 12 (22%), median at 25% of the run | 3 (6%), median at 100% of the run | 13 (24%), median at 25% of the run | date_field/fork 12, window/absent 3 |
| right | 107 | 6 (6%), median at 75% of the run | 12 (11%), median at 71% of the run | 6 (6%), median at 100% of the run | 20 (19%), median at 83% of the run | date_field/conflict 6, date_field/fork 12, window/absent 6 |

## rules+llm

| Runs graded | Runs | With a conflict warning | With a fork notice | With an absence reminder | With any | Card fields (warnings) |
|---|---|---|---|---|---|---|
| wrong | 55 | 2 (4%), median at 38% of the run | 19 (34%), median at 25% of the run | 2 (4%), median at 100% of the run | 21 (38%), median at 25% of the run | date_field/fork 13, population/fork 5, window/absent 2, window/conflict 2, window/fork 1 |
| right | 107 | 9 (8%), median at 42% of the run | 24 (22%), median at 67% of the run | 5 (5%), median at 100% of the run | 33 (31%), median at 71% of the run | aggregate/fork 2, date_field/conflict 6, date_field/fork 16, population/conflict 6, population/fork 8, rank/conflict 1, window/absent 5, window/fork 1 |

## Wrong runs by labelled failure category (rules)

| Category | Wrong runs | Conflict | Fork | Absent | Any | Any at or before the labelled root-cause turn |
|---|---|---|---|---|---|---|
| QUESTION_MISINTERPRETATION | 15 | 0 | 5 | 2 | 6 | 6 |
| WRONG_FILTER | 12 | 0 | 3 | 0 | 3 | 3 |
| TEXT_EXTRACTION | 9 | 0 | 0 | 0 | 0 | 0 |
| ANSWER_FORMAT | 4 | 0 | 0 | 0 | 0 | 0 |
| WRONG_JOIN_OTHER | 4 | 0 | 0 | 0 | 0 | 0 |
| WRONG_DATA_SOURCE | 3 | 0 | 0 | 0 | 0 | 0 |
| DOMAIN_KNOWLEDGE | 3 | 0 | 1 | 1 | 1 | 1 |
| DROPPED_ROWS | 2 | 0 | 1 | 0 | 1 | 1 |
| OTHER | 2 | 0 | 1 | 0 | 1 | 1 |
| EXECUTION_FAILURE | 1 | 0 | 1 | 0 | 1 | 1 |

## Wrong runs by labelled failure category (rules+llm)

| Category | Wrong runs | Conflict | Fork | Absent | Any | Any at or before the labelled root-cause turn |
|---|---|---|---|---|---|---|
| QUESTION_MISINTERPRETATION | 15 | 0 | 10 | 2 | 11 | 11 |
| WRONG_FILTER | 12 | 0 | 3 | 0 | 3 | 3 |
| TEXT_EXTRACTION | 9 | 1 | 0 | 0 | 1 | 1 |
| ANSWER_FORMAT | 4 | 0 | 1 | 0 | 1 | 1 |
| WRONG_JOIN_OTHER | 4 | 0 | 1 | 0 | 1 | 1 |
| WRONG_DATA_SOURCE | 3 | 0 | 0 | 0 | 0 | 0 |
| DOMAIN_KNOWLEDGE | 3 | 1 | 1 | 0 | 1 | 1 |
| DROPPED_ROWS | 2 | 0 | 1 | 0 | 1 | 1 |
| OTHER | 2 | 0 | 1 | 0 | 1 | 1 |
| EXECUTION_FAILURE | 1 | 0 | 1 | 0 | 1 | 1 |

## Per question (rules+llm)

| Question | Card: date field / window / as-of | Wrong runs warned | Right runs warned | Warnings (field/kind) |
|---|---|---|---|---|
| DEPS_DEV_V1 q1 | - / - / - | 0/2 | 0/1 | - |
| DEPS_DEV_V1 q2 | - / - / - | 0/3 | 0/0 | - |
| GITHUB_REPOS q1 | - / - / - | 3/3 | 0/0 | population/fork 3 |
| GITHUB_REPOS q2 | - / - / - | 0/0 | 0/3 | - |
| GITHUB_REPOS q3 | - / - / - | 0/1 | 0/2 | - |
| GITHUB_REPOS q4 | - / - / - | 0/0 | 0/3 | - |
| PANCANCER_ATLAS q1 | - / - / - | 0/3 | 0/0 | - |
| PANCANCER_ATLAS q2 | - / - / - | 0/0 | 0/3 | - |
| PANCANCER_ATLAS q3 | - / - / - | 0/0 | 0/3 | - |
| PATENTS q1 | - (fork) / - / - | 0/0 | 1/3 | population/conflict 1 |
| PATENTS q2 | publicationinfo.grant_date (fork) / 2019-07-01..2019-12-31 / - | 2/2 | 1/1 | date_field/fork 3, window/absent 2, window/conflict 1 |
| PATENTS q3 | - / - / - | 0/3 | 0/0 | - |
| agnews q1 | - / - / - | 0/0 | 1/3 | population/conflict 1 |
| agnews q2 | - / - / - | 0/1 | 0/2 | - |
| agnews q3 | article_metadata.publication_date / 2010-01-01..2020-12-31 / - | 0/3 | 0/0 | - |
| agnews q4 | article_metadata.publication_date / 2015-01-01..2015-12-31 / - | 0/0 | 0/3 | - |
| bookreview q1 | - / - / - | 0/0 | 1/3 | aggregate/fork 1 |
| bookreview q2 | - / - / - | 0/2 | 0/1 | - |
| bookreview q3 | review.review_time / 2020-01-01..None / - | 0/0 | 0/3 | - |
| crmarenapro q1 | VoiceCallTranscript__c.CreatedDate (fork) / - / - | 0/0 | 0/3 | - |
| crmarenapro q2 | - / - / - | 0/2 | 0/1 | - |
| crmarenapro q3 | - / - / - | 0/0 | 3/3 | population/fork 3 |
| crmarenapro q4 | Case.createddate (fork) / 2020-06-01..2021-04-10 rel. / - | 2/2 | 1/1 | window/absent 2, window/fork 1 |
| crmarenapro q5 | Case.createddate (fork) / 2022-08-16..2023-01-16 rel. / - | 0/0 | 3/3 | date_field/fork 3 |
| crmarenapro q6 | - / - / - | 0/0 | 0/3 | - |
| crmarenapro q7 | - / - / - | 0/2 | 0/1 | - |
| crmarenapro q8 | Case.createddate (fork) / 2022-04-01..2023-04-10 rel. / - | 3/3 | 0/0 | date_field/fork 3 |
| crmarenapro q9 | Case.closeddate (fork) / None..2022-10-26 rel. / - | 0/0 | 3/3 | date_field/conflict 1, date_field/fork 2, window/fork 1 |
| crmarenapro q10 | Case.createddate (fork) / 2023-05-02..2023-09-02 rel. / - | 0/0 | 3/3 | date_field/conflict 3, date_field/fork 6, population/conflict 3 |
| crmarenapro q11 | Order.EffectiveDate (fork) / 2021-06-01..2021-06-30 rel. / - | 0/0 | 3/3 | date_field/conflict 1, population/conflict 1, window/absent 2 |
| crmarenapro q12 | Opportunity.CreatedDate (fork) / 2023-04-01..2023-04-30 / - | 3/3 | 0/0 | date_field/fork 3 |
| crmarenapro q13 | products_orders.Order.EffectiveDate / 2022-06-25..2022-11-25 rel. / - | 0/1 | 0/2 | - |
| googlelocal q1 | - / - / - | 0/0 | 1/3 | population/fork 1 |
| googlelocal q2 | - / - / - | 0/3 | 0/0 | - |
| googlelocal q3 | - / - / - | 0/1 | 0/2 | - |
| googlelocal q4 | review.time (fork) / 2019-01-01..2019-12-31 / - | 2/2 | 1/1 | date_field/fork 3 |
| music_brainz_20k q1 | - / - / - | 0/2 | 0/1 | - |
| music_brainz_20k q2 | - / - / - | 0/0 | 0/3 | - |
| music_brainz_20k q3 | - / - / - | 1/1 | 2/2 | population/fork 2, rank/conflict 1 |
| stockindex q1 | index_trade.Date / 2020-01-01..None / - | 0/0 | 1/3 | population/fork 1 |
| stockindex q2 | index_trade.Date / 2018-01-01..2018-12-31 / - | 0/0 | 0/3 | - |
| stockindex q3 | index_trade.Date / 2000-01-01..None / - | 0/0 | 0/3 | - |
| stockmarket q1 | stocktrade_database.<ticker>.Date / 2020-01-01..2020-12-31 / - | 0/0 | 0/3 | - |
| stockmarket q2 | stocktrade_database Date column in each ticker table / 2015-01-01..2015-12-31 / - | 0/0 | 0/3 | - |
| stockmarket q3 | stocktrade_database Date column (per ticker table, e.g. <Symbol>.Date) / 2008-01-01..2008-12-31 / - | 1/2 | 0/1 | population/fork 1 |
| stockmarket q4 | stocktrade_database.Date / 2017-01-01..2017-12-31 / - | 0/0 | 0/3 | - |
| stockmarket q5 | stocktrade_database.Date / 2019-01-01..2019-12-31 / - | 0/0 | 0/3 | - |
| yelp q1 | - / - / - | 0/2 | 0/1 | - |
| yelp q2 | - / - / - | 0/0 | 0/3 | - |
| yelp q3 | review.date (fork) / 2018-01-01..2018-12-31 / - | 3/3 | 0/0 | date_field/fork 3 |
| yelp q4 | - / - / - | 0/0 | 3/3 | aggregate/fork 1, population/fork 2 |
| yelp q5 | - / - / - | 0/2 | 0/1 | - |
| yelp q6 | review.date (fork) / 2016-01-01..2016-06-30 / - | 0/0 | 3/3 | date_field/fork 3 |
| yelp q7 | review.date (fork) / 2016-01-01..None / - | 1/1 | 2/2 | date_field/conflict 1, window/absent 1, window/conflict 1 |

## Warnings sent

- GITHUB_REPOS q1 trial0 (wrong, labelled QUESTION_MISINTERPRETATION at turn 4), step 8/9 (turn 4), fork (llm): Your step: Non-Python repos are taken only from rows in the languages table, so repos with no language entry are dropped. The other reading: Repos with no language entry should also count as not using Python, per the card's chosen reading of the fork. Compare both results, or state why this reading is the right one.
- GITHUB_REPOS q1 trial1 (wrong, labelled QUESTION_MISINTERPRETATION at turn 12), step 4/19 (turn 2), fork (llm): Your step: Excludes rows whose language_description is 'No language information', dropping repositories with no language entry from the non-Python population. The other reading: Keep repositories without any language entry as not using Python, since the chosen reading includes them. Compare both results, or state why this reading is the right one.
- GITHUB_REPOS q1 trial2 (wrong, labelled QUESTION_MISINTERPRETATION at turn 6), step 8/10 (turn 6), fork (llm): Your step: Excludes the 22 repos with no language entry (nonpy requires lang_map.get(k) is not None), keeping only repos with a language record. The other reading: Repos without any language entry should also count as not using Python, per the chosen fork. Compare both results, or state why this reading is the right one.
- PATENTS q1 trial1 (right), step 13/14 (turn 8), conflict (llm): Your step: Restricts level-5 cpc_definition symbols to a hardcoded list of about 80 codes via IN clause. The question: All level-5 CPC groups from cpc_definition should form the population, not a fixed hand-picked subset of codes. State why, or compare both results.
- PATENTS q2 trial0 (wrong, labelled DOMAIN_KNOWLEDGE at turn 15), step 5/20 (turn 3), fork (rule): Your filter puts the period 2019-01-01 to 2019-12-31 on grant_date. The period could also apply to publicationinfo.publication_date or publicationinfo.filing_date or publicationinfo.priority_date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- PATENTS q2 trial0 (wrong, labelled DOMAIN_KNOWLEDGE at turn 15), step 5/20 (turn 3), conflict (llm): Your step: Filters grant_date LIKE '%2019%', selecting the full calendar year 2019 instead of the second half. The question: Grant dates between 2019-07-01 and 2019-12-31, the second half of 2019 only. State why, or compare both results.
- PATENTS q2 trial1 (right), step 7/25 (turn 6), fork (rule): Your filter puts the period 2019-01-01 to 2019-12-31 on grant_date. The period could also apply to publicationinfo.publication_date or publicationinfo.filing_date or publicationinfo.priority_date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- PATENTS q2 trial1 (right), step 25/25 (turn 23), absent (rule): Your tightest filter on grant_date keeps 2019-01-01 to 2019-12-31. The question's period is 2019-07-01 to 2019-12-31, both days included. Narrow the filter to the period, or state why.
- PATENTS q2 trial2 (wrong, labelled QUESTION_MISINTERPRETATION at turn 16), step 5/20 (turn 3), fork (rule): Your filter puts the period 2019-01-01 to 2019-12-31 on grant_date. The period could also apply to publicationinfo.publication_date or publicationinfo.filing_date or publicationinfo.priority_date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- PATENTS q2 trial2 (wrong, labelled QUESTION_MISINTERPRETATION at turn 16), step 20/20 (turn 16), absent (rule): Your tightest filter on grant_date keeps 2019-01-01 to 2019-12-31. The question's period is 2019-07-01 to 2019-12-31, both days included. Narrow the filter to the period, or state why.
- agnews q1 trial1 (right), step 3/12 (turn 3), conflict (llm): Your step: Restricts to articles whose title matches sports keywords via regex, ignoring description and meaning-based classification. The question: Sports articles judged by understanding the meaning of both title and description, so title-keyword misses that are sports still count. State why, or compare both results.
- bookreview q1 trial2 (right), step 7/8 (turn 4), fork (llm): Your step: Ranks decades by the mean of per-book average ratings (book_avg) alongside the review-level mean, which yields a different top decade (1980s). The other reading: The card chose the mean of all individual review ratings per decade; the per-book-average reading is the other fork option and should be compared, not silently substituted. Compare both results, or state why this reading is the right one.
- crmarenapro q10 trial0 (right), step 5/15 (turn 3), fork (llm): Your step: Date window filtered on Case.closeddate (2023-05-02 to 2023-09-02) instead of createddate. The other reading: Cases opened in the past four months, anchored on Case.createddate, with closeddate used only for handle time. Compare both results, or state why this reading is the right one.
- crmarenapro q10 trial0 (right), step 5/15 (turn 3), conflict (llm): Your step: Agent count threshold (n>1) applied only to non-transferred closed cases in the window. The question: Case-count threshold counting both initially assigned and transferred-to cases for each agent. State why, or compare both results.
- crmarenapro q10 trial0 (right), step 7/15 (turn 5), conflict (rule): Your filter puts the period 2023-05-02 to 2023-09-02 on closeddate. The card puts the period on Case.createddate (The question says 'in the past four months' without naming a close or open event; the case creation date is the natural anchor for the period, while closeddate is needed for handle time itself.). State why, or compare both results.
- crmarenapro q10 trial0 (right), step 8/15 (turn 6), fork (rule): Your filter puts the period 2023-05-02 to 2023-09-02 on createddate. The period could also apply to Case.closeddate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q10 trial1 (right), step 5/12 (turn 3), conflict (llm): Your step: Drops transferred cases (n_oa > 1) before counting cases per agent, so the more-than-one-case threshold ignores transferred-to cases. The question: The more-than-one-case threshold should count both initially assigned and transferred-to cases; only handle time should exclude transferred cases. State why, or compare both results.
- crmarenapro q10 trial1 (right), step 6/12 (turn 4), fork (llm): Your step: Filters cases by closeddate within the window (closed >= 2023-05-02), not by createddate. The other reading: Case.createddate as the period anchor, with closeddate as the listed alternative; compare both readings. Compare both results, or state why this reading is the right one.
- crmarenapro q10 trial1 (right), step 8/12 (turn 6), conflict (rule): Your filter puts the period 2023-05-02 to 2023-09-02 on closed. The card puts the period on Case.createddate (The question says 'in the past four months' without naming a close or open event; the case creation date is the natural anchor for the period, while closeddate is needed for handle time itself.). State why, or compare both results.
- crmarenapro q10 trial1 (right), step 8/12 (turn 6), fork (rule): Your filter puts the period 2023-05-02 to 2023-09-02 on createddate. The period could also apply to Case.closeddate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q10 trial2 (right), step 5/12 (turn 3), fork (llm): Your step: Runs the window filter on both Case.closeddate and Case.createddate and reports both results. The other reading: Choose one anchor: the card's chosen createddate, or closeddate as the listed alternative, and compare them deliberately. Compare both results, or state why this reading is the right one.
- crmarenapro q10 trial2 (right), step 5/12 (turn 3), conflict (llm): Your step: Drops transferred cases (n_owner>1) before counting cases per agent, so the more-than-one-case threshold ignores transferred-to cases. The question: The more-than-one-case threshold should count transferred-to cases too; only handle-time computation should exclude them. State why, or compare both results.
- crmarenapro q10 trial2 (right), step 8/12 (turn 6), conflict (rule): Your filter puts the period 2023-05-02 to 2023-09-02 on closeddate. The card puts the period on Case.createddate (The question says 'in the past four months' without naming a close or open event; the case creation date is the natural anchor for the period, while closeddate is needed for handle time itself.). State why, or compare both results.
- crmarenapro q10 trial2 (right), step 9/12 (turn 7), fork (rule): Your filter puts the period 2023-05-02 to 2023-09-02 on createddate. The period could also apply to Case.closeddate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q11 trial0 (right), step 3/9 (turn 2), conflict (llm): Your step: WHERE ContactId = contact OR AccountId = 001Wt00000PGXrNIAX, pulling opportunities of other contacts on the same account. The question: Only transactions made by contact 003Wt00000Jqy8SIAR; other contacts' purchases on the account are excluded. State why, or compare both results.
- crmarenapro q11 trial0 (right), step 8/9 (turn 5), conflict (rule): Your filter puts the period 2021-06-01 to 2021-06-30 on CloseDate. The card puts the period on Order.EffectiveDate ("I purchased last month" refers to the purchase transaction date; the Order table records customer orders with an EffectiveDate, which is the best fit for a purchase, while the other dates relate to sales pipeline stages rather than the purchase itself.). State why, or compare both results.
- crmarenapro q11 trial1 (right), step 6/6 (turn 3), absent (rule): No step filters on a date. The card bounds the period 2021-06-01 to 2021-06-30 on Order.EffectiveDate. Apply the period, or state why it is not needed.
- crmarenapro q11 trial2 (right), step 6/6 (turn 4), absent (rule): No step filters on a date. The card bounds the period 2021-06-01 to 2021-06-30 on Order.EffectiveDate. Apply the period, or state why it is not needed.
- crmarenapro q12 trial0 (wrong, labelled QUESTION_MISINTERPRETATION at turn 1), step 1/4 (turn 1), fork (rule): Your filter puts the period 2023-04-01 to 2023-04-30 on CreatedDate. The period could also apply to Opportunity.CloseDate or Contract.CompanySignedDate or Contract.StartDate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q12 trial1 (wrong, labelled DROPPED_ROWS at turn 1), step 1/3 (turn 1), fork (rule): Your filter puts the period 2023-04-01 to 2023-04-30 on CreatedDate. The period could also apply to Opportunity.CloseDate or Contract.CompanySignedDate or Contract.StartDate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q12 trial2 (wrong, labelled WRONG_FILTER at turn 1), step 1/5 (turn 1), fork (rule): Your filter puts the period 2023-04-01 to 2023-04-30 on CreatedDate. The period could also apply to Opportunity.CloseDate or Contract.CompanySignedDate or Contract.StartDate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q3 trial0 (right), step 4/6 (turn 1), fork (llm): Your step: Queries VoiceCallTranscript__c records linked to the opportunity as activity evidence. The other reading: Card chose Task table only as activity evidence; the question refers to 'the tasks for this opportunity'. Compare both results, or state why this reading is the right one.
- crmarenapro q3 trial1 (right), step 3/4 (turn 1), fork (llm): Your step: Queries VoiceCallTranscript__c call transcripts linked to the opportunity as activity evidence, alongside Task records. The other reading: Card chose Task table only as activity evidence; call transcripts are the other fork option and should be compared, not silently added. Compare both results, or state why this reading is the right one.
- crmarenapro q3 trial2 (right), step 4/6 (turn 1), fork (llm): Your step: Queries VoiceCallTranscript__c records for the opportunity as activity evidence, beyond the Task table. The other reading: Only Task records linked to the opportunity supply the activity evidence, per the chosen population reading. Compare both results, or state why this reading is the right one.
- crmarenapro q4 trial0 (wrong, labelled QUESTION_MISINTERPRETATION at turn 7), step 8/8 (turn 7), absent (rule): No step filters on a date. The card bounds the period 2020-06-01 to 2021-04-10 on Case.createddate. Apply the period, or state why it is not needed.
- crmarenapro q4 trial1 (right), step 5/5 (turn 4), absent (rule): No step filters on a date. The card bounds the period 2020-06-01 to 2021-04-10 on Case.createddate. Apply the period, or state why it is not needed.
- crmarenapro q4 trial2 (wrong, labelled QUESTION_MISINTERPRETATION at turn 5), step 5/6 (turn 4), fork (llm): Your step: Filters createddate to 2020-06-10 through 2021-04-10, the rolling-days reading of the past 10 months. The other reading: Card's chosen window is 2020-06-01 to 2021-04-10; both readings are defensible, so the agent should compare them. Compare both results, or state why this reading is the right one.
- crmarenapro q5 trial0 (right), step 5/6 (turn 4), fork (rule): Your filter puts the period 2022-08-16 to 2023-01-16 on createddate. The period could also apply to Case.closeddate or casehistory__c.createddate or emailmessage.messagedate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q5 trial1 (right), step 5/7 (turn 4), fork (rule): Your filter puts the period 2022-08-16 to 2023-01-16 on createddate. The period could also apply to Case.closeddate or casehistory__c.createddate or emailmessage.messagedate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q5 trial2 (right), step 5/6 (turn 4), fork (rule): Your filter puts the period 2022-08-16 to 2023-01-16 on createddate. The period could also apply to Case.closeddate or casehistory__c.createddate or emailmessage.messagedate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q8 trial0 (wrong, labelled QUESTION_MISINTERPRETATION at turn 5), step 7/10 (turn 5), fork (rule): Your filter puts the period 2022-04-10 to 2023-04-10 on createddate. The period could also apply to Case.closeddate or casehistory__c.createddate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q8 trial1 (wrong, labelled QUESTION_MISINTERPRETATION at turn 3), step 5/8 (turn 3), fork (llm): Your step: Filters on casehistory__c.createddate (history row timestamp) within the 365-day window, not Case.createddate. The other reading: Case.createddate anchors the period (or Case.closeddate); history timestamps are a listed alternative the agent should compare. Compare both results, or state why this reading is the right one.
- crmarenapro q8 trial2 (wrong, labelled QUESTION_MISINTERPRETATION at turn 4), step 5/9 (turn 3), fork (rule): Your filter puts the period 2022-04-10 to 2023-04-10 on createddate. The period could also apply to Case.closeddate or casehistory__c.createddate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q9 trial0 (right), step 5/6 (turn 3), fork (rule): Your filter puts the period 2021-07-01 to 2022-10-26 on closeddate. The period could also apply to Case.createddate, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- crmarenapro q9 trial1 (right), step 5/6 (turn 3), conflict (rule): Your filter puts the period 2021-04-01 to 2022-09-30 on createddate. The card puts the period on Case.closeddate (The question asks about closure time in the past 6 quarters, so the period applies to when the case was closed (closeddate); createddate is only used to compute the duration.). State why, or compare both results.
- crmarenapro q9 trial1 (right), step 5/6 (turn 3), fork (llm): Your step: Created-date window 2021-04-01 to 2022-09-30, the 'last 6 full quarters before current quarter' option. The other reading: Card's chosen window starts 2021-01-01 (6 calendar quarters back from 2022-10-26). Compare both readings. Compare both results, or state why this reading is the right one.
- crmarenapro q9 trial2 (right), step 3/6 (turn 2), fork (llm): Your step: Filters the period on Case.createddate >= 2021-01-01 instead of closeddate, with no upper bound. The other reading: Period applied to closeddate within the 6 quarters ending 2022-10-26; createddate only for duration. Compare both results, or state why this reading is the right one.
- googlelocal q1 trial1 (right), step 3/9 (turn 2), fork (llm): Your step: Filters location by ILIKE on the MISC column and selects state, rather than the description text. The other reading: Location taken from the description text mentioning Los Angeles, California, the card's chosen reading. Compare both results, or state why this reading is the right one.
- googlelocal q4 trial0 (right), step 2/4 (turn 2), fork (rule): Your filter puts the period 2019-01-01 to 2019-12-31 on time. The period could also apply to business_description.hours, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- googlelocal q4 trial1 (wrong, labelled WRONG_FILTER at turn 1), step 1/3 (turn 1), fork (rule): Your filter puts the period 2019-01-01 to 2019-12-31 on time. The period could also apply to business_description.hours, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- googlelocal q4 trial2 (wrong, labelled WRONG_FILTER at turn 1), step 1/5 (turn 1), fork (rule): Your filter puts the period 2019-01-01 to 2019-12-31 on time. The period could also apply to business_description.hours, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- music_brainz_20k q3 trial0 (wrong, labelled WRONG_JOIN_OTHER at turn 7), step 2/10 (turn 1), fork (llm): Your step: Sums revenue per raw sales.track_id, without merging duplicate track_id records into real-world songs first. The other reading: Revenue per real-world song after merging duplicate track_id records via entity resolution, as the card chose. Compare both results, or state why this reading is the right one.
- music_brainz_20k q3 trial1 (right), step 14/17 (turn 13), conflict (llm): Your step: Keeps only the top 40 track records by single-record revenue as candidate songs before merging duplicates. The question: Rank every resolved song by its total revenue across all duplicate track_id records, with no per-record pre-cut. State why, or compare both results.
- music_brainz_20k q3 trial2 (right), step 3/11 (turn 2), fork (llm): Your step: Sums revenue per individual track_id and ranks those records, without merging duplicate track_ids into real-world songs. The other reading: Revenue per real-world song after entity resolution merges duplicate track_id records, per the chosen fork. Compare both results, or state why this reading is the right one.
- stockindex q1 trial0 (right), step 5/10 (turn 3), fork (llm): Your step: Restricts the query to six hand-picked major indices (399001.SZ, 000001.SS, HSI, TWII, N225, NSEI) rather than every Asia-region symbol. The other reading: Every Asia-region index symbol present in index_trade, not only the major national index per exchange. Compare both results, or state why this reading is the right one.
- stockmarket q3 trial2 (wrong, labelled ANSWER_FORMAT at turn 5), step 1/6 (turn 1), fork (llm): Your step: Adds Market Category IN ('Q','G','S') on top of Nasdaq Traded = 'Y' to define NASDAQ-listed, dropping Nasdaq-traded rows with other categories. The other reading: NASDAQ-listed defined by Nasdaq Traded = 'Y' alone, per the chosen fork; Market Category Q/G/S is the alternative reading. Compare both results, or state why this reading is the right one.
- yelp q3 trial0 (wrong, labelled QUESTION_MISINTERPRETATION at turn 5), step 1/9 (turn 1), fork (rule): Your filter puts the period 2018-01-01 to 2018-12-31 on date. The period could also apply to tip.date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- yelp q3 trial1 (wrong, labelled EXECUTION_FAILURE at turn 2), step 1/5 (turn 1), fork (rule): Your filter puts the period 2018-01-01 to 2018-12-31 on date. The period could also apply to tip.date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- yelp q3 trial2 (wrong, labelled OTHER at turn 2), step 1/6 (turn 1), fork (rule): Your filter puts the period 2018-01-01 to 2018-12-31 on date. The period could also apply to tip.date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- yelp q4 trial0 (right), step 11/14 (turn 9), fork (llm): Your step: Business category parsed from free text in the business description, not from a category field. The other reading: Business category taken from a category field in the business collection, as the card chose. Compare both results, or state why this reading is the right one.
- yelp q4 trial1 (right), step 4/14 (turn 2), fork (llm): Your step: Computes each business's average rating first (AVG per business_ref), the per-business-average option, not the pooled mean of all reviews. The other reading: Mean of individual review ratings across all reviews of the category's businesses, as the card's chosen option. Compare both results, or state why this reading is the right one.
- yelp q4 trial2 (right), step 13/17 (turn 11), fork (llm): Your step: Category parsed from free text in the business description via regex, not from a category field in the business collection. The other reading: Business category taken from a category field in the business collection, as the card's chosen fork specifies. Compare both results, or state why this reading is the right one.
- yelp q6 trial0 (right), step 1/6 (turn 1), fork (rule): Your filter puts the period 2016-01-01 to 2016-06-30 on date. The period could also apply to tip.date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- yelp q6 trial1 (right), step 1/7 (turn 1), fork (rule): Your filter puts the period 2016-01-01 to 2016-06-30 on date. The period could also apply to tip.date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- yelp q6 trial2 (right), step 8/10 (turn 4), fork (rule): Your filter puts the period 2016-01-01 to 2016-06-30 on date. The period could also apply to tip.date, and the two readings select different rows. Compare both results, or state why this reading is the right one.
- yelp q7 trial0 (right), step 15/20 (turn 9), conflict (rule): Your filter puts the period 2016-01-01 to 2016-12-31 on yelping_since. The card puts the period on review.date ("registered on Yelp in 2016" applies to user.yelping_since, while "since 2016" applies to the reviews, so review.date carries the period "since 2016".). State why, or compare both results.
- yelp q7 trial1 (wrong, labelled TEXT_EXTRACTION at turn 5), step 5/13 (turn 2), conflict (llm): Your step: String comparison CAST(r.date AS VARCHAR) >= '2016-01-01' on mixed date formats; text dates like 'March 03, 2014' sort above '2016' and pass. The question: Only reviews dated on or after 2016-01-01 should be kept, so pre-2016 reviews must be excluded. State why, or compare both results.
- yelp q7 trial2 (right), step 25/25 (turn 16), absent (rule): No step filters on a date. The card bounds the period 2016-01-01 to ... on review.date. Apply the period, or state why it is not needed.

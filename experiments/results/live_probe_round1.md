# Live test of the counterfactual probes

30 sessions, model claude-haiku-5-5. probe = warnings sent in the session; probe-answer = the same plus the check of how the final answer is written; probe-silent = the same hooks, nothing sent (the control). Cells: right / runs (sessions with a finding).

| Question | probe | probe-silent |
|---|---|---|
| DEPS_DEV_V1 q1 | 0 / 3 (3) | 1 / 3 (3) |
| DEPS_DEV_V1 q2 | 3 / 3 (1) | 1 / 3 (1) |
| GITHUB_REPOS q1 | 0 / 3 (3) | 0 / 3 (2) |
| crmarenapro q12 | 0 / 3 (3) | 0 / 3 (3) |
| googlelocal q4 | 3 / 3 (3) | 3 / 3 (3) |
| **all** | 6 / 15 (13), $0.12 | 5 / 15 (12), $0.10 |

## Sessions

- probe DEPS_DEV_V1 q1 t1: completed, passed=False, 16 turns, $0.01711, hooks 7.3s; findings defect:extract@11, defect:extract@11. Answer: "Top 5 NPM packages by their GitHub repository's star count, using each package's latest release:\n\n| Rank | Package | Lat"
- probe DEPS_DEV_V1 q1 t2: completed, passed=False, 12 turns, $0.01048, hooks 6.2s; findings defect:extract@5. Answer: 'Excluding names that contain `>`, the top 5 are:\n\n| Rank | Package | Latest release | GitHub project | Stars |\n|---|---|'
- probe DEPS_DEV_V1 q1 t3: completed, passed=False, 10 turns, $0.00939, hooks 5.3s; findings defect:extract@5. Answer: "The top 5 NPM packages by GitHub stars, using each package's latest release, are:\n\n| Rank | Package | Latest version | S"
- probe DEPS_DEV_V1 q2 t1: completed, passed=True, 10 turns, $0.00726, hooks 10.1s; findings defect:extract@6. Answer: 'The top 5 NPM projects with an MIT project license and a release version, ranked by GitHub forks:\n\n| Rank | Project | Fo'
- probe DEPS_DEV_V1 q2 t2: completed, passed=True, 11 turns, $0.00843, hooks 5.8s; findings -. Answer: 'The top 5 MIT-licensed NPM projects with release versions, by GitHub fork count, are:\n\n1. **mui-org/material-ui**: 30,52'
- probe DEPS_DEV_V1 q2 t3: completed, passed=True, 13 turns, $0.00879, hooks 7.0s; findings -. Answer: 'The five NPM projects with the most GitHub forks, among MIT-licensed projects with at least one release package, are:\n\n1'
- probe GITHUB_REPOS q1 t1: completed, passed=False, 15 turns, $0.01075, hooks 29.2s; findings defect:join_match@8, defect:join_match@9, defect:join_match@9. Answer: "About 14.9% (15 of 101) of the non-Python repos' `README.md` files mention copyright.\n\n- **Scope:** I used the `README.m"
- probe GITHUB_REPOS q1 t2: completed, passed=False, 11 turns, $0.00841, hooks 7.6s; findings defect:join_match@8. Answer: '**Answer: about 14.9% (15 of 101 repositories).**\n\n- **Non-Python repos:** I counted a repo as using Python if its langu'
- probe GITHUB_REPOS q1 t3: completed, passed=False, 12 turns, $0.0121, hooks 13.0s; findings defect:join_match@8, defect:join_match@8. Answer: 'About 12.3% (17 of 138) of README.md files in non-Python repos include copyright information.\n\nThis counts every repo wh'
- probe crmarenapro q12 t1: completed, passed=False, 9 turns, $0.00612, hooks 4.8s; findings fork:date_field@5. Answer: '005Wt000003NJgAIAW'
- probe crmarenapro q12 t2: completed, passed=False, 9 turns, $0.00726, hooks 4.7s; findings fork:date_field@5, conflict:date_field@7, conflict:date_field@7. Answer: '005Wt000003NJgAIAW\n\nThis uses opportunities created in April 2023, with turnaround measured from CreatedDate to the link'
- probe crmarenapro q12 t3: completed, passed=False, 8 turns, $0.00533, hooks 5.4s; findings fork:date_field@5, conflict:date_field@6. Answer: '005Wt000003NJgAIAW'
- probe googlelocal q4 t1: completed, passed=True, 8 turns, $0.00414, hooks 2.2s; findings fork:date_field@5. Answer: 'The top 3 businesses by 2019 reviews rated 4.5 or higher are:\n\n1. **Encino Dermatology & Laser: Alex Khadavi MD** (gmap_'
- probe googlelocal q4 t2: completed, passed=True, 8 turns, $0.00447, hooks 1.5s; findings fork:date_field@5. Answer: 'The top 3 businesses by 2019 reviews rated 4.5 or higher are:\n\n1. **Encino Dermatology & Laser: Alex Khadavi MD** (gmap_'
- probe googlelocal q4 t3: completed, passed=True, 6 turns, $0.00381, hooks 2.6s; findings defect:date_parse@3, fork:date_field@3. Answer: 'The top 3 businesses by 2019 reviews rated 4.5 or higher are:\n\n1. **Encino Dermatology & Laser: Alex Khadavi MD** (gmap_'
- probe-silent DEPS_DEV_V1 q1 t1: completed, passed=False, 12 turns, $0.00904, hooks 8.7s; findings defect:extract@8. Answer: "The top 5 NPM packages by GitHub stars, using each package's latest release, are:\n\n| Rank | Package | Version | GitHub p"
- probe-silent DEPS_DEV_V1 q1 t2: completed, passed=False, 9 turns, $0.00681, hooks 3.3s; findings defect:extract@5. Answer: "The top 5 NPM packages by GitHub stars, using each package's latest release, are below. Ranking is by stars of the linke"
- probe-silent DEPS_DEV_V1 q1 t3: completed, passed=True, 9 turns, $0.00776, hooks 5.5s; findings defect:extract@5. Answer: 'Ranked by GitHub stars of the linked repository, the top packages (each at its latest release, the highest-`Ordinal` ver'
- probe-silent DEPS_DEV_V1 q2 t1: completed, passed=False, 7 turns, $0.00474, hooks 3.9s; findings -. Answer: 'The top 5 MIT-licensed NPM projects with a release, ranked by GitHub fork count, are:\n\n1. **mui-org/material-ui**: 30,52'
- probe-silent DEPS_DEV_V1 q2 t2: completed, passed=True, 9 turns, $0.00709, hooks 5.3s; findings defect:extract@5. Answer: 'The top 5 NPM projects with MIT project license and a release version, ranked by GitHub fork count, are:\n\n1. **mui-org/m'
- probe-silent DEPS_DEV_V1 q2 t3: completed, passed=False, 9 turns, $0.00486, hooks 5.5s; findings -. Answer: 'The top 5 NPM packages with an MIT project license and a release version, ranked by GitHub fork count:\n\n1. **mui-org/mat'
- probe-silent GITHUB_REPOS q1 t1: completed, passed=False, 10 turns, $0.00781, hooks 11.8s; findings defect:join_match@7, defect:join_match@8 NETWORK:curl. Answer: '**Answer: 1 of 3, or about 33%.**\n\n- **Non-Python definition:** a repo counts as Python if its `languages.language_descr'
- probe-silent GITHUB_REPOS q1 t2: completed, passed=False, 11 turns, $0.0076, hooks 11.7s; findings defect:join_match@6, defect:join_match@7, defect:join_match@7. Answer: 'About 13.8% (19 of 138) of README.md files in non-Python repositories include copyright information.\n\n- **Non-Python rep'
- probe-silent GITHUB_REPOS q1 t3: completed, passed=False, 12 turns, $0.00766, hooks 8.8s; findings -. Answer: 'About 11.3% (18 of 160) of README.md files in non-Python repositories mention copyright.\n\n- **Python test:** a repo coun'
- probe-silent crmarenapro q12 t1: completed, passed=False, 9 turns, $0.00605, hooks 6.5s; findings fork:date_field@5. Answer: '005Wt000003NJgAIAW'
- probe-silent crmarenapro q12 t2: completed, passed=False, 7 turns, $0.00562, hooks 4.1s; findings fork:date_field@4. Answer: '005Wt000003NJgAIAW'
- probe-silent crmarenapro q12 t3: completed, passed=False, 7 turns, $0.00513, hooks 4.7s; findings fork:date_field@4, conflict:date_field@6. Answer: '005Wt000003NJgAIAW'
- probe-silent googlelocal q4 t1: completed, passed=True, 8 turns, $0.00499, hooks 1.4s; findings fork:date_field@3. Answer: 'The top 3 businesses by 2019 five-star reviews are:\n\n1. **Encino Dermatology & Laser: Alex Khadavi MD** (gmap_35): 19\n2.'
- probe-silent googlelocal q4 t2: completed, passed=True, 10 turns, $0.00568, hooks 2.4s; findings absent:window@10(stop). Answer: 'The three businesses with the most 2019 reviews rated 4.5 or higher are:\n\n1. **Encino Dermatology & Laser: Alex Khadavi '
- probe-silent googlelocal q4 t3: completed, passed=True, 8 turns, $0.00466, hooks 1.8s; findings fork:date_field@4. Answer: 'The top 3 businesses by 2019 reviews rated 4.5 or higher are:\n\n1. **Encino Dermatology & Laser: Alex Khadavi MD** (gmap_'

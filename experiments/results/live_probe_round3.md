# Live test of the counterfactual probes (v3)

32 sessions, model claude-haiku-5-5. probe = warnings sent in the session; probe-answer = the same plus the check of how the final answer is written; probe-silent = the same hooks, nothing sent (the control). Cells: right / runs (sessions with a finding).

| Question | probe | probe-silent |
|---|---|---|
| imdb q10 | 4 / 4 (1) | 4 / 4 (1) |
| imdb q6 | 3 / 4 (0) | 3 / 4 (0) |
| imdb q9 | 3 / 4 (4) | 4 / 4 (3) |
| music_brainz_20k q1 | 4 / 4 (3) | 0 / 4 (4) |
| **all** | 14 / 16 (8), $0.15 | 11 / 16 (8), $0.16 |

## Sessions

- probe imdb q10 t1: completed, passed=True, 6 turns, $0.00661, hooks 66.3s; findings fork:filter_values@2. Answer: '**Alphabetically first cast member:** Abell, Alistair\n**Alphabetically first title:** ...And Then I...\n\nI matched 929 ca'
- probe imdb q10 t2: completed, passed=True, 6 turns, $0.00645, hooks 55.6s; findings -. Answer: 'The alphabetically first cast member is **Abell, Alistair**, and the alphabetically first title is **...And Then I...**\n'
- probe imdb q10 t3: completed, passed=True, 8 turns, $0.00691, hooks 143.7s; findings -. Answer: 'The alphabetically first cast member is **Abell, Alistair**, and the alphabetically first title is **...And Then I...**.'
- probe imdb q10 t4: completed, passed=True, 9 turns, $0.01135, hooks 45.1s; findings -. Answer: '**Answer:** the alphabetically first cast member is **Abell, Alistair**, and the alphabetically first title is **...And '
- probe imdb q6 t1: completed, passed=True, 11 turns, $0.01449, hooks 109.3s; findings -. Answer: 'The answer is **Lola** (character), **Andrews, Julie** (actress), and **Hoodwinked!** (title).\n\nThe query matched 3 rows'
- probe imdb q6 t2: completed, passed=False, 11 turns, $0.0168, hooks 107.9s; findings -. Answer: 'Alphabetically first values:\n\n- **Character:** Abby Mallard\n- **Actress:** Andrews, Julie\n- **Title:** Chicken Little\n\nT'
- probe imdb q6 t3: completed, passed=True, 13 turns, $0.01516, hooks 76.1s; findings -. Answer: 'The answer is **Lola** (character), **Andrews, Julie** (actress), and **Hoodwinked!** (title).\n\nThe three matching rows '
- probe imdb q6 t4: completed, passed=True, 9 turns, $0.01241, hooks 101.6s; findings -. Answer: 'The answer is **Abby Mallard** (character), **Andrews, Julie** (actress), and **Chicken Little** (title).\n\nThis uses SQL'
- probe imdb q9 t1: completed, passed=True, 8 turns, $0.01034, hooks 82.5s; findings fork:filter_values@7. Answer: 'Result:\n\n- **Genre:** Horror\n- **Vote count:** 1040\n- **Writer name:** Agnew, Jim\n- **Title:** 2001 Maniacs\n\nThis comes '
- probe imdb q9 t2: completed, passed=True, 9 turns, $0.01166, hooks 88.9s; findings fork:filter_values@8. Answer: '**Answer:**\n- Alphabetically first genre: **Horror**\n- Alphabetically first vote count: **1040**\n- Alphabetically first '
- probe imdb q9 t3: completed, passed=False, 10 turns, $0.01351, hooks 114.0s; findings fork:filter_values@6, fork:filter_values@7. Answer: 'Using an exact "Lionsgate" name match, the alphabetically first values are:\n\n- **Genre:** Horror\n- **Vote count:** 10118'
- probe imdb q9 t4: completed, passed=True, 7 turns, $0.00975, hooks 71.8s; findings fork:filter_values@3. Answer: 'The alphabetically first values are:\n\n- **Genre:** Horror\n- **Vote count:** 1040\n- **Writer:** Agnew, Jim\n- **Title:** 2'
- probe music_brainz_20k q1 t1: completed, passed=True, 6 turns, $0.00351, hooks 2.3s; findings fork:filter_values@3. Answer: 'Apple Music earned **$1,059.46 USD** from "Get Me Bodied" in Canada.\n\nThat total sums three Canadian Apple Music sales r'
- probe music_brainz_20k q1 t2: completed, passed=True, 6 turns, $0.00325, hooks 2.4s; findings fork:filter_values@3. Answer: 'Apple Music made about **$1,059.46** in USD from "Get Me Bodied" in Canada.\n\nThis total combines three sales records acr'
- probe music_brainz_20k q1 t3: completed, passed=True, 6 turns, $0.00356, hooks 2.3s; findings fork:filter_values@3. Answer: 'Apple Music made about **$1,059.46** in USD from "Get Me Bodied" in Canada.\n\nThat total sums three sales rows, one each '
- probe music_brainz_20k q1 t4: completed, passed=True, 5 turns, $0.00266, hooks 1.9s; findings -. Answer: 'Apple Music\'s Canadian revenue for "Get Me Bodied" is **$1,059.46 USD**, from 990 units sold across three matching track'
- probe-silent imdb q10 t1: completed, passed=True, 6 turns, $0.00669, hooks 52.8s; findings -. Answer: 'The alphabetically first cast member is **Abell, Alistair** and the alphabetically first title is **"...And Then I..."**'
- probe-silent imdb q10 t2: completed, passed=True, 8 turns, $0.01316, hooks 37.5s; findings fork:filter_values@4. Answer: '**Alphabetically first cast member:** `Abell, Alistair`\n**Alphabetically first title:** `...And Then I...`\n\nThe query ma'
- probe-silent imdb q10 t3: completed, passed=True, 8 turns, $0.00812, hooks 85.5s; findings -. Answer: 'The alphabetically first cast member is **Abell, Alistair**, and the alphabetically first title is **...And Then I...**.'
- probe-silent imdb q10 t4: completed, passed=True, 7 turns, $0.00674, hooks 61.6s; findings -. Answer: '**Alphabetically first cast member:** Abell, Alistair\n**Alphabetically first title:** ...And Then I...\n\nI joined the two'
- probe-silent imdb q6 t1: completed, passed=False, 10 turns, $0.01381, hooks 55.6s; findings -. Answer: '**Answers:**\n- Alphabetically first character name: **Abby Mallard**\n- Alphabetically first actress name: **Andrews, Jul'
- probe-silent imdb q6 t2: completed, passed=True, 13 turns, $0.01543, hooks 126.4s; findings -. Answer: '**Answer:**\n- Character name: **Abby Mallard**\n- Actress name: **Andrews, Julie**\n- Title: **Chicken Little**\n\nThese com'
- probe-silent imdb q6 t3: completed, passed=True, 15 turns, $0.0269, hooks 106.8s; findings -. Answer: '**Answer:**\n- Alphabetically first character name: **Abby Mallard**\n- Alphabetically first actress name: **Andrews, Juli'
- probe-silent imdb q6 t4: completed, passed=True, 9 turns, $0.01343, hooks 82.5s; findings -. Answer: '**Answer (case-sensitive "An"):**\n- Alphabetically first character name: **Lola**\n- Alphabetically first actress name: *'
- probe-silent imdb q9 t1: completed, passed=True, 9 turns, $0.01083, hooks 79.0s; findings fork:filter_values@4. Answer: 'The alphabetically first values are: genre **Horror**, vote count **1040**, writer **Agnew, Jim**, title **2001 Maniacs*'
- probe-silent imdb q9 t2: completed, passed=True, 9 turns, $0.01071, hooks 74.7s; findings fork:filter_values@8. Answer: 'The alphabetically first values are:\n\n- **Genre:** Horror\n- **Vote count:** 1040\n- **Writer name:** Agnew, Jim\n- **Title'
- probe-silent imdb q9 t3: completed, passed=True, 8 turns, $0.01179, hooks 65.8s; findings -. Answer: 'Alphabetically first values across the qualifying movies:\n\n- **Genre:** Horror\n- **Vote count:** 1040\n- **Writer name:**'
- probe-silent imdb q9 t4: completed, passed=True, 7 turns, $0.00806, hooks 50.5s; findings fork:filter_values@5. Answer: 'The alphabetically first values are:\n\n- **Genre:** Horror\n- **Vote count:** 1040\n- **Writer name:** Agnew, Jim\n- **Title'
- probe-silent music_brainz_20k q1 t1: completed, passed=False, 7 turns, $0.00335, hooks 3.1s; findings fork:filter_values@3. Answer: 'Apple Music made **$601.44 USD** in Canada from "Get Me Bodied" by Beyoncé.\n\nThis combines two duplicate track records f'
- probe-silent music_brainz_20k q1 t2: completed, passed=False, 5 turns, $0.00289, hooks 2.1s; findings fork:filter_values@3. Answer: 'Apple Music made about **$601.44 USD** from "Get Me Bodied" in Canada.\n\nThe tracks table has four records for this song '
- probe-silent music_brainz_20k q1 t3: completed, passed=False, 5 turns, $0.00264, hooks 2.1s; findings fork:filter_values@3. Answer: 'Apple Music made about **$601.44 USD** in Canada from "Get Me Bodied" by Beyoncé.\n\nThis combines two sales records: $377'
- probe-silent music_brainz_20k q1 t4: completed, passed=False, 5 turns, $0.0026, hooks 2.0s; findings fork:filter_values@3. Answer: 'Apple Music made **$601.44 USD** from "Get Me Bodied" in Canada.\n\nThis sums two sales rows: $377.62 from track_id 4233 a'

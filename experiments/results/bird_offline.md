# The frozen checker on BIRD Mini-Dev (SQLite), offline

No agent and no API. Exposure: a table the gold SQL reads has a notable profile fact. Warnings: the probes and the
answer-time forks on the gold SQL and its result; the gold SQL is the reference, so each is a false alarm unless the
gold SQL is wrong.

500 questions; exposed 429; probes ran on 20; warned on 9; errors 28.

| Database | questions | exposed | probes ran | warned | warning kinds |
|---|---|---|---|---|---|
| california_schools | 30 | 30 | 3 | 0 | - |
| card_games | 52 | 50 | 4 | 3 | {'filter_values': 2, 'keyword_scope': 1} |
| codebase_community | 49 | 46 | 5 | 4 | {'date_parse': 1, 'open': 1, 'keyword_scope': 1, 'filter_values': 2} |
| debit_card_specializing | 30 | 11 | 0 | 0 | - |
| european_football_2 | 51 | 41 | 1 | 0 | - |
| financial | 32 | 0 | 0 | 0 | - |
| formula_1 | 66 | 66 | 0 | 0 | - |
| student_club | 48 | 48 | 2 | 2 | {'filter_values': 1, 'answer:group_column': 1} |
| superhero | 52 | 48 | 1 | 0 | - |
| thrombosis_prediction | 50 | 50 | 4 | 0 | - |
| toxicology | 40 | 39 | 0 | 0 | - |

## Profile facts on tables the gold SQL reads (first per table)

- california_schools.satscores: sname: 23% empty or null; values that may name one thing: 16 with a qualifier or a leading year added ('El Camino High' / 'El Camino High (Continuation)', 'Esperanza High' / 'Esperanza High (Continuation)', 'Gateway High' / 'Gateway High (C
- california_schools.satscores: dname: values that may name one thing: 1 one character apart ('Scott Valley Unified' / 'Scotts Valley Unified') - decide which are one entity before grouping
- california_schools.schools: County: only 0% of values are numbers; the rest are text like 'Alameda'
- california_schools.schools: District: values that may name one thing: 10 with a qualifier or a leading year added ('Greenfield Union' / 'Greenfield Union Elementary', 'Lakeside Union' / 'Lakeside Union Elementary', 'Pleasant Valley' / 'Pleasant Valley Elementary'); 3 
- california_schools.schools: School: values that may name one thing: 92 with a qualifier or a leading year added ('Calif Youth Home' / 'Calif. Youth Home', 'Cesar E Chavez Elementary' / 'Cesar E. Chavez Elementary', 'CIC Program' / 'Cic Program'); 11 one character apar
- california_schools.frpm: County Name: only 0% of values are numbers; the rest are text like 'Alameda'
- california_schools.frpm: District Name: values that may name one thing: 3 with a qualifier or a leading year added ('Greenfield Union' / 'Greenfield Union Elementary', 'Lakeside Union' / 'Lakeside Union Elementary', 'South Bay Union' / 'South Bay Union Elementary')
- california_schools.frpm: School Name: values that may name one thing: 67 with a qualifier or a leading year added ('Cesar E Chavez Elementary' / 'Cesar E. Chavez Elementary', 'Vista (Alternative)' / 'Vista Alternative', 'Abraham Lincoln' / 'Abraham Lincoln Elementa
- card_games.cards: artist: values that may name one thing: 1 with a qualifier or a leading year added ('Wesley Burt' / 'Wesley Burt & コーヘー') - decide which are one entity before grouping
- card_games.cards: keywords: 63% empty or null; values that may name one thing: 121 with a qualifier or a leading year added ('Crew,Flying' / 'Crew,Flying,Vigilance', 'Cycling,Flying' / 'Cycling,Flying,Vigilance', 'Deathtouch,Haste' / 'Deathtouch,Haste,Vigila
- card_games.cards: number: written several ways: '40' (89%), '178s' (6%), 'S7' (3%)
- card_games.set_translations: setCode: written several ways: 'AER' (73%), 'C13' (21%), '10E' (7%)
- card_games.sets: code: written several ways: 'AER' (58%), 'A25' (38%)
- card_games.sets: keyruneCode: written several ways: 'AER' (78%), 'A25' (18%), '10E' (3%)
- card_games.sets: mtgoCode: 71% empty or null; written several ways: 'AER' (68%), 'A25' (29%), '10E' (4%)
- codebase_community.users: DisplayName: placeholders 'NaN', 'unknown', 'nan', 'Unknown'
- codebase_community.users: WebsiteUrl: 79% empty or null; written several ways: 'http://plindenbaum.blogspot.co' (27%), 'http://jasonpunyon.com' (20%), 'http://lessoned.blogspot.com/' (8%), 'http://about.me/vitorcoliveira' (4%)
- codebase_community.users: Location: 71% empty or null; placeholders '-', 'nan', 'NA', 'n/a'
- codebase_community.posts: Tags: 54% empty or null; values that may name one thing: 1155 with a qualifier or a leading year added ('<variance-covariance>' / '<variance><covariance>', '<chi-squared>' / '<chi-squared><p-value>', '<hypothesis-testing><confidence-interva
- codebase_community.tags: TagName: placeholders 'na', 'missing'; written several ways: 'bayesian' (53%), 'open-source' (40%), 'k-nearest-neighbour' (5%)
- codebase_community.comments: UserDisplayName: 98% empty or null; written several ways: 'user28' (70%), 'Pete' (20%), 'Willie Wong' (6%)
- codebase_community.posthistory: Text: placeholders '[{"Id":919,"DisplayName":"whuber"}]'; free text (median 235 characters)
- debit_card_specializing.gasstations: Country: only 0% of values are numbers; the rest are text like 'CZE'
- european_football_2.team: team_short_name: placeholders 'NAN'
- european_football_2.player: player_name: values that may name one thing: 9 one character apart ('Aaron Lennon' / 'Aaron Lennox', 'Adama Coulibaly' / 'Adamo Coulibaly', 'Carles Martinez' / 'Carlos Martinez') - decide which are one entity before grouping
- european_football_2.player_attributes: attacking_work_rate: placeholders 'None' (2%); values 'medium', 'high', 'low', 'None', 'norm', 'y', 'le', 'stoc'
- formula_1.drivers: driverRef: written several ways: 'hamilton' (92%), 'piquet_jr' (8%)
- formula_1.circuits: circuitRef: written several ways: 'sepang' (86%), 'magny_cours' (11%)
- formula_1.circuits: country: only 0% of values are numbers; the rest are text like 'Malaysia'
- formula_1.races: url: written several ways: 'http://en.wikipedia.org/wiki/2' (88%), 'http://en.wikipedia.org/wiki/2' (10%)
- formula_1.results: positionText: written several ways: '3' (52%), 'R' (48%)
- formula_1.results: time: 78% empty or null; written several ways: '+38.450' (47%), '+1:10.041' (29%), '1:31:06.970' (23%)
- formula_1.constructors: constructorRef: written several ways: 'mclaren' (73%), 'behra-porsche' (16%), 'bmw_sauber' (6%)
- student_club.major: major_id: written several ways: 'rec0Eanv576RhQllI' (34%), 'rec09LedkREyskCNv' (26%), 'rec06DF6vZ1CyPKpc' (17%), 'recQnMxnArCAuivlq' (7%)
- student_club.member: member_id: written several ways: 'rec28ORZgcm1dtqBZ' (30%), 'rec2a03QXbFQAUZ7X' (18%), 'rec75vvFxgYtHmqxY' (18%), 'rec1x5zBFIqoOuPW8' (9%)
- student_club.member: last_name: written several ways: 'Sanders' (94%), 'O'Reilly' (6%)
- student_club.member: email: written several ways: 'angela.sanders@lpu.edu' (94%), 'dean.o'reilly@lpu.edu' (6%)
- student_club.attendance: link_to_event: written several ways: 'rec5XDvJLyxDsGZWc' (31%), 'rec2N69DMcrqN9PJC' (22%), 'recIuIXdbLe5j5vCA' (21%), 'reciRZdAqNIKuMC96' (12%)
- student_club.attendance: link_to_member: written several ways: 'recP6DJPyi5donvXL' (32%), 'recD078PnS3x2doBe' (20%), 'recTjHY5xXhvkCdVT' (20%), 'recQaxyXBQG5BBtD0' (9%)
- student_club.event: event_id: written several ways: 'rec0dZPcWXF0QjNnE' (36%), 'rec0akZnLLpGUloLH' (29%), 'rec180D2MI4EpckHy' (14%), 'receBpqENOUMQYsIP' (7%)
- student_club.income: income_id: written several ways: 'recQbFmQX2KuVppds' (31%), 'rec7f5XMQZexgtQJo' (28%), 'recMCFQxAiJXxrbsG' (17%), 'rec0s9ZrO15zhzUeE' (14%)
- student_club.income: link_to_member: written several ways: 'reccW7q1KkhSKZsea' (30%), 'recTjHY5xXhvkCdVT' (18%), 'recL94zpn6Xh6kQii' (15%), 'rec3pH4DxMcWHMRB7' (12%)
- student_club.zip_code: county: only 0% of values are numbers; the rest are text like 'Anasco Municipio'; values that may name one thing: 50 with a qualifier or a leading year added ('Alexandria City' / 'Alexandria city', 'Baltimore City' / 'Baltimore city', 'Bris
- student_club.budget: budget_id: only 0% of values are numbers; the rest are text like 'rec0QmEc3cSQFQ6V2'; written several ways: 'recKZxqNPPZgtnR0P' (33%), 'rec33PFqxLtnp80RJ' (29%), 'rec1bG6HSft7XIvTP' (15%), 'recRQdaiKCxFAlPCy' (12%)
- student_club.budget: link_to_event: written several ways: 'recggMW2eyCYceNcy' (31%), 'recI43CzsZ0Q625ma' (25%), 'recJ4Witp9tpjaugn' (21%), 'rec2mJrCofveboaz6' (8%)
- student_club.expense: expense_id: written several ways: 'rec4Zg7WEmfiHXcnC' (25%), 'recBqNAd2axwvbSUd' (22%), 'rec1nIjoZKTYayqZ6' (16%), 'rec017x6R3hQqkLAo' (9%)
- student_club.expense: link_to_budget: only 0% of values are numbers; the rest are text like 'recvKTAWAFKkVNnXQ'; written several ways: 'recsI0IzpUuxl2bPh' (28%), 'recy8KY5bUdzF81vv' (25%), 'recTUGXxhTaFZ2qkg' (19%), 'recvKTAWAFKkVNnXQ' (16%)
- superhero.superhero: full_name: 16% empty or null; placeholders '-' (17%); values that may name one thing: 1 one character apart ('Kevin Sidney' / 'Kevin Sydney') - decide which are one entity before grouping
- superhero.colour: colour: written several ways: 'Amber' (57%), 'Black/Blue' (37%), 'No Colour' (6%)
- superhero.race: race: placeholders '-' (2%)
- superhero.gender: gender: placeholders 'N/A' (33%)
- superhero.alignment: alignment: placeholders 'N/A' (25%)
- thrombosis_prediction.patient: Admission: placeholders '-' (58%); values '-', '+', '+('
- thrombosis_prediction.laboratory: U-PRO: 31% empty or null; placeholders '-' (29%); written several ways: '0' (48%), 'TR' (9%)
- thrombosis_prediction.laboratory: CRP: 18% empty or null; placeholders '-' (25%)
- thrombosis_prediction.laboratory: RA: 77% empty or null; placeholders '-' (14%); values '-', '+', '2+', '+-'
- thrombosis_prediction.examination: KCT: 80% empty or null; placeholders '-' (14%); values '-', '+'
- thrombosis_prediction.examination: RVVT: 80% empty or null; placeholders '-' (13%); values '-', '+'
- thrombosis_prediction.examination: LAC: 76% empty or null; placeholders '-' (15%); values '-', '+'
- toxicology.bond: bond_type: placeholders '-' (84%); values '-', '=', '#'
- toxicology.atom: element: placeholders 'na'
- toxicology.molecule: label: placeholders '-' (56%); values '-', '+'

## Warnings on the gold SQL (read each: false alarm, or a wrong gold SQL?)

- card_games q397 (moderate): filter_values:cards.availability:mtgopaper
  - Your filter on cards.availability = 'mtgo,paper' keeps 25459 rows. 4609 rows hold 'mtgo,paper' as one item of a longer value (for example 'arena,mtgo,paper'). Match it as an item of the value (split the list, or LIKE).
  - question: What is the mana cost of cards with a normal layout, a 2003 frame version, with a black border color, and available in paper and mtgo?
  - evidence: available in paper and mtgo refers to availability = 'mtgo,paper'; frameVersion = 2003;borderColor = 'black'
  - gold: SELECT manaCost FROM cards WHERE availability = 'mtgo,paper' AND borderColor = 'black' AND frameVersion = 2003 AND layout = 'normal'
- card_games q408 (moderate): keyword_scope:rulings
  - Your test for 'triggered ability' on rulings.text keeps 5269 entities. 24 other rulings entities mention 'triggered ability' in cards.originalText (linked by id) but not in text (for example '10356', '10555'). Decide whether the category the question asks about can be stated in cards, and include those entities if so; otherwise say why the test on text is enough.
  - question: How many unknown power cards contain info about the triggered ability
  - evidence: unknown power cards refers to power is null or power = '*';contain info about the triggered ability refers to text contains 'triggered ability'
  - gold: SELECT Count(DISTINCT T1.id) FROM cards AS T1 INNER JOIN rulings AS T2 ON T1.uuid = T2.uuid WHERE (T1.power IS NULL OR T1.power = '*') AND T2.text LIKE '%triggered ability%'
- card_games q412 (moderate): filter_values:cards.types:creature
  - Your filter on cards.types = 'Creature' keeps 24229 rows. 1880 rows hold 'Creature' as one item of a longer value (for example 'Artifact,Creature'). Match it as an item of the value (split the list, or LIKE).
  - question: What is the foreign name of the card in French of type Creature, normal layout and black border color, by artist Matthew D. Wilson?
  - evidence: in French refers to language = 'French'; black border color refers to borderColor = 'black'
  - gold: SELECT name FROM foreign_data WHERE uuid IN ( SELECT uuid FROM cards WHERE types = 'Creature' AND layout = 'normal' AND borderColor = 'black' AND artist = 'Matthew D. Wilson' ) AND language = 'French'
- codebase_community q533 (simple): date_parse:sql:users.lastaccessdate
  - Your filter on users.LastAccessDate keeps 4941 rows. 5146 rows have a date from 2014-09-01 to ... once the values are parsed: the filter misses 205 of them (for example '2014-09-01 00:14:20.0'). LastAccessDate holds times of day. On parsed dates your query returns 5146, not 4941. Parse the dates before filtering, or state why the filter is right.
  - question: How many users last accessed the website after 2014/9/1?
  - evidence: last accessed after 2014/9/1 refers to LastAccessDate > '2014-09-01'
  - gold: SELECT COUNT(Id) FROM users WHERE date(LastAccessDate) > '2014-09-01'
- codebase_community q533 (simple): open:users.lastaccessdate
  - Your answer rests on the filter of step 1 on users.LastAccessDate, which misses 205 rows. No later step parsed the dates. Redo the filter on parsed dates before answering, or state why the answer does not depend on it.
  - question: How many users last accessed the website after 2014/9/1?
  - evidence: last accessed after 2014/9/1 refers to LastAccessDate > '2014-09-01'
  - gold: SELECT COUNT(Id) FROM users WHERE date(LastAccessDate) > '2014-09-01'
- codebase_community q586 (challenging): keyword_scope:posts
  - Your test for 'variance' on posts.Title keeps 1383 entities. 500 other posts entities mention 'variance' in comments.Text (linked by Id) but not in Title (for example 'Need to find correlation between two entities', 'Classifying spectra'). Decide whether the category the question asks about can be stated in comments, and include those entities if so; otherwise say why the test on Title is enough.
  - question: Which user added a bounty amount of 50 to the post title mentioning variance?
  - evidence: bounty amount of 50 refers to BountyAmount = 50; user refers to DisplayName; title mentioning variance refers to Title include 'variance'
  - gold: SELECT T3.DisplayName, T1.Title FROM posts AS T1 INNER JOIN votes AS T2 ON T1.Id = T2.PostId INNER JOIN users AS T3 ON T3.Id = T2.UserId WHERE T2.BountyAmount = 50 AND T1.Title LIKE '%variance%'
- codebase_community q672 (moderate): filter_values:users.location:unitedkingdom
  - Your filter on users.Location = 'United Kingdom' keeps 209 rows. 655 rows hold 'United Kingdom' as one item of a longer value (for example 'London, United Kingdom'). Match it as an item of the value (split the list, or LIKE).
  - question: Among the users located in United Kingdom, how many users whose post have a total favorite amount of 4 or more?
  - evidence: favorite amount of 4 or more refers to FavoriteCount > = 4; Location = 'United Kingdom';
  - gold: SELECT COUNT(T1.Id) FROM users AS T1 INNER JOIN posts AS T2 ON T1.Id = T2.OwnerUserId WHERE T1.Location = 'United Kingdom' AND T2.FavoriteCount >= 4
- codebase_community q685 (moderate): filter_values:posthistory.text:computergamedatasets
  - Your filter on postHistory.Text = 'Computer Game Datasets' keeps 1 rows. 1 more row holds a value that differs from 'Computer Game Datasets' only in case (for example 'Computer game datasets'); 1 rows hold 'Computer Game Datasets' as one item of a longer value (for example 'I have been looking for computer game datasets, but so far I've only been able t'). With those rows included your query retur
  - question: Identify the total views on the post 'Computer Game Datasets'. Name the user who posted it last time.
  - evidence: total views refer to ViewCount; Name the user refers to DisplayName; post 'Computer Game Datasets' refers to Text = 'Computer Game Datasets';
  - gold: SELECT T2.ViewCount, T3.DisplayName FROM postHistory AS T1 INNER JOIN posts AS T2 ON T1.PostId = T2.Id INNER JOIN users AS T3 ON T2.LastEditorUserId = T3.Id WHERE T1.Text = 'Computer Game Datasets'
- student_club q1401 (moderate): filter_values:expense.expense_description:posters
  - Your filter on expense.expense_description = 'Posters' keeps 6 rows. 1 rows hold 'Posters' as one item of a longer value (for example 'Post Cards, Posters'). Match it as an item of the value (split the list, or LIKE).
  - question: Indicate the cost of posters for 'September Speaker' event.
  - evidence: 'Posters' is the expense description; 'September Speaker' is an event name
  - gold: SELECT T3.cost FROM event AS T1 INNER JOIN budget AS T2 ON T1.event_id = T2.link_to_event INNER JOIN expense AS T3 ON T2.budget_id = T3.link_to_budget WHERE T1.event_name = 'September Speaker' AND T3.expense_description = 'Posters'
- student_club q1411 (simple): answer:group_column:expense.expense_description:expense.expense_id
  - Your answer's groups (Post Cards, Posters, Pizza, Posters, Water, chips, cookies) are values of expense.expense_description. expense.expense_id names the same thing more finely and splits those rows differently (Pizza -> rec1oMgNFt7Y0G40x, recHPdtBtpThSA9lq, recILV3eykJuWc489; Posters -> rec4Zg7WEmfiHXcnC, recIudsuLiDpzK8Io, recJnyr7Z1CjAlHgA; Water, chips, cookies -> recPjEDS0hBq1saTk, recSWyiU07
  - question: State what kind of expenses that Sacha Harrison incurred?
  - evidence: kind of expenses refers to expense_description; Sacha Harrison is the full name; full name refers to first_name, last_name;
  - gold: SELECT T2.expense_description FROM member AS T1 INNER JOIN expense AS T2 ON T1.member_id = T2.link_to_member WHERE T1.first_name = 'Sacha' AND T1.last_name = 'Harrison'

"""FROZEN held-out recovery tasks, version 1. Do not edit: tests/test_recovery_measure.py checks it.

Make a version 2 in a new file instead, and keep reporting version 1 beside it.
Never read these rows while tuning capture or ranking: use development.py for that.

Every title, clue and drawing was written for this test. Text rows are
(displayed text, text of a lookalike neighbour, clue). Picture rows are
(displayed text shared with the lookalike, picture, lookalike picture, clue).
A picture is (arrangement, object, colour, background[, second object, second colour]).
"""

# Vector drawings on a 100 x 100 square. m: main colour, d: darker, l: lighter.
OBJECTS = {
    "umbrella": "C 10,10,90,90,180,360 m;L 50,50,50,88,4 #444444;A 38,78,50,94,0,180,4 #444444;L 50,10,50,4,3 #444444",
    "balloon": "E 20,4,80,68 m;P 34,60,66,60,56,76,44,76 d;R 42,82,58,94 #8a5a2b;L 44,76,44,82,2 #444444;L 56,76,56,82,2 #444444;E 40,4,60,68 l",
    "sailboat": "P 48,8,48,66,12,66 m;P 54,20,54,66,86,66 l;P 8,72,92,72,78,90,22,90 #7a4a22;L 51,6,51,72,3 #444444",
    "cactus": "O 40,10,60,92,10 m;O 14,34,26,62,6 m;R 20,52,44,62 m;O 74,24,86,54,6 m;R 56,44,80,54 m;L 50,16,50,88,2 d;R 28,88,72,98 #b5652b",
    "mushroom": "O 38,46,62,94,8 #f3e6cf;C 8,8,92,96,180,360 m;E 26,22,40,36 #ffffff;E 52,14,66,28 #ffffff;E 66,34,78,46 #ffffff",
    "fish": "E 14,26,76,74 m;P 70,50,96,24,96,76 d;E 26,40,34,48 #ffffff;E 28,42,33,47 #111111;P 42,28,58,28,50,12 d",
    "key": "E 6,30,46,70 m;E 18,42,34,58 b;R 44,45,94,55 m;R 76,55,82,70 m;R 87,55,93,66 m",
    "guitar": "E 18,52,66,98 m;E 26,34,60,66 m;E 36,60,50,74 #222222;P 46,56,54,62,88,14,82,8 #7a4a22;R 80,4,94,16 #5a3516",
    "teapot": "E 22,34,76,88 m;P 74,56,96,36,98,44,78,74 m;A 6,42,34,78,90,270,6 d;R 38,28,60,36 d;E 45,18,53,28 d",
    "rocket": "P 50,2,66,30,66,72,34,72,34,30 m;E 42,28,58,44 #cfe8ff;P 34,54,18,80,34,72 d;P 66,54,82,80,66,72 d;P 40,72,60,72,50,98 #ff9a1f",
    "snowman": "E 24,46,76,98 #ffffff;E 32,18,68,54 #ffffff;R 34,8,66,18 #222222;R 26,16,74,21 #222222;P 50,34,50,40,66,38 #ff8a1f;E 42,28,46,32 #111111;E 54,28,58,32 #111111;O 30,48,70,56,3 m",
    "bicycle": "A 4,44,44,84,0,360,4 #222222;A 56,44,96,84,0,360,4 #222222;L 24,64,42,36,5 m;L 42,36,70,36,5 m;L 70,36,76,64,5 m;L 24,64,52,64,5 m;L 52,64,70,36,5 m;L 36,30,48,30,5 #222222;L 70,36,68,24,4 m;L 62,24,76,24,4 #222222",
    "anchor": "A 40,4,60,24,0,360,5 m;R 46,22,54,90 m;R 28,32,72,40 m;A 12,38,88,94,10,170,8 m;P 6,58,22,62,10,76 m;P 94,58,78,62,90,76 m",
    "crown": "P 10,80,10,26,32,54,50,16,68,54,90,26,90,80 m;R 10,80,90,90 d;E 44,62,56,74 #d02040;E 22,64,32,74 #2060d0;E 68,64,78,74 #2060d0",
    "candle": "R 38,40,62,92 m;L 50,40,50,30,3 #222222;P 50,6,60,24,50,34,40,24 #ffb020;P 50,16,55,25,50,31,45,25 #fff0a0;R 22,90,78,97 #7a7a7a",
    "butterfly": "E 6,10,48,54 m;E 52,10,94,54 m;E 16,50,48,88 d;E 52,50,84,88 d;O 46,16,54,88,4 #222222;L 49,16,38,4,2 #222222;L 51,16,62,4,2 #222222;E 20,24,34,40 l;E 66,24,80,40 l",
    "windmill": "P 38,96,62,96,57,40,43,40 m;P 50,38,42,4,56,4 #f7f7f7;P 50,38,88,28,88,42 #f7f7f7;P 50,38,58,74,44,74 #f7f7f7;P 50,38,12,46,12,32 #f7f7f7;E 46,34,54,42 #333333;R 46,80,54,96 #333333",
    "pear": "E 22,42,78,98 m;E 34,14,66,62 m;L 50,16,56,3,4 #6b4220;E 56,4,78,14 #3f9b45",
    "padlock": "A 28,8,72,64,180,360,9 #777777;L 32,36,32,50,9 #777777;L 68,36,68,50,9 #777777;O 18,46,82,94,8 m;E 44,60,56,72 #222222;P 47,70,53,70,56,84,44,84 #222222",
    "lighthouse": "P 38,28,62,28,70,94,30,94 #f7f7f7;P 36,44,64,44,66,58,34,58 m;P 32,72,68,72,70,86,30,86 m;R 38,14,62,28 #ffe07a;P 34,14,66,14,50,2 d;R 20,94,80,99 #666666",
    "ladder": "L 30,4,22,96,6 m;L 70,4,78,96,6 m;L 29,18,71,18,5 d;L 28,34,72,34,5 d;L 27,50,73,50,5 d;L 25,66,75,66,5 d;L 24,82,76,82,5 d",
    "kite": "P 50,2,82,36,50,78,18,36 m;P 50,2,82,36,50,36 l;P 50,78,18,36,50,36 d;L 50,78,42,86,2 #444444;L 42,86,56,92,2 #444444;L 56,92,46,99,2 #444444",
    "igloo": "C 8,20,92,120,180,360 m;C 36,46,64,96,180,360 #22334a;L 14,54,86,54,2 #8fb4cc;L 24,38,76,38,2 #8fb4cc;L 50,20,50,46,2 #8fb4cc;R 0,70,100,74 #ffffff",
    "octopus": "E 24,6,76,58 m;A 4,40,34,92,350,200,7 m;A 24,46,48,98,340,190,7 m;A 52,46,76,98,350,200,7 m;A 66,40,96,92,340,190,7 m;E 36,28,46,40 #ffffff;E 54,28,64,40 #ffffff;E 39,32,44,38 #111111;E 57,32,62,38 #111111",
}

COLOURS = {"red": "#d8232f", "blue": "#2257d6", "green": "#1f9a48", "yellow": "#f2c21a", "purple": "#7a3bc2",
           "orange": "#f07a1c", "pink": "#ee6fa8", "white": "#f4f4f4", "black": "#1b1b1b", "brown": "#8b5527",
           "turquoise": "#22b5b0", "grey": "#8d949c",
           "sky": "#bfe0f7", "sand": "#efe0bd", "night": "#141a38", "mint": "#cfeedd", "rose": "#f8d5dc",
           "paper": "#f6f3ea", "slate": "#39424f", "lilac": "#ded3f2"}

# What was shown a moment before each session: a video that was really played.
ANCHORS = {
    ("youtube", "en"): ["How glaciers carve a valley", "Restoring a wooden canoe", "The secret life of bees"],
    ("youtube", "fr"): ["Comment naît un volcan sous la mer", "Restaurer une vieille horloge", "La vie secrète des hérissons"],
    ("x", "en"): ["Why bridges hum in the wind", "Cooking over an open fire", "A history of paper maps"],
    ("x", "fr"): ["Pourquoi les dunes chantent", "Construire un four à pain", "Une histoire des phares bretons"],
}

# Three sessions for each site and language; each holds one task of every kind.
TEXT = {
    ("youtube", "en"): {
        "partial": [
            ("I rebuilt a 1970s cassette deck with parts from three broken ones", "I repaired a 1970s record player with parts from the attic", "cassette deck made out of broken ones"),
            ("Why Dutch cyclists never wait at this junction", "Why Danish drivers always wait at this junction", "that junction where cyclists never wait"),
            ("Growing saffron on a balcony: the honest numbers", "Growing basil on a balcony: the easy way", "saffron balcony honest"),
        ],
        "wrong_word": [
            ("Sleeping one night inside a transparent mountain pod", "Sleeping one night inside a restored railway carriage", "a night in that transparent mountain tent"),
            ("The clockmaker who repairs tower bells by ear", "The gardener who repairs stone walls by hand", "clockmaker who repairs all the church bells by ear"),
            ("Eleven knots every beginner sailor should practise", "Eleven stretches every beginner runner should practise", "twelve knots a beginner fisherman should practise"),
        ],
        "typo": [
            ("Kintsugi for beginners: mending a bowl with gold", "Origami for beginners: folding a crane from foil", "kintsuji mending bowl"),
            ("Bioluminescent plankton filmed from a kayak", "Migrating salmon filmed from a footbridge", "bioluminscent plancton kayak"),
            ("Marquetry with a scalpel and tea-stained veneer", "Calligraphy with a feather and home-made ink", "marketry scalpel vener"),
        ],
        "nearby": [
            ("A beginner's sourdough that survives a busy week", "A beginner's focaccia that survives a busy week", "the sourdough video I saw right after the video about glaciers"),
            ("Tiny workshop tour: nine square metres", "Tiny kitchen tour: nine square metres", "the workshop tour I saw right after the canoe video"),
            ("Learning to whistle with two fingers", "Learning to juggle with three lemons", "the whistle video that appeared just after the video about bees"),
        ],
        "other_language": [
            ("How to sharpen a kitchen knife on a stone", "How to season an iron pan on a stove", "aiguiser un couteau de cuisine"),
            ("The abandoned railway tunnel full of cheese", "The abandoned water tower full of books", "le tunnel ferroviaire abandonné rempli de fromage"),
            ("Teaching my grandmother to surf at seventy", "Teaching my nephew to drive at seventeen", "ma grand-mère apprend le surf"),
        ],
    },
    ("youtube", "fr"): {
        "partial": [
            ("J'ai réparé un juke-box resté trente ans dans une grange", "J'ai repeint un tracteur resté vingt ans dans un champ", "le juke-box oublié trente ans"),
            ("Pourquoi ce village éteint ses lampadaires à minuit pile", "Pourquoi cette ville allume ses fontaines à midi pile", "le village avec ses lampadaires coupés à minuit"),
            ("Cultiver des pleurotes dans du marc de café", "Cultiver des radis dans une vieille gouttière", "pleurotes marc café chez soi"),
        ],
        "wrong_word": [
            ("Une nuit dans la cabane suspendue la plus haute du Jura", "Une nuit dans le refuge gardé le plus isolé du Vercors", "nuit dans une cabane suspendue des Vosges"),
            ("Le luthier qui choisit son épicéa à la pleine lune", "Le sellier qui choisit son cuir à la bougie", "un luthier choisit son érable selon la pleine lune"),
            ("Dix nœuds de foulard expliqués lentement", "Dix pas de danse expliqués lentement", "dix nœuds de cravate, expliqués très lentement"),
        ],
        "typo": [
            ("Vannerie sauvage : tresser le noisetier sans outil", "Poterie sauvage : cuire l'argile sans four", "vanerie noisetié tresser"),
            ("Spéléologie : le siphon où personne ne parle", "Parapente : le col où personne ne vole", "spéléolgie siphon"),
            ("Ébénisterie : une queue d'aronde au ciseau", "Ferronnerie : une volute à la forge", "ébénistrie queue d'arronde"),
        ],
        "nearby": [
            ("Un potager debout pour ceux qui ont mal au dos", "Un poulailler debout pour ceux qui ont peu de place", "la vidéo du potager vue juste après la vidéo sur le volcan"),
            ("Visite d'un bateau-atelier de huit mètres", "Visite d'une roulotte-atelier de huit mètres", "la visite du bateau vue juste après la vidéo sur l'horloge"),
            ("Apprendre à siffler avec une feuille", "Apprendre à jongler avec des noix", "la vidéo pour siffler apparue juste après la vidéo sur les hérissons"),
        ],
        "other_language": [
            ("Fabriquer une étagère sans vis ni colle", "Fabriquer une bougie sans moule ni mèche", "building a shelf without screws or glue"),
            ("Le facteur qui livre le courrier en barque", "Le boulanger qui livre le pain en vélo", "the postman delivering mail by boat"),
            ("Traverser la Corse à pied avec un âne", "Traverser la Bretagne à cheval avec un chien", "crossing Corsica on foot with a donkey"),
        ],
    },
    ("x", "en"): {
        "partial": [
            ("Our library now lends telescopes. The waiting list is longer than for any novel, and I could not be happier.", "Our library now lends board games. The shelf is emptier than ever, and I could not be happier.", "library telescopes waiting list"),
            ("Small discovery: the lift in our building plays birdsong between the fourth and fifth floor. Nobody knows who installed it.", "Small discovery: the stairs in our building count your steps out loud. Nobody knows who installed it.", "a lift playing birdsong"),
            ("I timed it. Peeling garlic under warm water saves eleven seconds a clove and one argument a week.", "I timed it. Slicing onions near a fan saves nine tears a bulb and one argument a week.", "garlic warm water seconds saved"),
        ],
        "wrong_word": [
            ("The museum guard told me the painting was hung upside down for nine years before a child noticed.", "The museum guide told me the statue was dusted every morning for nine years before anyone noticed.", "painting hung upside down nine years until a tourist noticed"),
            ("We replaced the office alarm with a cello recording. People now leave the building smiling.", "We replaced the office coffee with barley tea. People now leave the kitchen frowning.", "office alarm replaced with a violin recording"),
            ("My neighbour labels his compost by season. Autumn 2024 is apparently an excellent vintage.", "My neighbour labels his jam by mood. Tuesday morning is apparently an excellent flavour.", "a neighbour who labels compost by month, vintage"),
        ],
        "typo": [
            ("Today I learned that a group of porcupines is called a prickle, and my whole week improved.", "Today I learned that a group of flamingos is called a flamboyance, and my whole week improved.", "porcupins prickel"),
            ("The apprenticeship letter arrived. I start as a stonemason on Monday, aged forty-six.", "The acceptance letter arrived. I start as a florist on Monday, aged fifty-one.", "aprenticeship stonemasson"),
            ("Someone knitted a scarf for the roundabout sculpture and the council voted to keep it.", "Someone painted a face on the roundabout boulder and the council voted to clean it.", "knited scarf roundabot"),
        ],
        "nearby": [
            ("Field recording tip: put the microphone inside a woollen sock and forget about the wind.", "Field sketching tip: put the pencils inside a woollen sock and forget about the case.", "the recording tip I saw right after the video about bridges"),
            ("Unpopular opinion: soup is better on the second day, and best on the third.", "Unpopular opinion: salad is better on the first day, and gone on the second.", "the soup post I saw right after the video about cooking over a fire"),
            ("I drew every door on my street. Number twelve asked for a copy.", "I drew every tree on my street. Number twelve asked for a frame.", "the post about doors just after the video on paper maps"),
        ],
        "other_language": [
            ("A lighthouse keeper's diary was found behind our kitchen wall during the renovation.", "A train driver's jacket was found behind our garage wall during the renovation.", "le journal d'un gardien de phare trouvé derrière un mur"),
            ("The night bus driver reads poetry at every red light. The whole back row applauds.", "The morning tram driver tells riddles at every stop. The whole front row groans.", "le chauffeur du bus de nuit lit de la poésie"),
            ("We taught the parrot to say thank you and now he negotiates.", "We taught the puppy to ring a bell and now he insists.", "un perroquet qui dit merci"),
        ],
    },
    ("x", "fr"): {
        "partial": [
            ("La mairie prête désormais des échelles pour cueillir les cerises des arbres publics. File d'attente jusqu'au pont.", "La mairie prête désormais des bottes pour traverser le marché inondé. File d'attente jusqu'au pont.", "la mairie prête des échelles cerises"),
            ("Petite découverte : l'horloge de la gare retarde exprès de deux minutes pour les étourdis.", "Petite découverte : le distributeur de la gare rend exprès dix centimes de trop.", "horloge de gare en retard exprès"),
            ("J'ai compté : plier les draps à deux évite quatorze soupirs et une dispute par mois.", "J'ai compté : cuisiner la veille évite neuf soupirs et une commande par semaine.", "plier les draps soupirs"),
        ],
        "wrong_word": [
            ("Le gardien du square connaît le prénom de chaque pigeon et refuse d'expliquer comment.", "Le gardien du parking connaît la plaque de chaque voiture et refuse d'expliquer comment.", "le gardien qui connaît chaque canard du square par son prénom"),
            ("Nous avons remplacé la sonnerie du collège par un accordéon. Les retards ont disparu.", "Nous avons remplacé la cantine du collège par un potager. Les restes ont disparu.", "au collège, la sonnerie remplacée par un piano"),
            ("Ma voisine date ses confitures en vers. L'abricot de juillet rime avec merveille.", "Ma voisine range ses épices par humeur. Le cumin du lundi rime avec sommeil.", "une voisine date ses compotes en vers"),
        ],
        "typo": [
            ("J'apprends qu'un parapluie retourné par le vent s'appelle une tulipe, et ma journée est sauvée.", "J'apprends qu'une chaussette perdue par la machine s'appelle une orpheline, et ma journée est sauvée.", "paraplui retourné tullipe"),
            ("Reconversion confirmée : je deviens tailleur de pierre lundi, à quarante-huit ans.", "Reconversion confirmée : je deviens fleuriste mardi, à trente-neuf ans.", "reconvertion tailleur piere"),
            ("Quelqu'un a tricoté un bonnet à la statue du rond-point et tout le quartier l'a adopté.", "Quelqu'un a peint une moustache à la statue du lycée et tout le quartier l'a grondé.", "tricotté bonet statue"),
        ],
        "nearby": [
            ("Astuce de preneur de son : glissez le micro dans une chaussette de laine.", "Astuce de dessinateur : glissez les fusains dans une chaussette de laine.", "l'astuce de son vue juste après la vidéo sur les dunes"),
            ("Avis impopulaire : le gratin est meilleur froid, debout, devant le frigo.", "Avis impopulaire : la quiche est meilleure tiède, assis, devant la fenêtre.", "le message sur le gratin vu juste après la vidéo du four à pain"),
            ("J'ai dessiné toutes les portes de ma rue. Le numéro sept veut un tirage.", "J'ai dessiné tous les chats de ma rue. Le numéro sept veut un tirage.", "le message sur les portes juste après la vidéo sur les phares"),
        ],
        "other_language": [
            ("Le carnet d'une institutrice de 1911 dormait sous le plancher de notre salon.", "La montre d'un cheminot de 1923 dormait sous le plancher de notre salon.", "a schoolteacher's notebook hidden under the floor"),
            ("Le conducteur du dernier métro raconte une blague à chaque station.", "Le vendeur du premier marché chante une chanson à chaque client.", "the last subway driver tells a joke at every station"),
            ("Notre chèvre a appris à ouvrir le portail et refuse de le refermer.", "Notre chien a appris à ouvrir le frigo et refuse de le refermer.", "a goat that learned to open the gate"),
        ],
    },
}

PICTURES = {
    ("youtube", "en"): {
        "colour": [
            ("Weekly build log", ("one", "umbrella", "red", "sky"), ("one", "umbrella", "green", "sky"), "a red umbrella"),
            ("Slow Sunday, part four", ("one", "teapot", "yellow", "slate"), ("one", "teapot", "purple", "slate"), "the yellow teapot on a dark background"),
            ("Questions from last month", ("one", "guitar", "blue", "sand"), ("one", "guitar", "orange", "sand"), "a blue guitar"),
        ],
        "layout": [
            ("What we learned this season", ("grid", "crown", "yellow", "night"), ("one", "crown", "yellow", "night"), "lots of small crowns in a grid"),
            ("Behind the scenes", ("split", "fish", "orange", "mint", "key", "grey"), ("split", "fish", "orange", "mint", "candle", "red"), "a picture split in two, a fish on the left and a key on the right"),
            ("Before we begin", ("corner", "balloon", "red", "sky"), ("one", "balloon", "red", "sky"), "a tiny red hot air balloon in the corner of an empty sky"),
        ],
        "text_free": [
            ("Episode 14", ("one", "lighthouse", "red", "sky"), ("one", "windmill", "brown", "sky"), "a lighthouse with red stripes"),
            ("Episode 27", ("one", "octopus", "purple", "turquoise"), ("one", "butterfly", "orange", "mint"), "a purple octopus"),
            ("Episode 31", ("one", "cactus", "green", "sand"), ("one", "pear", "green", "sand"), "a cactus in a pot"),
        ],
        "crop": [
            ("Live session replay", ("scene", "anchor", "blue", "rose", "mushroom", "red"), ("scene", "ladder", "brown", "rose", "kite", "red"), None),
            ("Monday notes", ("scene", "rocket", "white", "slate", "igloo", "white"), ("scene", "candle", "white", "slate", "pear", "yellow"), None),
            ("An open conversation", ("scene", "bicycle", "green", "paper", "padlock", "orange"), ("scene", "sailboat", "green", "paper", "crown", "orange"), None),
        ],
    },
    ("youtube", "fr"): {
        "colour": [
            ("Journal de la semaine", ("one", "butterfly", "blue", "paper"), ("one", "butterfly", "red", "paper"), "un papillon bleu"),
            ("Dimanche calme, partie deux", ("one", "padlock", "pink", "slate"), ("one", "padlock", "green", "slate"), "le cadenas rose sur fond sombre"),
            ("Vos questions du mois", ("one", "sailboat", "orange", "sky"), ("one", "sailboat", "purple", "sky"), "un bateau à voile orange"),
        ],
        "layout": [
            ("Ce que la saison nous apprend", ("grid", "mushroom", "red", "mint"), ("one", "mushroom", "red", "mint"), "plein de petits champignons alignés en grille"),
            ("Dans les coulisses", ("split", "candle", "purple", "sand", "umbrella", "blue"), ("split", "candle", "purple", "sand", "fish", "green"), "une image coupée en deux, une bougie à gauche et un parapluie à droite"),
            ("Avant de commencer", ("corner", "kite", "yellow", "sky"), ("one", "kite", "yellow", "sky"), "un tout petit cerf-volant jaune dans le coin d'un ciel vide"),
        ],
        "text_free": [
            ("Épisode 12", ("one", "snowman", "red", "night"), ("one", "candle", "white", "night"), "un bonhomme de neige la nuit"),
            ("Épisode 19", ("one", "bicycle", "red", "mint"), ("one", "ladder", "red", "mint"), "un vélo rouge"),
            ("Épisode 33", ("one", "windmill", "brown", "lilac"), ("one", "lighthouse", "blue", "lilac"), "un moulin à vent"),
        ],
        "crop": [
            ("Rediffusion du direct", ("scene", "teapot", "green", "lilac", "key", "yellow"), ("scene", "pear", "green", "lilac", "anchor", "yellow"), None),
            ("Notes du lundi", ("scene", "cactus", "green", "night", "crown", "yellow"), ("scene", "balloon", "green", "night", "fish", "yellow"), None),
            ("Conversation libre", ("scene", "octopus", "orange", "sky", "umbrella", "purple"), ("scene", "guitar", "orange", "sky", "igloo", "white"), None),
        ],
    },
    ("x", "en"): {
        "colour": [
            ("Finished at last.", ("one", "kite", "purple", "sand"), ("one", "kite", "green", "sand"), "a purple kite"),
            ("Guess where this is.", ("one", "candle", "blue", "paper"), ("one", "candle", "orange", "paper"), "a blue candle"),
            ("No comment needed.", ("one", "rocket", "green", "night"), ("one", "rocket", "pink", "night"), "a green rocket at night"),
        ],
        "layout": [
            ("Trying something new today.", ("row", "pear", "green", "paper"), ("one", "pear", "green", "paper"), "three pears in a row"),
            ("Second attempt.", ("ring", "butterfly", "pink", "slate"), ("grid", "butterfly", "pink", "slate"), "butterflies arranged in a circle"),
            ("Still thinking about it.", ("corner", "anchor", "black", "yellow"), ("one", "anchor", "black", "yellow"), "a small black anchor in the corner of a plain yellow picture"),
        ],
        "text_free": [
            ("", ("one", "igloo", "white", "night"), ("one", "snowman", "green", "sky"), "an igloo at night"),
            ("", ("one", "ladder", "orange", "sky"), ("one", "key", "orange", "sky"), "an orange ladder"),
            ("", ("one", "fish", "blue", "sand"), ("one", "sailboat", "blue", "sand"), "a blue fish"),
        ],
        "crop": [
            ("This again.", ("scene", "guitar", "red", "mint", "balloon", "yellow"), ("scene", "teapot", "red", "mint", "rocket", "yellow"), None),
            ("One for the archive.", ("scene", "windmill", "blue", "rose", "sailboat", "green"), ("scene", "lighthouse", "blue", "rose", "bicycle", "green"), None),
            ("Late, but done.", ("scene", "mushroom", "purple", "sky", "ladder", "yellow"), ("scene", "umbrella", "purple", "sky", "padlock", "yellow"), None),
        ],
    },
    ("x", "fr"): {
        "colour": [
            ("Enfin terminé.", ("one", "crown", "pink", "slate"), ("one", "crown", "blue", "slate"), "une couronne rose"),
            ("Devinez où.", ("one", "mushroom", "blue", "sand"), ("one", "mushroom", "yellow", "sand"), "un champignon bleu"),
            ("Sans commentaire.", ("one", "key", "red", "paper"), ("one", "key", "black", "paper"), "une clé rouge"),
        ],
        "layout": [
            ("On essaie autre chose aujourd'hui.", ("row", "lighthouse", "blue", "sand"), ("one", "lighthouse", "blue", "sand"), "trois phares côte à côte"),
            ("Deuxième tentative.", ("ring", "umbrella", "yellow", "slate"), ("grid", "umbrella", "yellow", "slate"), "des parapluies jaunes disposés en cercle"),
            ("J'y pense encore.", ("corner", "octopus", "red", "paper"), ("one", "octopus", "red", "paper"), "une petite pieuvre rouge dans un coin d'une image vide"),
        ],
        "text_free": [
            ("", ("one", "teapot", "orange", "sky"), ("one", "padlock", "orange", "sky"), "une théière orange"),
            ("", ("one", "balloon", "purple", "mint"), ("one", "umbrella", "pink", "mint"), "une montgolfière violette"),
            ("", ("one", "guitar", "green", "rose"), ("one", "cactus", "green", "rose"), "une guitare verte"),
        ],
        "crop": [
            ("Encore ça.", ("scene", "pear", "yellow", "slate", "fish", "red"), ("scene", "candle", "yellow", "slate", "key", "red"), None),
            ("Pour les archives.", ("scene", "igloo", "white", "turquoise", "kite", "orange"), ("scene", "snowman", "blue", "turquoise", "ladder", "orange"), None),
            ("Tard, mais fait.", ("scene", "butterfly", "green", "sand", "anchor", "purple"), ("scene", "octopus", "green", "sand", "cactus", "purple"), None),
        ],
    },
}

FILLERS = {
    "en": ["Rain sounds and a slow fireplace", "Ranking every bench in the park", "Two hours of quiet coding", "The last ferry of the evening",
           "Packing for four days with one bag", "A chess game explained move by move", "Morning light, no talking", "An interview about patience"],
    "fr": ["Bruits de pluie et cheminée lente", "Le classement des bancs du parc", "Deux heures de code au calme", "Le dernier bac du soir",
           "Quatre jours avec un seul sac", "Une partie d'échecs coup par coup", "Lumière du matin, sans parler", "Un entretien sur la patience"],
}

# Device pixels, display scale, zoom, how long each screen is looked at (ms), how fast it scrolls (CSS px/s).
SESSIONS = {
    ("youtube", "en"): [dict(layout="shelf", size=(1920, 1080), scale=1, zoom=1, dwell=[1100, 1600, 900], speed=2600),
                        dict(layout="results", size=(1920, 1080), scale=1.25, zoom=1, dwell=[900, 1300, 2000], speed=3400),
                        dict(layout="beside", size=(2160, 1350), scale=1.5, zoom=1, dwell=[1000, 1500], speed=2000)],
    ("youtube", "fr"): [dict(layout="results", size=(1600, 900), scale=1, zoom=0.9, dwell=[1200, 900, 1700], speed=2600),
                        dict(layout="beside", size=(1920, 1080), scale=1, zoom=1.1, dwell=[1000, 1400], speed=3000),
                        dict(layout="shelf", size=(2560, 1440), scale=1.5, zoom=1, dwell=[900, 1500, 1200], speed=3800)],
    ("x", "en"): [dict(layout="timeline", size=(1920, 1080), scale=1, zoom=1, dwell=[900, 1400, 1100], speed=3000),
                  dict(layout="night", size=(1920, 1200), scale=1.25, zoom=1, dwell=[1000, 1300], speed=3600),
                  dict(layout="quotes", size=(1600, 900), scale=1, zoom=0.8, dwell=[1100, 900], speed=2400)],
    ("x", "fr"): [dict(layout="night", size=(1920, 1080), scale=1, zoom=1.1, dwell=[1000, 1200], speed=3000),
                  dict(layout="quotes", size=(2560, 1440), scale=1.5, zoom=1, dwell=[900, 1500], speed=2600),
                  dict(layout="timeline", size=(1920, 1080), scale=1.25, zoom=0.9, dwell=[1200, 1000], speed=3600)],
}

# Never displayed anywhere. The first list is asked in words, the second with a picture.
ABSENT = ["a submarine under the ice", "how to tune a harpsichord", "the giraffe wearing a bow tie", "beekeeping on a cargo ship",
          "a green dinosaur skeleton", "the post about a haunted elevator", "a plate of sushi", "tax advice for circus owners",
          "un sous-marin sous la glace", "accorder un clavecin", "la girafe avec un nœud papillon", "élever des abeilles sur un cargo",
          "un squelette de dinosaure vert", "le message sur un ascenseur hanté", "un plat de sushis", "conseils fiscaux pour un cirque"]
ABSENT_PICTURES = [("scene", "ladder", "pink", "sand", "candle", "black"), ("one", "anchor", "orange", "mint"),
                   ("ring", "key", "blue", "paper"), ("scene", "crown", "red", "sky", "igloo", "pink"),
                   ("one", "windmill", "red", "night"), ("row", "cactus", "purple", "paper"),
                   ("scene", "pear", "red", "night", "bicycle", "yellow"), ("grid", "rocket", "orange", "sky")]

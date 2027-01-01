"""Development recovery tasks: read, debug and tune with these. Same format as held_out.py,
with other subjects, sentences, drawings and page layouts."""

OBJECTS = {
    "sun": "L 50,2,50,98,4 m;L 2,50,98,50,4 m;L 16,16,84,84,4 m;L 84,16,16,84,4 m;E 24,24,76,76 m",
    "tree": "R 43,56,57,96 #7a4a22;E 16,26,60,68 m;E 40,26,84,68 m;E 26,4,74,52 m",
    "car": "P 24,46,36,24,68,24,82,46 m;P 34,44,40,30,50,30,50,44 #cfe8ff;P 54,44,54,30,65,30,73,44 #cfe8ff;O 6,44,94,70,8 m;E 18,58,40,80 #222222;E 62,58,84,80 #222222",
    "cup": "O 20,30,68,86,8 m;A 58,40,88,72,270,90,6 m;R 12,88,78,93 d;L 34,22,38,8,3 #9a9a9a;L 50,22,54,8,3 #9a9a9a",
    "star": "P 50,4,62,38,98,38,69,59,80,94,50,73,20,94,31,59,2,38,38,38 m",
    "flower": "R 47,50,53,98 #3f9b45;E 36,2,64,34 m;E 60,18,92,46 m;E 52,42,82,70 m;E 18,42,48,70 m;E 8,18,40,46 m;E 38,24,62,48 #ffd23c",
    "drum": "E 14,16,86,44 l;R 14,30,86,76 m;E 14,62,86,90 m;E 14,16,86,44 #f3ead8;L 20,2,56,26,3 #7a4a22;L 80,2,48,28,3 #7a4a22",
    "clock": "E 8,8,92,92 m;E 18,18,82,82 #ffffff;L 50,50,50,26,4 #222222;L 50,50,68,58,4 #222222;E 46,46,54,54 #222222",
    "bridge": "R 2,60,98,68 m;R 22,18,29,92 m;R 71,18,78,92 m;A 26,-20,74,58,0,180,3 d;L 2,58,25,20,3 d;L 75,20,98,58,3 d",
    "snail": "E 30,20,82,72 m;A 40,30,72,62,0,300,5 d;O 6,64,92,80,7 #d9b98a;L 14,66,8,42,3 #d9b98a;L 20,66,20,40,3 #d9b98a",
    "tent": "P 50,10,96,88,4,88 m;P 50,34,66,88,34,88 #333333;L 50,10,50,2,3 #444444",
    "cherry": "E 12,52,48,90 m;E 52,56,88,94 m;L 30,54,56,8,3 #3f7a35;L 70,58,56,8,3 #3f7a35;E 56,4,88,20 #3f9b45",
}

COLOURS = {"red": "#cf2a2a", "blue": "#2a62cf", "green": "#2a9a4c", "yellow": "#efc62a", "purple": "#7d42ba",
           "orange": "#ee7f27", "pink": "#ea75aa", "white": "#f2f2f2", "black": "#202020",
           "air": "#c9e4f4", "dusk": "#2b2445", "cream": "#f4ecd9", "leaf": "#d6ebcf", "stone": "#4a4f57"}

ANCHORS = {("youtube", "en"): ["Building a stone oven"], ("youtube", "fr"): ["La naissance des aurores boréales"],
           ("x", "en"): ["Inside a pencil factory"], ("x", "fr"): ["Les ponts suspendus du Népal"]}

TEXT = {
    ("youtube", "en"): {
        "partial": [("My grandfather's radio finally works again after forty years", "My uncle's lawnmower finally works again after two years", "grandfather radio works again")],
        "wrong_word": [("A quiet week in a cabin without electricity", "A busy week in a hostel without curtains", "a quiet month in some cabin with no internet")],
        "typo": [("Pneumatic tubes still deliver mail in this hospital", "Paper planes still deliver notes in this school", "pnumatic tubes hospitl")],
        "nearby": [("Fixing a squeaky floor in ten minutes", "Fixing a dripping tap in ten minutes", "the squeaky floor video I saw right after the video about the stone oven")],
        "other_language": [("How to cut your own hair without regret", "How to dye your own shirt without regret", "se couper les cheveux soi-même")],
    },
    ("youtube", "fr"): {
        "partial": [("Le phonographe de ma tante chante encore après soixante ans", "Le vélomoteur de mon oncle roule encore après vingt ans", "phonographe de tante, soixante ans")],
        "wrong_word": [("Une semaine silencieuse dans un monastère sans horloge", "Une semaine bruyante dans une auberge sans rideaux", "un mois de silence au monastère sans téléphone")],
        "typo": [("Hydroponie : des salades dans un placard", "Apiculture : des ruches sur un balcon", "hydropnie salade plaquard")],
        "nearby": [("Réparer une porte qui grince en dix minutes", "Réparer un robinet qui goutte en dix minutes", "la vidéo de la porte vue juste après la vidéo sur les aurores boréales")],
        "other_language": [("Apprendre à nager à l'âge adulte", "Apprendre à skier à l'âge adulte", "learning to swim as an adult")],
    },
    ("x", "en"): {
        "partial": [("The bakery on our corner now sells yesterday's bread as time travel. It works.", "The florist on our corner now sells tired roses as poetry. It works.", "yesterday's bread sold as time travel")],
        "wrong_word": [("Our dentist hums sea shanties while drilling and honestly it helps.", "Our plumber quotes old films while welding and honestly it helps.", "the dentist who hums lullabies while drilling")],
        "typo": [("Learned the word petrichor at breakfast and it rained by noon.", "Learned the word sonder at breakfast and it snowed by noon.", "petricor brekfast")],
        "nearby": [("Reminder: label the spare keys before you need them in the dark.", "Reminder: label the spare fuses before you need them in the dark.", "the keys post I saw right after the video about the pencil factory")],
        "other_language": [("The school caretaker built a chess table from a broken door.", "The school cook built a herb garden from a broken sink.", "une table d'échecs fabriquée avec une porte cassée")],
    },
    ("x", "fr"): {
        "partial": [("Le fromager du marché donne un nom à chaque meule et pleure quand il les vend.", "Le libraire du marché donne une note à chaque client et rit quand il se trompe.", "le fromager qui nomme ses meules et pleure")],
        "wrong_word": [("Notre facteur imite le hibou en arrivant et tout le chien du quartier répond.", "Notre voisin imite le coq en partant et tout le poulailler du quartier répond.", "le facteur qui imite la chouette")],
        "typo": [("Appris le mot dépaysement en cours et je suis parti le soir même.", "Appris le mot flânerie en cours et je suis rentré à pied.", "dépaisement cours partti")],
        "nearby": [("Rappel : étiquetez les clés de secours avant d'en avoir besoin la nuit.", "Rappel : étiquetez les ampoules de secours avant d'en avoir besoin la nuit.", "le message sur les clés juste après la vidéo sur les ponts suspendus")],
        "other_language": [("La gardienne de l'école a fait un banc avec une vieille barque.", "La directrice de l'école a fait un abri avec une vieille serre.", "a bench made from an old rowing boat")],
    },
}

PICTURES = {
    ("youtube", "en"): {
        "colour": [("Notes from the road", ("one", "car", "yellow", "air"), ("one", "car", "purple", "air"), "a yellow car")],
        "layout": [("The long answer", ("grid", "star", "red", "cream"), ("one", "star", "red", "cream"), "many small red stars in a grid")],
        "text_free": [("Part 8", ("one", "snail", "green", "cream"), ("one", "clock", "green", "cream"), "a snail with a green shell")],
        "crop": [("Open studio", ("scene", "drum", "red", "air", "tree", "green"), ("scene", "cup", "red", "air", "tent", "green"), None)],
    },
    ("youtube", "fr"): {
        "colour": [("Carnet de route", ("one", "cup", "blue", "cream"), ("one", "cup", "orange", "cream"), "une tasse bleue")],
        "layout": [("La réponse longue", ("split", "sun", "yellow", "air", "flower", "pink"), ("split", "sun", "yellow", "air", "bridge", "red"), "une image coupée en deux, un soleil à gauche et une fleur à droite")],
        "text_free": [("Partie 8", ("one", "tent", "orange", "dusk"), ("one", "tree", "green", "dusk"), "une tente orange la nuit")],
        "crop": [("Atelier ouvert", ("scene", "clock", "purple", "leaf", "car", "red"), ("scene", "snail", "purple", "leaf", "star", "red"), None)],
    },
    ("x", "en"): {
        "colour": [("Well, that happened.", ("one", "flower", "purple", "cream"), ("one", "flower", "red", "cream"), "a purple flower")],
        "layout": [("Work in progress.", ("ring", "cherry", "red", "stone"), ("grid", "cherry", "red", "stone"), "cherries arranged in a circle")],
        "text_free": [("", ("one", "bridge", "red", "air"), ("one", "tent", "red", "air"), "a red suspension bridge")],
        "crop": [("Again and again.", ("scene", "sun", "orange", "dusk", "cup", "white"), ("scene", "clock", "orange", "dusk", "drum", "blue"), None)],
    },
    ("x", "fr"): {
        "colour": [("Voilà, c'est arrivé.", ("one", "star", "blue", "cream"), ("one", "star", "pink", "cream"), "une étoile bleue")],
        "layout": [("En cours.", ("row", "tree", "green", "air"), ("one", "tree", "green", "air"), "trois arbres côte à côte")],
        "text_free": [("", ("one", "drum", "yellow", "stone"), ("one", "cup", "yellow", "stone"), "un tambour jaune")],
        "crop": [("Encore et encore.", ("scene", "cherry", "red", "leaf", "bridge", "blue"), ("scene", "flower", "red", "leaf", "clock", "blue"), None)],
    },
}

FILLERS = {
    "en": ["Waves for one hour", "Sorting my bookshelf by weight", "A train window from start to finish", "Coffee before everybody wakes up", "Reading old letters aloud"],
    "fr": ["Une heure de vagues", "Ranger ma bibliothèque par poids", "Une fenêtre de train du début à la fin", "Un café avant tout le monde", "Lire de vieilles lettres à voix haute"],
}

SESSIONS = {
    ("youtube", "en"): [dict(layout="rich", size=(1920, 1080), scale=1, zoom=1, dwell=[1300, 1000], speed=2800)],
    ("youtube", "fr"): [dict(layout="rich", size=(1920, 1200), scale=1.25, zoom=1, dwell=[1000, 1500], speed=3200)],
    ("x", "en"): [dict(layout="plain", size=(1920, 1080), scale=1, zoom=1, dwell=[1000, 1300], speed=2800)],
    ("x", "fr"): [dict(layout="plain", size=(1920, 1080), scale=1.25, zoom=0.9, dwell=[1200, 1000], speed=3200)],
}

ABSENT = ["a penguin on a skateboard", "how to repair a parachute", "the post about a frozen fountain", "a bowl of ramen",
          "un pingouin sur une planche", "réparer un parachute", "le message sur une fontaine gelée", "un bol de ramen"]
ABSENT_PICTURES = [("scene", "tent", "blue", "cream", "snail", "pink"), ("one", "drum", "green", "air"),
                   ("row", "sun", "red", "cream"), ("scene", "star", "white", "stone", "flower", "orange")]

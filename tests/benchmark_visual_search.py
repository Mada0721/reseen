"""Visual search recall, threshold calibration and cost on generated scenes.

Drawings made with Pillow, plus the two sample photos shipped with scikit-learn when
present. This checks the pipeline and calibrates the threshold. It does NOT prove
performance on real screenshots, videos or people.

RESEEN_MODELS=<models folder> .venv/Scripts/python.exe tests/benchmark_visual_search.py
"""
import importlib.util
import os
import random
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
W, H = 1280, 720
WORDS = ("projet réunion données rapport client version système mise à jour equipe budget "
         "user file open the and report value index window service update").split()


def font(size):
    return ImageFont.load_default(size)


def text_block(d, rng, x, y, lines, color, size=18, width=9, step=28):
    for i in range(lines):
        d.text((x, y + i * step), " ".join(rng.choices(WORDS, k=rng.randint(width // 2, width))),
               fill=color, font=font(size))


def blue_diagram(d, rng):
    boxes = [(x, y) for x in (120, 520, 920) for y in (180, 460)]
    for x, y in boxes:
        d.rounded_rectangle((x, y, x + 230, y + 110), 14, fill=(40, 100, 225))
        d.text((x + 40, y + 40), rng.choice(WORDS), fill="white", font=font(26))
    for (x, y), (x2, y2) in zip(boxes, boxes[2:]):
        d.line((x + 230, y + 55, x2, y2 + 55), fill=(20, 60, 160), width=5)
        d.polygon([(x2, y2 + 55), (x2 - 18, y2 + 45), (x2 - 18, y2 + 65)], fill=(20, 60, 160))


def red_logo(d, rng):
    x = 640 + rng.randint(-60, 60)
    d.ellipse((x - 170, 150, x + 170, 490), fill=(215, 25, 35))
    d.polygon([(x - 60, 230), (x - 60, 410), (x + 100, 320)], fill="white")
    d.text((x - 90, 530), "ACME", fill=(215, 25, 35), font=font(70))


def bar_chart(d, rng):
    d.line((180, 600, 1120, 600), fill="black", width=3)
    d.line((180, 120, 180, 600), fill="black", width=3)
    for i in range(8):
        d.rectangle((220 + i * 110, 600 - rng.randint(80, 450), 290 + i * 110, 598),
                    fill=(70, 150, 120))


def pie_chart(d, rng):
    start = 0
    for color in ("#e15759", "#4e79a7", "#f28e2b", "#76b7b2", "#59a14f"):
        end = start + rng.randint(45, 85) if color != "#59a14f" else 360
        d.pieslice((400, 120, 880, 600), start, end, fill=color, outline="white", width=3)
        start = end


def line_chart(d, rng):
    d.line((150, 610, 1150, 610), fill="black", width=3)
    d.line((150, 100, 150, 610), fill="black", width=3)
    y, points = 500, []
    for x in range(150, 1150, 40):
        y = max(130, min(590, y + rng.randint(-60, 40)))
        points.append((x, y))
    d.line(points, fill=(200, 60, 40), width=5)


def code_editor(d, rng):
    d.rectangle((0, 0, W, H), fill=(30, 30, 36))
    d.rectangle((0, 0, 220, H), fill=(24, 24, 28))
    for i in range(24):
        x = 290 + rng.choice((0, 30, 60))
        d.text((240, 24 + i * 28), str(i + 1), fill=(100, 100, 110), font=font(16))
        for token in rng.sample(("def", "return", "import", "self.run()", "= None", "for i in",
                                 "'text'", "if", "class Node:", "print(x)"), 3):
            d.text((x, 24 + i * 28), token, font=font(17),
                   fill=rng.choice(((198, 120, 221), (152, 195, 121), (97, 175, 239), (220, 220, 220))))
            x += 30 + len(token) * 10


def whiteboard(d, rng, box=(140, 80, 1140, 560)):
    d.rectangle((0, 0, W, H), fill=(196, 188, 176))
    d.rectangle(box, fill=(250, 250, 250), outline=(150, 150, 155), width=14)
    x0, y0, x1, _ = box
    for i in range(5):
        x, y = x0 + 60 + i * (x1 - x0 - 200) // 4, y0 + rng.randint(60, 260)
        color = rng.choice(((20, 60, 190), (200, 30, 40), (20, 130, 60)))
        d.line([(x + k * 14, y + rng.randint(-9, 9)) for k in range(9)], fill=color, width=4)
        d.ellipse((x, y + 40, x + 100, y + 110), outline=color, width=4)


def teacher(d, rng):
    whiteboard(d, rng, (300, 70, 1220, 520))
    x = 330 + rng.randint(-60, 60)
    d.ellipse((x - 50, 190, x + 50, 300), fill=(226, 178, 145))
    d.pieslice((x - 54, 176, x + 54, 290), 180, 360, fill=(60, 40, 30))
    d.rounded_rectangle((x - 95, 305, x + 95, 620), 40, fill=(45, 70, 120))
    d.line((x + 80, 350, x + 210, 260), fill=(45, 70, 120), width=40)
    d.rectangle((x - 80, 600, x + 80, H), fill=(50, 50, 55))


def road_map(d, rng):
    d.rectangle((0, 0, W, H), fill=(236, 232, 222))
    d.polygon([(0, 480), (400, 560), (900, 500), (W, 640), (W, H), (0, H)], fill=(160, 205, 235))
    for _ in range(5):
        x, y = rng.randint(0, 1100), rng.randint(0, 420)
        d.rectangle((x, y, x + 150, y + 90), fill=(190, 222, 170))
    for i in range(9):
        a, b = rng.randint(0, 460), rng.randint(0, 460)
        d.line((0, a, W, b), fill="white", width=10)
        d.line((i * 150, 0, i * 150 + rng.randint(-90, 90), 500), fill="white", width=8)
    d.line((0, 300, 500, 250, 800, 330, W, 200), fill=(245, 190, 70), width=16)
    d.ellipse((620, 180, 680, 240), fill=(220, 40, 40))
    d.polygon([(625, 222), (675, 222), (650, 285)], fill=(220, 40, 40))


def sunset(d, rng):
    for y in range(H):
        t = min(1, y / 430)
        d.line((0, y, W, y), fill=(int(70 + 185 * t), int(50 + 100 * t), int(120 - 60 * t))
               if y < 430 else (60, 50, 90))
    x = rng.randint(400, 900)
    d.pieslice((x - 90, 340, x + 90, 520), 180, 360, fill=(255, 225, 120))
    for y in range(440, H, 18):
        d.line((x - 80 + (y % 50), y, x + 80 - (y % 40), y), fill=(255, 190, 110), width=5)


def mountains(d, rng):
    d.rectangle((0, 0, W, H), fill=(150, 195, 235))
    for i in range(5):
        x, top = i * 270 + rng.randint(-60, 60), rng.randint(120, 260)
        d.polygon([(x - 260, 600), (x, top), (x + 260, 600)], fill=(95, 105, 125))
        d.polygon([(x - 80, top + 120), (x, top), (x + 80, top + 120), (x + 30, top + 95),
                   (x - 20, top + 130)], fill="white")
    d.rectangle((0, 590, W, H), fill=(70, 120, 70))


def spreadsheet(d, rng):
    for x in range(0, W, 128):
        d.line((x, 40, x, H), fill=(200, 200, 200))
        d.text((x + 55, 48), chr(65 + x // 128), fill=(90, 90, 90), font=font(16))
        for y in range(80, H, 30):
            d.text((x + 20, y + 5), str(rng.randint(10, 9999)), fill="black", font=font(16))
    for y in range(40, H, 30):
        d.line((0, y, W, y), fill=(200, 200, 200))
    d.rectangle((0, 0, W, 38), fill=(33, 115, 70))


def calendar(d, rng):
    d.text((520, 20), "Mars 2026", fill="black", font=font(40))
    for i in range(35):
        x, y = 90 + (i % 7) * 158, 110 + (i // 7) * 118
        d.rectangle((x, y, x + 158, y + 118), outline=(190, 190, 190), width=2)
        d.text((x + 8, y + 6), str(i % 31 + 1), fill=(70, 70, 70), font=font(20))
        if rng.random() < 0.3:
            d.rounded_rectangle((x + 8, y + 45, x + 146, y + 72), 6, fill=(120, 160, 240))


def chessboard(d, rng):
    for i in range(64):
        x, y = 360 + (i % 8) * 70, 80 + (i // 8) * 70
        dark = (i + i // 8) % 2
        d.rectangle((x, y, x + 70, y + 70), fill=(120, 80, 50) if dark else (240, 217, 181))
        if i < 16 or i >= 48:
            c = (20, 20, 20) if i < 16 else (250, 250, 250)
            d.ellipse((x + 22, y + 10, x + 48, y + 36), fill=c, outline="black")
            d.polygon([(x + 35, y + 22), (x + 14, y + 62), (x + 56, y + 62)], fill=c, outline="black")


def smiley(d, rng):
    x = 640 + rng.randint(-150, 150)
    d.ellipse((x - 220, 140, x + 220, 580), fill=(255, 214, 40), outline="black", width=6)
    for e in (-80, 80):
        d.ellipse((x + e - 25, 270, x + e + 25, 340), fill="black")
    d.arc((x - 130, 270, x + 130, 500), 20, 160, fill="black", width=12)


def french_flag(d, rng):
    x = rng.randint(200, 400)
    for i, c in enumerate(((0, 38, 150), (255, 255, 255), (225, 0, 25))):
        d.rectangle((x + i * 200, 150, x + 200 + i * 200, 550), fill=c)
    d.rectangle((x - 14, 130, x, 700), fill=(90, 90, 90))


def traffic_light(d, rng):
    d.rectangle((0, 0, W, H), fill=(180, 210, 235))
    x = rng.randint(400, 800)
    d.rounded_rectangle((x, 90, x + 160, 500), 24, fill=(30, 30, 30))
    for i, c in enumerate(((235, 30, 30), (245, 190, 20), (30, 190, 70))):
        d.ellipse((x + 30, 115 + i * 125, x + 130, 215 + i * 125), fill=c)
    d.rectangle((x + 65, 500, x + 95, H), fill=(60, 60, 60))


def red_car(d, rng):
    d.rectangle((0, 0, W, 480), fill=(190, 215, 235))
    d.rectangle((0, 480, W, H), fill=(90, 90, 95))
    x = rng.randint(250, 480)
    d.polygon([(x + 110, 360), (x + 190, 250), (x + 400, 250), (x + 490, 360)], fill=(200, 20, 30))
    d.polygon([(x + 145, 355), (x + 200, 270), (x + 285, 270), (x + 285, 355)], fill=(200, 230, 245))
    d.polygon([(x + 300, 355), (x + 300, 270), (x + 390, 270), (x + 450, 355)], fill=(200, 230, 245))
    d.rounded_rectangle((x, 355, x + 600, 490), 35, fill=(215, 25, 35))
    for wheel in (110, 440):
        d.ellipse((x + wheel - 50, 430, x + wheel + 60, 540), fill=(25, 25, 25))
        d.ellipse((x + wheel - 20, 460, x + wheel + 30, 510), fill=(180, 180, 180))


def house(d, rng):
    d.rectangle((0, 0, W, 520), fill=(170, 215, 245))
    d.rectangle((0, 520, W, H), fill=(110, 180, 90))
    x = rng.randint(330, 520)
    d.rectangle((x, 300, x + 360, 560), fill=(245, 225, 185))
    d.polygon([(x - 40, 300), (x + 180, 140), (x + 400, 300)], fill=(170, 70, 50))
    d.rectangle((x + 145, 420, x + 215, 560), fill=(120, 75, 45))
    for wx in (40, 260):
        d.rectangle((x + wx, 350, x + wx + 65, 415), fill=(150, 200, 235), outline="white", width=5)


def cat(d, rng):
    x, c = 640 + rng.randint(-100, 100), rng.choice(((235, 150, 60), (110, 110, 120)))
    d.ellipse((x - 150, 380, x + 150, 690), fill=c)
    d.polygon([(x - 120, 260), (x - 105, 90), (x - 20, 200)], fill=c)
    d.polygon([(x + 120, 260), (x + 105, 90), (x + 20, 200)], fill=c)
    d.ellipse((x - 130, 160, x + 130, 420), fill=c)
    for e in (-55, 55):
        d.ellipse((x + e - 22, 250, x + e + 22, 300), fill=(200, 230, 90))
        d.ellipse((x + e - 7, 252, x + e + 7, 298), fill="black")
        for k in (-14, 0, 14):
            d.line((x + e, 345, x + e * 3.2, 345 + k), fill="black", width=3)
    d.polygon([(x - 14, 325), (x + 14, 325), (x, 342)], fill=(230, 110, 120))


def night_sky(d, rng):
    d.rectangle((0, 0, W, H), fill=(10, 14, 40))
    for _ in range(170):
        x, y, r = rng.randint(0, W), rng.randint(0, H), rng.randint(1, 3)
        d.ellipse((x, y, x + r, y + r), fill="white")
    x = rng.randint(300, 900)
    d.ellipse((x, 120, x + 200, 320), fill=(240, 236, 205))
    d.ellipse((x + 60, 95, x + 250, 295), fill=(10, 14, 40))


def chat(d, rng):
    d.rectangle((0, 0, W, H), fill=(236, 229, 221))
    for i in range(7):
        x = 90 if i % 2 else 760
        d.rounded_rectangle((x, 40 + i * 94, x + 430, 112 + i * 94), 22,
                            fill="white" if i % 2 else (205, 245, 190))
        text_block(d, rng, x + 20, 62 + i * 94, 1, (40, 40, 40), 18, 5)


def video_player(d, rng):
    d.rectangle((0, 0, W, H), fill=(15, 15, 15))
    d.rectangle((160, 40, 1120, 580), fill=tuple(rng.randint(40, 110) for _ in range(3)))
    d.ellipse((570, 240, 710, 380), fill=(240, 240, 240))
    d.polygon([(618, 270), (618, 350), (682, 310)], fill=(20, 20, 20))
    d.line((180, 555, 1100, 555), fill=(140, 140, 140), width=6)
    d.line((180, 555, rng.randint(300, 900), 555), fill=(230, 20, 20), width=6)


def login_form(d, rng):
    d.rectangle((0, 0, W, H), fill=(240, 242, 247))
    d.rounded_rectangle((440, 130, 840, 590), 18, fill="white", outline=(210, 210, 215), width=2)
    d.text((560, 170), "Connexion", fill="black", font=font(34))
    for i, label in enumerate(("Email", "Mot de passe")):
        d.text((480, 250 + i * 95), label, fill=(90, 90, 90), font=font(18))
        d.rounded_rectangle((480, 278 + i * 95, 800, 322 + i * 95), 6, outline=(170, 170, 170), width=2)
    d.rounded_rectangle((480, 470, 800, 522), 8, fill=(50, 110, 240))


SCENES = {
    blue_diagram: ("le site avec un schéma bleu", "a diagram with blue boxes and arrows"),
    red_logo: ("la page avec un gros logo rouge", "a page with a big red logo"),
    bar_chart: ("un graphique en barres", "a bar chart"),
    pie_chart: ("un camembert coloré", "a colorful pie chart"),
    line_chart: ("un graphique avec une courbe rouge", "a line chart with a red curve"),
    code_editor: ("un éditeur de code sombre", "a dark code editor"),
    whiteboard: ("un tableau blanc avec des dessins au feutre", "a whiteboard with marker drawings"),
    teacher: ("un gars devant un tableau blanc", "a man standing in front of a whiteboard"),
    road_map: ("une carte routière", "a road map with a location pin"),
    sunset: ("un coucher de soleil sur la mer", "a sunset over the sea"),
    mountains: ("des montagnes enneigées", "snowy mountains"),
    spreadsheet: ("un tableur rempli de chiffres", "a spreadsheet full of numbers"),
    calendar: ("un calendrier du mois", "a monthly calendar"),
    chessboard: ("un échiquier avec des pièces", "a chess board with pieces"),
    smiley: ("un smiley jaune", "a yellow smiley face"),
    french_flag: ("le drapeau français", "the french flag"),
    traffic_light: ("un feu de circulation", "a traffic light"),
    red_car: ("une voiture rouge sur la route", "a red car on the road"),
    house: ("une maison avec un toit rouge", "a house with a red roof"),
    cat: ("un dessin de chat", "a drawing of a cat"),
    night_sky: ("la lune dans un ciel étoilé", "the moon in a starry sky"),
    chat: ("une conversation avec des bulles de message", "a chat conversation with message bubbles"),
    video_player: ("un lecteur vidéo avec un bouton lecture", "a video player with a play button"),
    login_form: ("un formulaire de connexion", "a login form"),
}
ABSENT = [
    ("un chien qui court", "a running dog"), ("une pizza", "a pizza"),
    ("un avion dans le ciel", "an airplane in the sky"), ("un match de football", "a football match"),
    ("une guitare", "a guitar"), ("un bébé qui dort", "a sleeping baby"),
    ("un vélo contre un mur", "a bicycle against a wall"), ("un plat de sushis", "a plate of sushi"),
    ("un éléphant", "an elephant"), ("un mariage", "a wedding"),
    ("une piscine", "a swimming pool"), ("un squelette humain", "a human skeleton"),
    ("une bouteille de vin", "a bottle of wine"), ("un bateau à voile", "a sailing boat"),
    ("une paire de chaussures", "a pair of shoes"), ("un robot", "a robot"),
]


def distractor(d, rng):
    """Ordinary text windows: articles, mails, documents, dark or light."""
    dark = rng.random() < 0.35
    if dark:
        d.rectangle((0, 0, W, H), fill=(28, 28, 30))
    ink = (215, 215, 215) if dark else (45, 45, 45)
    side = rng.choice((0, 220, 330))
    if side:
        d.rectangle((0, 0, side, H), fill=(40, 40, 44) if dark else (242, 243, 245))
        text_block(d, rng, 20, 60, 14, ink, 15, 3, 40)
    text_block(d, rng, side + 60, 60, 1, ink, 38, 5)
    text_block(d, rng, side + 60, 140, rng.randint(9, 19), ink, 18, rng.randint(6, 13))
    if rng.random() < 0.5:
        d.rectangle((side + 60, 560, side + 260, 610), fill=tuple(rng.randint(60, 220) for _ in range(3)))


def render(draw, seed, framed):
    """Framed scenes sit inside a page with text, as a picture on a website would."""
    rng = random.Random(seed)
    image = Image.new("RGB", (W, H), "white")
    draw(ImageDraw.Draw(image), rng)
    if not framed:
        return image
    page = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(page)
    d.rectangle((0, 0, W, 64), fill=(222, 225, 230))
    d.rounded_rectangle((180, 16, 1000, 48), 14, fill="white")
    text_block(d, rng, 60, 90, 2, (50, 50, 50), 20, 11)
    text_block(d, rng, 900, 180, 16, (70, 70, 70), 16, 5)
    page.paste(image.resize((800, 450)).filter(ImageFilter.SMOOTH), (60, 180))
    return page


def dataset(distractors=120):
    """[(scene index or -1, image)] and the queries of each scene."""
    images, queries = [], list(SCENES.values())
    for index, draw in enumerate(SCENES):
        images += [(index, render(draw, index * 7 + framed, framed)) for framed in (False, True)]
    images += [(-1, render(distractor, 1000 + i, i % 3 == 0)) for i in range(distractors)]
    spec = importlib.util.find_spec("sklearn")
    photos = Path(spec.origin).parent / "datasets" / "images" if spec else None
    for name, pair in (("china.jpg", ("un temple chinois", "a chinese temple")),
                       ("flower.jpg", ("une fleur orange", "an orange flower"))):
        if photos and (photos / name).is_file():
            photo = Image.open(photos / name).convert("RGB").resize((W, H))
            images += [(len(queries), photo),
                       (len(queries), render(lambda d, _, p=photo: d._image.paste(p), 5, True))]
            queries.append(pair)
    return images, queries


def quality(visual, encoder):
    """Each target is ranked among the other scenes and the distractors, without its twin."""
    images, queries = dataset()
    labels = np.array([label for label, _ in images])
    framed = np.array([label >= 0 and label in labels[:i] for i, label in enumerate(labels)])
    matrix = np.array([encoder.encode_image(image) for _, image in images])
    print(f"  {len(images)} images, {len(queries)} scenes, {len(ABSENT)} absent subjects")
    for centred in (False, True):
        encode = encoder.query_vector if centred else (lambda q: encoder.encode_text([q])[0])
        print("  score above neutral prompts" if centred else "  raw cosine")
        scores = np.array([[matrix @ encode(text) for text in pair] for pair in queries])
        absent = np.array([(matrix @ encode(text)).max() for pair in ABSENT for text in pair])
        targets = {}
        for name, twin in (("full screen", framed), ("inside a page", ~framed & (labels >= 0))):
            for language, code in enumerate(("FR", "EN")):
                ranks, own = [], []
                for index in range(len(queries)):
                    row = scores[index, language]
                    target = np.flatnonzero((labels == index) & ~twin)[0]
                    others = np.delete(row, np.flatnonzero(labels == index))
                    ranks.append((others > row[target]).sum())
                    own.append(row[target])
                targets[name, code] = np.array(own)
                line = (f"    {name:14} {code} recall@1 {np.mean(np.less(ranks, 1)):.2f} "
                        f"recall@5 {np.mean(np.less(ranks, 5)):.2f}")
                if centred:
                    line += f", above threshold {np.mean(np.array(own) >= visual.MIN_SCORE):.2f}"
                print(line)
    print(f"  absent subject wrongly answered at {visual.MIN_SCORE}: "
          f"{np.mean(absent >= visual.MIN_SCORE):.2f} (threshold chosen on this same set)")
    # Threshold chosen on half of the subjects, measured on the other half.
    present = np.array(list(targets.values()))
    rng, folds = np.random.default_rng(0), []
    for _ in range(200):
        a = np.isin(np.arange(len(queries)), rng.permutation(len(queries))[::2])
        b = np.isin(np.arange(len(absent)) // 2, rng.permutation(len(ABSENT))[::2])
        cut = max(np.r_[present[:, a].ravel(), absent[b]],
                  key=lambda t: np.mean(present[:, a] >= t) - np.mean(absent[b] >= t))
        folds.append((np.mean(present[:, ~a] >= cut), np.mean(absent[~b] >= cut)))
    print("  held-out subjects: found {:.2f}, wrongly answered {:.2f}".format(*np.mean(folds, axis=0)))
    precision = []
    for index in range(len(queries)):
        for row in scores[index]:
            shown = row >= max(visual.MIN_SCORE, row.max() * visual.RELATIVE_SCORE)
            if shown.any():
                precision.append(np.mean(labels[shown] == index))
    print(f"  precision of the results shown: {np.mean(precision):.2f}")


def cost(visual):
    import psutil
    process = psutil.Process()
    ram = lambda: process.memory_info().rss / 2**20
    image = render(teacher, 1, True)
    encoder = visual.SiglipEncoder()
    for name, action, lazy in (("vision", lambda: encoder.encode_image(image), encoder._eyes),
                               ("text", lambda: encoder.encode_text(["un schéma bleu"]), encoder._text)):
        before, start = ram(), time.perf_counter()
        action()
        first = time.perf_counter() - start
        times = []
        for _ in range(15):
            start = time.perf_counter()
            action()
            times.append(time.perf_counter() - start)
        loaded = ram()
        lazy._value = None
        print(f"  {name}: load + first use {first:.2f} s, then {np.median(times) * 1000:.0f} ms, "
              f"RAM +{loaded - before:.0f} MB, +{ram() - before:.0f} MB after unloading")


def scale(visual, count=50_000):
    """Real database rows with random vectors around the query direction."""
    rng = np.random.default_rng(0)
    query = rng.standard_normal(768).astype(np.float32)
    query *= 0.7 / np.linalg.norm(query)
    text = " ".join(WORDS) * 12
    with visual.db.conn() as c:
        for start in range(0, count, 5000):
            vectors = visual._unit(rng.standard_normal((5000, 768), dtype=np.float32) + query)
            c.executemany("INSERT INTO captures(id,timestamp,app_name,image_path,ocr_text,embedding) "
                          "VALUES (?,?,?,?,?,?)",
                          ((start + i + 1, start + i, "chrome", "x.webp", text, bytes(1536))
                           for i in range(5000)))
            c.executemany("INSERT INTO visual_embeddings VALUES (?,?,?)",
                          ((start + i + 1, visual.MODEL_ID, v.astype(np.float16).tobytes())
                           for i, v in enumerate(vectors)))

    class Fixed:
        query_vector = staticmethod(lambda _: query)

    visual.encoder, visual.available = Fixed(), lambda: True
    for name, options in (("load + search", {}), ("search", {}),
                          ("search, time range", {"start_ts": 10_000, "end_ts": 40_000})):
        times = []
        for _ in range(1 if name.startswith("load") else 15):
            start = time.perf_counter()
            found = visual.search("x", 20, **options)
            times.append((time.perf_counter() - start) * 1000)
        print(f"  {count} images, {name}: median {np.median(times):.0f} ms, max {max(times):.0f} ms "
              f"({len(found)} results)")
    start = time.perf_counter()
    visual.indexer.scan()
    print(f"  scan for missing vectors: {(time.perf_counter() - start) * 1000:.0f} ms")
    start = time.perf_counter()
    visual.indexer.status()
    print(f"  status: {(time.perf_counter() - start) * 1000:.0f} ms")


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        os.environ["RESEEN_DATA"] = temp
        sys.path.insert(0, str(ROOT / "daemon"))
        import visual_search as visual
        if not visual.model_ready():
            sys.exit("Set RESEEN_MODELS to a folder containing siglip2-base-patch16-224")
        print("Cost")
        cost(visual)
        print("Quality on generated scenes")
        quality(visual, visual.SiglipEncoder())
        print("Scale, model excluded")
        scale(visual)


if __name__ == "__main__":
    main()

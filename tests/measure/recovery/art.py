"""Draws the thumbnails of the recovery measure from their description. Original vector shapes only.
FROZEN with held_out.py: a change here changes the held-out pictures."""
import math
import random

from PIL import Image, ImageDraw

SIZE = (640, 360)
SMOOTH = 2


def _shade(colour, factor):
    channels = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    return tuple(round(c * factor if factor <= 1 else c + (255 - c) * (factor - 1)) for c in channels)


def _object(pen, shapes, colour, background, left, top, side):
    inks = {"m": _shade(colour, 1), "d": _shade(colour, .68), "l": _shade(colour, 1.5), "b": _shade(background, 1)}
    unit = side / 100
    for shape in shapes.split(";"):
        kind, numbers, ink = shape.split(" ")
        n = [float(v) for v in numbers.split(",")]
        ink = inks.get(ink) or _shade(ink, 1)

        def at(values):
            return [(top if i % 2 else left) + v * unit for i, v in enumerate(values)]
        if kind == "E":
            pen.ellipse(at(n), fill=ink)
        elif kind == "R":
            pen.rectangle(at(n), fill=ink)
        elif kind == "O":
            pen.rounded_rectangle(at(n[:4]), n[4] * unit, fill=ink)
        elif kind == "P":
            pen.polygon(at(n), fill=ink)
        elif kind == "C":
            pen.pieslice(at(n[:4]), n[4], n[5], fill=ink)
        elif kind == "A":
            pen.arc(at(n[:4]), n[4], n[5], fill=ink, width=max(1, round(n[6] * unit)))
        elif kind == "L":
            pen.line(at(n[:4]), fill=ink, width=max(1, round(n[4] * unit)))
        else:
            raise ValueError(kind)


def draw(part, picture):
    """part: a module with OBJECTS and COLOURS."""
    width, height = (n * SMOOTH for n in SIZE)
    arrangement, *rest = picture
    if arrangement == "plain":   # a quiet abstract picture, for items whose words are the clue
        return _abstract(part, rest[0])
    name, colour, background = rest[:3]
    paint = part.COLOURS[background]
    image = Image.new("RGB", (width, height), paint)
    pen = ImageDraw.Draw(image)

    def put(who, ink, x, y, side):
        _object(pen, part.OBJECTS[who], part.COLOURS[ink], paint, x * width - side * height / 2,
                y * height - side * height / 2, side * height)
    if arrangement == "one":
        put(name, colour, .5, .5, .82)
    elif arrangement == "corner":
        put(name, colour, .88, .22, .3)
    elif arrangement == "row":
        for i in range(3):
            put(name, colour, .2 + .3 * i, .5, .48)
    elif arrangement == "grid":
        for i in range(15):
            put(name, colour, .14 + .18 * (i % 5), .2 + .3 * (i // 5), .25)
    elif arrangement == "ring":
        for i in range(8):
            put(name, colour, .5 + .3 * math.cos(i * math.pi / 4), .5 + .36 * math.sin(i * math.pi / 4), .22)
    elif arrangement == "split":
        pen.rectangle((width / 2, 0, width, height), fill=_shade(paint, .72))
        pen.rectangle((width / 2 - 5, 0, width / 2 + 5, height), fill="white")
        put(name, colour, .25, .5, .7)
        put(rest[3], rest[4], .75, .5, .7)
    elif arrangement == "scene":
        dice = random.Random("|".join(picture))
        for _ in range(26):   # a patterned background, so that a fragment has something to show
            x, y, side = dice.random() * width, dice.random() * height, dice.uniform(.05, .22) * height
            pen.ellipse((x - side, y - side, x + side, y + side), fill=_shade(paint, dice.choice((.8, .88, .94, 1.35))))
        put(name, colour, .32, .55, .74)
        put(rest[3], rest[4], .74, .5, .58)
    else:
        raise ValueError(arrangement)
    return image.resize(SIZE, Image.Resampling.LANCZOS)


def _abstract(part, seed):
    dice = random.Random(seed)
    colours = list(part.COLOURS.values())
    a, b = dice.sample(colours, 2)
    image = Image.new("RGB", SIZE)
    pen = ImageDraw.Draw(image)
    slope = dice.uniform(.2, 1)
    for x in range(-SIZE[1], SIZE[0]):
        t = max(0, min(1, x / SIZE[0]))
        ink = tuple(round(p * (1 - t) + q * t) for p, q in zip(_shade(a, 1), _shade(b, 1)))
        pen.line((x, SIZE[1], x + SIZE[1] * slope, 0), fill=ink, width=3)
    for _ in range(dice.randint(3, 6)):
        y = dice.randint(0, SIZE[1])
        pen.line([(x, y + 26 * math.sin(x / dice.uniform(60, 61) + y)) for x in range(0, SIZE[0] + 8, 8)],
                 fill=_shade(dice.choice(colours), 1.2), width=dice.randint(3, 10))
    return image


def fragment(image, seed):
    """An off-centre piece of the picture (about a third of it), like a hurried screenshot."""
    dice = random.Random(seed)
    width, height = image.size
    w, h = round(width * .58), round(height * .58)
    x, y = dice.randint(0, width - w), dice.randint(0, height - h)
    return image.crop((x, y, x + w, y + h))

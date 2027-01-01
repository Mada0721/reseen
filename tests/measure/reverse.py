"""Local crop retrieval on generated scenes. Never reads the person's memory."""
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon"), str(ROOT / "tests")]


def main():
    from picture_match import locate
    import benchmark_visual_search as scenes
    import visual_search as visual
    if not visual.model_ready():
        raise SystemExit("Set RESEEN_MODELS to a prepared model folder")
    encode = visual.SiglipEncoder().encode_image
    originals = [scenes.render(draw, 3, False) for draw in scenes.SCENES]
    matrix = np.stack([encode(image) for image in originals])
    from PIL import Image
    from io import BytesIO
    whole, region = [], []
    for i, original in enumerate(originals):
        frame = originals[(i + 1) % len(originals)].copy()
        w, h = frame.size
        box = (w - w // 4, 0, w, h // 4)
        frame.paste(original.resize((w // 4, h // 4)), box)
        stream = BytesIO()
        frame.save(stream, "JPEG", quality=82)
        stream.seek(0)
        with Image.open(stream) as saved:
            for image, results in [(saved, whole), (saved.crop(box), region)]:
                scores = matrix @ encode(image)
                results.append(int(scores.argmax()) == i and scores[i] >= .5)
    print(f"Corner tile, N={len(whole)}, whole first={sum(whole)}, region first={sum(region)}", flush=True)
    # Separate diagnostic, with a different seed and no dependence on vector rank.
    precise = shifted = missed = false_areas = 0
    for i, draw in enumerate(scenes.SCENES):
        frame = scenes.render(draw, 29, False)
        w, h = frame.size
        left = .03 + (i % 5) * .087
        top = .07 + (i % 4) * .103
        box = [left, top, left + .53, top + .53]
        crop = frame.crop(tuple(round(v*n) for v, n in zip(box, frame.size * 2)))
        out = BytesIO()
        crop.save(out, "JPEG", quality=78)
        with Image.open(BytesIO(out.getvalue())) as query:
            found = locate(query, frame)
            false_areas += int(bool(locate(query, originals[(i+1) % len(originals)])))
        if not found:
            missed += 1
        elif max(abs(x-y) for x, y in zip(found, box)) < .04:
            precise += 1
        else:
            shifted += 1
    print(f"Off center correct={precise} shifted={shifted} missed={missed} unrelated={false_areas}", flush=True)
    for margin in (.1, .25):
        ranks, absent = [], []
        found = false_hits = misplaced = 0
        for i, image in enumerate(originals):
            w, h = image.size
            clip = image.crop((int(margin*w), int(margin*h), int((1-margin)*w), int((1-margin)*h)))
            clip.thumbnail((640, 640))
            scores = matrix @ encode(clip)
            order = np.argsort(-scores)
            ranks.append(list(order).index(i)+1 if scores[i] >= max(.5, scores.max()*.5) else np.inf)
            absent.append(np.delete(scores, i).max())
            others = [j for j in order if j != i and scores[j] >= .5][:5]
            false_hits += int(any(locate(clip, originals[j]) for j in others))
            box = locate(clip, image) if ranks[-1] <= 5 else None
            if box:
                expected = [margin, margin, 1-margin, 1-margin]
                if max(abs(x-y) for x, y in zip(box, expected)) < .04:
                    found += 1
                else:
                    misplaced += 1
        print(f"correct areas={found}, misplaced={misplaced}, unrelated areas={false_hits}", flush=True)
        print(f"margin {margin}, N={len(ranks)}, first={ranks.count(1)}, "
              f"top5={sum(rank <= 5 for rank in ranks)}, "
              f"other suggestions when original removed={sum(score >= .5 for score in absent)}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-", ignore_cleanup_errors=True) as folder:
        os.environ.update(RESEEN_DATA=folder, HF_HUB_OFFLINE="1")
        main()

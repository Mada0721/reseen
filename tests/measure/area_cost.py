"""Measure the local area check on generated screenshots, excluding disk and model time."""
import sys
import time
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT / "tests")]

from picture_match import locate
import benchmark_visual_search as scenes


def main():
    images = [scenes.render(draw, 47, False) for draw in scenes.SCENES]
    times, hits, misses = [], [], []
    for i, image in enumerate(images):
        crop = image.crop((90, 160, 730, 520))
        started = time.perf_counter()
        boxes = [locate(crop, images[(i+j) % len(images)]) for j in range(5)]
        times.append((time.perf_counter() - started) * 1000)
        hits.append(boxes[0])
        misses.extend(boxes[1:])
    print(f"Median for five comparisons {median(times):.0f} ms, range {min(times):.0f}-{max(times):.0f} ms")
    print(f"Marked on source {sum(map(bool, hits))}/{len(hits)}, on other scenes {sum(map(bool, misses))}/{len(misses)}")


if __name__ == "__main__":
    main()

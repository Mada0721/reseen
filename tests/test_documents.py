"""Every link between the pages of the repository leads somewhere."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / "licenses").glob("*.md"), *(ROOT / "sdk").rglob("*.md")]


def anchors(page: Path) -> set[str]:
    titles = re.findall(r"^#+ (.+)$", page.read_text(encoding="utf-8"), re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).lower()).strip().replace(" ", "-") for title in titles}


class Links(unittest.TestCase):
    def test_every_link_leads_to_a_page_and_a_title_that_exist(self):
        broken, seen = [], 0
        for page in PAGES:
            for link in re.findall(r'\]\(([^)\s]+)\)|(?:src|href)="([^"]+)"', page.read_text(encoding="utf-8")):
                address = link[0] or link[1]
                if re.match("[a-z]+:", address) or address == "../../releases/latest":   # a page of GitHub, not a file
                    continue
                seen += 1
                file, _, anchor = address.partition("#")
                target = page.parent / file if file else page
                if not target.exists() or (anchor and target.suffix == ".md" and anchor not in anchors(target)):
                    broken.append(f"{page.relative_to(ROOT)}: {address}")
        self.assertEqual(broken, [])
        self.assertGreater(seen, 30)


if __name__ == "__main__":
    unittest.main()

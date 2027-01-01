"""Several sightings of one feed item should leave room for other direct links."""
from unittest.mock import patch

from test_recall import NOW, WithMemory, at, db_module, find, recall


VIDEO = "https://www.youtube.com/watch?v=AbC12345678"
POST = "https://x.com/field/status/456"


class SourceRanking(WithMemory):
    def test_sighting_made_private_during_ranking_stays_hidden(self):
        first = self.add(at(22, 11, 0), "Browser", "Garden", VIDEO, "browser")
        other = self.add(at(22, 11, 1), "Browser", "Garden", POST, "browser")
        with self.db.conn() as connection:
            class DuringRanking:
                reads = 0

                def execute(self, query, parameters):
                    self.reads += 1
                    if self.reads == 2:
                        connection.execute("UPDATE captures SET is_private=1 WHERE id=?", (first,))
                    return connection.execute(query, parameters)

            rows = self.db._best(DuringRanking(), [(first, 1.), (other, .9)], 2, pages=True)
            self.assertEqual([row["id"] for row in rows], [other])

    def test_repeated_feed_item_does_not_exhaust_the_candidate_pool(self):
        strong = [1.0] + [0.0] * 383
        weaker = [0.9, 0.4] + [0.0] * 382
        other_links = [POST] + [f"https://www.youtube.com/watch?v=AbC1234567{i}" for i in range(3)]
        with self.db.conn() as c:
            c.executemany(
                "INSERT INTO captures(timestamp,app_name,window_title,url,source,ocr_text,image_hash,embedding) "
                "VALUES (?,'Browser',?,?,'browser',?,hex(randomblob(8)),?)",
                [(at(22, 18, i), "Other", url, "hortensias " + "garden " * 30, db_module.encode_vector(weaker))
                 for i, url in enumerate(other_links)] +
                [(at(22, 19, 0) + i * 61, "Hortensias", VIDEO, "hortensias", db_module.encode_vector(strong))
                 for i in range(210)])
        with patch.object(find, "embed_text", return_value=strong):
            for mode, term in (("text", "hortensias"), ("text", "horten"), ("text", "ho"),
                               ("text", "hortansias"), ("semantic", "flowers"), ("hybrid", "hortensias")):
                with self.subTest(mode=mode, term=term):
                    rows = find.by_words(term, mode=mode, limit=5)[0]
                    self.assertEqual({r["url"] for r in rows}, {VIDEO, *other_links})
                    self.assertEqual(rows[0]["url"], VIDEO)
                    self.assertEqual(find.by_words(term, mode=mode, limit=1)[0][0]["id"], rows[0]["id"])

    def test_strongest_sighting_keeps_its_own_link_and_reason(self):
        original = self.add(at(22, 11, 0), "Browser", "Hortensias", VIDEO, "browser")
        later = self.add(at(22, 13, 0), "Browser", "Garden", "https://youtu.be/AbC12345678?t=5",
                         "youtube", "hortensias " + "extra " * 30)
        self.add(at(22, 14, 0), "edge", "Hortensias", "https://m.youtube.com/shorts/AbC12345678",
                 "screen", "private", private=1)
        rows = find.answer("hortensias", mode="text")
        self.assertEqual([(r["id"], r["url"]) for r in rows], [(original, VIDEO)])
        for filters in ({"allowed_ids": [later]}, {"allowed_source_types": ["youtube"]},
                        {"start_ts": at(22, 12, 0)}):
            self.assertEqual([r["id"] for r in find.answer("hortensias", mode="text", **filters)], [later])
        word = {"id": original, "source": "browser", "url": VIDEO, "score": -2.0}
        other = {"id": later, "source": "youtube", "url": "https://youtu.be/AbC12345678", "score": .99}
        merged = find.merge([word], [other])
        self.assertEqual([(r["id"], r["_why"]) for r in merged], [(original, ["text match"])])

    def test_context_disambiguates_identical_titles_and_groups_only_same_item(self):
        best = self.add(at(22, 20, 1), "Browser", "Hortensias", VIDEO, "browser")
        self.add(at(22, 20, 0), "Browser", "Hortensias from yesterday", VIDEO + "&t=120", "youtube")
        post = self.add(at(22, 20, 2), "Browser", "Hortensias", POST, "browser")
        self.add(at(22, 19, 30), "Browser", "Hortensias from London",
                 "https://twitter.com/old/status/456?s=20", "browser")
        other = self.add(at(22, 19, 29), "Browser", "Hortensias", "https://x.com/field/status/457", "browser")
        actual = recall.search("hortensias mardi soir", NOW, limit=5)["results"]
        self.assertEqual([row["id"] for row in actual], [post, best, other])

    def test_lookalike_hosts_and_other_source_types_are_independent(self):
        ids = [self.add(at(22, 20, i), "Browser", "Hortensias", url, source)
               for i, (url, source) in enumerate(((POST, "browser"), (POST, "email"),
                                                 ("https://other.example/field/status/456", "browser"),
                                                 ("https://x.com.fake.invalid/field/status/456", "browser"),
                                                 ("https://x.com/field/status/456/photo/1", "browser")))]
        self.assertEqual({r["id"] for r in find.answer("hortensias", mode="text")}, set(ids))

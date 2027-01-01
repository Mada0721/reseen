# Measurements

What was measured, on what, and what is still below its target. The details and the commands to repeat each run follow. Most runs use invented content: they do not predict results on your own screens.

| Question | Result | Target |
| --- | --- | --- |
| Right link from a blurry memory, with the extension | 85 of 107 | 90% |
| The same, from screen capture alone | 0 of 107; the right moment is found for 41 | |
| The same, in another language than the page | 3 of 12 | |
| The same, from a color | 6 of 12 | |
| Right link for each item, on 8 page structures never seen before | 84 of 96, none wrong | |
| Titles kept on 26 real public sites | 15 sites gave items: 211 of 234 titles | |
| First search in a memory of 100,000 captures | about 0.1 s | |
| Later searches with common words, slowest 5% | about 0.3 s | 0.1 s |
| Search by picture, median | 0.6 s | 0.5 s |
| Processor in light use | about 4% | 2% |
| Memory used by the service at rest, 100,000 captures | 345 MiB | 250 MiB |

Not measured yet: battery, a full working day, and people who have never used Reseen.

## Items on any site

Run `node tests/measure/recovery/sites/measure.cjs`. Invented pages hold 12 items each: grids, lists, search results, forums, shops. The rules were adjusted on a first set, then tried on 8 structures never used before, in Chrome and Edge: 84 of 96 items had the right link, none had a wrong one, and 12 were missed because their title is not a link.

On 26 real public pages in Chrome, without an account, 15 gave items and 211 of their 234 visible titles were kept. No wrong link was found by comparing titles and by sampling. The other 11 gave nothing: consent walls, refused access, pages with a password field, or titles shown only under the pointer. Several sites gave no picture.

Scrolling speed matters. At 0.15 seconds per screen, 12 of 60 items were kept; at 0.3, 36; at 0.45, 54; at 0.6, all 60.

## Speed in a large memory

Run `python tests/measure/scale.py text 100000`, or `visual` for pictures. Invented captures, on a 12-thread PC that was busy with other work. At 100,000 captures, the first search went from 8.1 s to 85 ms, and the median search by picture from 3.1 s to 0.6 s, with the same results on the control questions. At one million, the first search takes 0.34 s once the 40 seconds of preparation at the start are over.

The cost is memory: the service at rest went from 262 to 345 MiB, because the index stays ready. Common words (0.29 to 0.33 s for the slowest 5%) and misspelled words (0.15 to 0.27 s) remain above the target. One capture costs about 5.8 seconds of processor time, mostly to prepare the picture search and to compress the picture.

## Picture search

This local Windows run used 172 images. Each of 26 scenes appeared once at full size and once inside a simulated web page. The set included 120 unrelated images. The first 24 scenes were drawings. The other two were scikit-learn sample photographs. Each scene had a French query and an English query. For each ranking we excluded the other version of the same scene.

| Target | Query language | Ranked first | In the first five | Passed the minimum score |
| --- | --- | ---: | ---: | ---: |
| Full screen | English | 100% | 100% | 100% |
| Full screen | French | 88% | 96% | 92% |
| Inside a page | English | 92% | 100% | 92% |
| Inside a page | French | 88% | 100% | 81% |

The columns measure different things. A target can rank first and still score too low to appear. The minimum score is 0.015. The app also removes results below half the best match. Across queries that returned results for present subjects, mean precision after those filters was 82%. For 16 absent subjects in two languages, 3% of queries crossed the minimum. That cutoff was calibrated on the same set. A separate exercise tuning on half the subjects and scoring the rest yielded 5% false answers on average.

The benchmark uses whole-image embeddings and subtracts neutral prompts from each query. It does not measure screen sampling, thumbnail extraction, OCR, browser permissions, retained history, live websites or the time a user needs to find something. The sample is small. Real-world recall remains unmeasured.

## Reproduce the run

Install the project, enable picture search and wait for the optional model download. Point `RESEEN_MODELS` at the directory containing the `siglip2-base-patch16-224` folder. This example assumes the default data directory. The script creates its own temporary database.

```powershell
$env:RESEEN_MODELS = "$HOME\.reseen\models"
.\.venv\Scripts\python.exe tests\benchmark_visual_search.py
```

See the **Quality on generated scenes** section under **score above neutral prompts**. Without scikit-learn, the generator omits the two photos, leaving 168 images. The model revision and file hashes are pinned in [model_store.py](../daemon/model_store.py). See [the benchmark](../tests/benchmark_visual_search.py) for all queries and seeds.

## Reverse image search

Desktop 1.3.0 uses the local image encoder to compare a supplied picture with indexed frames and regions. With the optional model prepared as above, run `.\.venv\Scripts\python.exe tests/measure/reverse.py`. This small evaluation uses one generated image per scene and a centered query crop from that same image. It measures ranking against 24 whole-image vectors.

| Area of original in query | First | First five | Any suggestion with original removed |
| --- | ---: | ---: | ---: |
| 64% | 24/24 | 24/24 | 24/24 |
| 25% | 23/24 | 24/24 | 24/24 |

The current 0.5 cosine cutoff is a heuristic. Every absent-original trial still returned another suggestion. Similarity alone cannot establish that the exact picture was seen. Measure unrelated images, off-center crops, screenshots from real apps, near duplicates and much larger libraries before claiming exact recovery. The [feed test](../tests/test_feed_picture.py) separately exercises stored images, index reload and URL handoff for two crops.

### Refining an image search

Desktop 1.7.0. The [visual API test](../tests/test_visual_search.py) fixes the ranking of 71 pictures. The first 66 link to YouTube under three hostnames. Removing those sites and the X and Twitter links after taking 30 results would leave zero. Excluding them before the candidate limit returns all three remaining sites, including two lookalike domains. Making one private leaves two. The [local model test](../tests/test_feed_picture.py) checks that a time window selects three of twelve identical thumbnails after reloading the index and that excluding YouTube removes all twelve.

**Search earlier** and **Search later** exclude the selected second. Both bounds intersect the time picker and any date recognized in the query. Results retain similarity ranking. A site filter uses the saved HTTP hostname, drops a leading www and groups YouTube with youtu.be and X with Twitter, including their subdomains. Other hosts match individually. The filter cannot identify screenshots without a usable URL. Up to twelve exclusions apply to the current picture.

The [UI tests](../ui/tests/region.test.js) check both time bounds, combining and removing filters and clearing the image. The [Windows replay](../ui/tests/region-replay.cjs) exercises the French actions in Electron with synthetic data and mocked IPC. It checks the outgoing bounds, excluded site and unchanged region. Live browser behavior and user completion times remain unmeasured.

### Locating a fragment

Desktop 1.6.0 checks the leading five reverse image results with a [local pixel comparison](../daemon/picture_match.py). It searches across sizes and positions on a reduced grid and compares candidate patches at higher resolution. It skips low-contrast fragments, very small regions and frames above 20 megapixels. The outline is a visual clue. No match probability is inferred. A missing outline cannot prove absence.

Run the [reverse benchmark](../tests/measure/reverse.py) as above. A correct outline requires each edge to be within 4% of the image dimension. For centered crops the first five results from the local model contain the source in all 48 trials. Remove it and compare the five leading alternatives separately.

| Centered query | Correct outline | Misplaced | No outline on target | Queries marking any alternative after removal |
| --- | ---: | ---: | ---: | ---: |
| 64% of original | 21/24 | 0 | 3 | 0/24 |
| 25% of original | 21/24 | 0 | 3 | 0/24 |

These examples were used during development. All 48 absent trials still return suggestions. The comparison changes what is highlighted, not which suggestions exist.

A separate test uses seed 29, off-center crops at 53% of each dimension and JPEG quality 78. It checks the source and one other scene directly, independent of vector rank. 19/24 outlines were correct and five were missing. One of 24 other scenes received a misleading outline. Both scenes showed a whiteboard. The five misses involved bar and line charts, a code editor, a spreadsheet and a chessboard.

Run `python tests/measure/area_cost.py` for the [cost sample](../tests/measure/area_cost.py). On this Windows machine five comparisons took a median 233 ms across 24 generated 1280 × 720 scenes, range 6–441 ms, excluding disk reads, decryption, image decoding and model inference. This run overlapped a build. It marked 19/24 sources and 0/96 other scenes. This test counts outlines without checking their positions. All results are synthetic.

### Selecting an area

Desktop 1.5.0. The [reverse search benchmark](../tests/measure/reverse.py) also puts each of the 24 scenes in the upper right of a different scene at one quarter of its width and height, then encodes the composite as JPEG at quality 82. The target occupies 6.25% of the frame. The same local SigLIP encoder compares each query with the 24 standalone originals.

| Query | Intended tile first |
| --- | ---: |
| Entire composite | 0/24 |
| Exact tile bounds | 24/24 |

This isolates the effect of removing a dominant background. The target is always present as a standalone image. The test does not measure a person drawing an imperfect box, searching inside a second busy screenshot, or rejecting an absent match. A zero baseline cannot establish a multiplicative speed or accuracy gain.

The separate [Windows replay](../ui/tests/region-replay.cjs) uses Electron with synthetic pixels and simulated IPC. It waits for the opening animation, sends pointer events, checks source-pixel bounds and verifies that the request omits the JPEG. Run `ui/node_modules/electron/dist/electron.exe ui/tests/region-replay.cjs` from the repository root. [API tests](../tests/test_visual_search.py) use encrypted fixtures to check bounds, source exclusion, private and deleted captures. The service reads the saved image again on each query. The crop is never added to the index.

### Image and word clues

Desktop 1.4.0. Run `python -m unittest discover -s tests -p test_feed_picture.py -v` with the optional model installed. Check that the shared-thumbnail test runs without a skip. The [fixture](../tests/test_feed_picture.py) ingests 12 distinct synthetic YouTube links with the same generated sunset, reloads the local SigLIP index and uses a centered crop. Each title contains a different name. The test removes the third letter of each name.

| Query | Correct URL first |
| --- | ---: |
| Same crop for every target | 1/12 |
| Crop plus misspelled name | 12/12 |

This isolates ambiguity by design. A single fixed visual ranking can only be right once. The result does not estimate overall accuracy or live-site performance. A misleading word that occurs in a different title can promote the wrong source.

The desktop filters by time and tag before selecting up to 200 visual candidates. It returns up to 30. The first 12 distinct normalized query terms count equally. A full match adds up to 0.18 in total to the ranking score. A one-edit match gets 60% credit for words of 5–24 characters with the same initial. Matching checks the first 12,000 characters of each of the title, application name and OCR text. Suggestions outside the visual cutoff cannot be recovered by a word. The [API tests](../tests/test_visual_search.py) cover an item outside the first 30, irrelevant words, date intersections, hidden captures and omission of raw OCR from the response.

## End-to-end recovery

This measures the main promise: finding again something seen once. The first [end-to-end baseline](#recovery-from-imperfect-clues-version-1) is far below its targets. The image ranking results above cannot answer whether a recommendation was captured, linked and reopened correctly.

### Synthetic feed replay

Run `python -m unittest discover -s tests -p test_glimpse_recovery.py -v` with the project environment and Node.js 22. The [fixture](../browser-extension/tests/recovery-fixture.js) drives the real extension scripts against simulated browser objects. The [integration test](../tests/test_glimpse_recovery.py) then ingests the emitted documents into a temporary local database, searches by words with embeddings disabled, selects the expected result if present and exercises the detail panel's open button. The [renderer harness](../ui/tests/reopen.js) intercepts the external URL before a browser would be launched.

| Synthetic tasks | Before, delivered | After, delivered | Indexed | Correct link in first five | Expected URL handed off |
| --- | ---: | ---: | ---: | ---: | ---: |
| YouTube, English | 20/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| YouTube, French | 20/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| X, English | 20/25 | 25/25 | 25/25 | 25/25 | 25/25 |
| X, French | 20/25 | 25/25 | 25/25 | 25/25 | 25/25 |

Every fifth first send fails by construction. The item stays visible through the retry. Only delivery was measured before the fix. Replaying a committed document leaves 100 rows, and none of the 100 displayed links qualifies as a visit. The test removes one capture and verifies it leaves the text results.

These are development checks. Each clue reorders three words from the source text. The test chooses the correct hit among the first five using the expected URL. It measures neither visual understanding, unaided human selection, timing, site availability nor live browser layouts. The 20 initial misses do not estimate the failure rate in normal use.

### Separate text evaluation, version 1

Run `python tests/measure/feed.py`. The [fixed evaluation set](../browser-extension/tests/held-out.js) uses 100 different cards and clues, with new site IDs, subjects, objects and settings. The local text index is built in a separate disposable profile. No embeddings or screen images are used. Keep this version unchanged and use different examples when tuning ranking.

| Group | Delivered and indexed | First result | First five |
| --- | ---: | ---: | ---: |
| YouTube, English | 25/25 | 25/25 | 25/25 |
| YouTube, French | 25/25 | 25/25 | 25/25 |
| X, English | 25/25 | 20/25 | 25/25 |
| X, French | 25/25 | 20/25 | 25/25 |
| Total | 100/100 | 90/100 | 100/100 |

All 10 first-place misses occurred in the 20 tasks with the source-specific term omitted. Each of those queries fits a post and a recommendation equally well. The other four variations each placed 20/20 first, including reordered terms, an extra unrelated term, one substituted term and a one-character typo. The templates are small and repetitive. The result supports showing both sources when a clue is ambiguous. It cannot establish performance in an actual feed, on a large index or for visual clues.

### Individual feed images

Desktop 1.1.0 and extension 1.3.0 passed a small offline integration test. [Chromium](../browser-extension/tests/chromium-feed.cjs) renders three recommendations with the same title, then swaps the first two. The content script and service worker pass the results to the [local ingestion and search test](../tests/test_feed_picture.py). A fresh index reads the persisted embeddings.

| What the test checks | Observed result |
| --- | --- |
| A sunset and a blue diagram exchange positions | Both retained pictures still point to the correct video IDs. |
| A third card has an image from a protected origin | The text and direct link survive without any image. |
| Describe each readable picture in English and French with SigLIP 2 | All four queries ranked the correct item first. The detail view selected the corresponding preview and handed off the expected URL. |
| Delete the sunset after a search | It no longer appears in the warm search index. |

These are two generated pictures and four known queries. The pages, extension APIs, OCR response, network transport and operating system URL handoff are simulated. Chromium performs real layout, image decoding and canvas readback. The local visual model runs on the retained images. The test stops before external navigation. It cannot measure live-site coverage, capture latency in normal use or successful playback.

On Windows, install the project dependencies and optional visual model as described [above](#reproduce-the-run). Run from the repository root in PowerShell. A skipped model test means the visual path was not exercised.

```powershell
node --test browser-extension/tests/artwork.test.js
$env:RESEEN_TEST_CHROMIUM = "1"
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_feed_picture.py -v
```

### Public pages in Chrome

On Windows 11 with the unpacked 1.4.0 extension in an existing Chrome profile, we checked the public [NASA Artemis results](https://www.youtube.com/results?search_query=NASA+Artemis) and [NASA profile](https://x.com/NASA). The desktop was closed, the extension unpaired and automatic collection off. We used the popup to check links and image access, then manually requested a temporary preview. No card was saved to Reseen. These numbers describe individual positions in dynamic pages. Rows may overlap.

| Page and position | Detected links | Readable directly | Explicit browser readback errors | Manual previews |
| --- | ---: | ---: | ---: | ---: |
| YouTube, initial | 5 | 0 | 0 | Unmeasured |
| YouTube, after scrolling | 7 | 0 | 0 | Unmeasured |
| YouTube, further down | 6 | 0 | 1 | 0 |
| YouTube, next screen | 11 | 0 | 5 | 5 |
| X, profile header | 1 | 0 | 0 | Unmeasured |
| X, post with a photo | 1 | 0 | 0 | 1 |

Unclassified images may be cropped, occluded or unsupported. The direct and manual paths use different eligibility checks. A preview count does not establish correct pixel association, successful storage or later recovery. Repeat with independently labeled items and record source IDs locally. Verify save, restart, search, reopen, exclusion and deletion separately. Test Edge and other zoom levels before generalizing.

### Ranking repeated sources

The [source ranking tests](../tests/test_source_ranking.py) include 210 appearances of one item and four other links. A separate local timing sample with 1,195 repeats in 1,200 records improved the number of different links in the first five from one to five. Median text search across seven runs rose from about 30 to 111 ms in that case and from 29 to 32 ms with distinct links. These measurements cover an artificial corpus. The [desktop 1.6.0 visual test](../tests/test_visual_search.py) starts with six sightings of one video under two URL forms, then four distinct posts. The first five contain five distinct links after grouping and all ten sightings remain available with a sufficient result limit. This uses a controlled ranking. The reverse search pool is limited to 60 candidates without words and 200 with words. A long run of duplicates can still fill the pool.

### Recovery from imperfect clues, version 1

**Baseline, not a target reached.** Run `python tests/measure/recovery/run.py`. It asks 108 frozen questions (27 for each source and language, 12 for each kind of clue) about items seen in 12 synthetic feeds, and gives every loss a reason. Clues never copy more than three words of a title in a row. A [test](../tests/test_recovery_measure.py) fails if the frozen part changes. The 36 development questions use other subjects, drawings and layouts: `--part development` prints examples of losses, the frozen part never does.

One showing was recorded on 31 December 2026, then replayed on two builds: `67ba7f1`, before the evidence, trust and engine work, and `2b8602a`, after it. One item stayed on screen for less than the declared 0.5 seconds and is reported apart, which leaves 107 eligible tasks.

| Tasks still alive, before → after | Extension only | Screen only | Both |
| --- | ---: | ---: | ---: |
| Shown for 0.5 s or more | 107 → 107 | 107 → 107 | 107 → 107 |
| Delivered | 100 → 100 | 100 → 100 | 105 → 105 |
| Indexed | 53 → 53 | 100 → 100 | 100 → 100 |
| Returned at any rank | 26 → 26 | 46 → 46 | 49 → 49 |
| In the first five | 26 → 26 | 45 → 45 | 48 → 48 |
| First | 25 → 25 | 42 → 42 | 43 → 43 |
| Right link opens | 26 → 26 | 0 → 0 | 26 → 26 |

With both paths, the right item is in the first five for 48 of 107 tasks (45%, 95% Wilson interval 36–54) and its link opens for 26 (24%, 17–33). The targets below are 95% and 90%. No task changed rank between the two builds. What changed is honesty about absent items: 14 of 16 descriptions and 8 of 8 picture fragments of something never seen still return results, and the newer build now calls all 22 of them only suggestions; the older one never did. It also says so for 6 of the 48 items it does find.

| First five, both paths, same for both builds | Found |
| --- | ---: |
| Partial phrase | 12/12 |
| Wrong word | 10/12 |
| Typo | 9/12 |
| Nearby event | 8/12 |
| Other language | 3/12 |
| Colour | 2/12 |
| Layout | 1/12 |
| Picture without text | 1/12 |
| Fragment of the picture | 2/11 |
| YouTube, X | 27/54, 21/53 |
| English, French | 27/53, 21/54 |

**Largest loss with a single cause: X posts are refused as secrets.** The extension delivered 47 of the 53 eligible posts and the memory kept none. A post number has 19 digits, as on the live site, and the broad rule for card numbers in `daemon/redaction.py` matches any run of 13 to 19 digits, including inside an address. The extension is only told "refused" and the person is told nothing. Earlier synthetic posts had short numbers, which is why the text evaluation above reached 100%. Development example: "yesterday's bread sold as time travel", for a post that was received and not kept. With both paths, 21 posts are still found on a screenshot, which leads to the feed and not to the post.

`--without` removes one cause to see what it hides. These are separate showings, extension path only:

| Extension only | Right link opens |
| --- | ---: |
| As it is | 26/107 |
| `--without posts`: short post numbers (before, after) | 50/106, 51/106 |
| `--without posts --without pictures`: the page can also read its pictures (before) | 68/106 |

The next loss is pictures. As observed on [public pages](#public-pages-in-chrome), the browser does not let the extension read them, so no visual clue can succeed on that path. On screenshots the picture is kept as a small part of a whole screen, and visual clues find it in 6 of 47 tasks.

**Privacy and accounting.** Zero leaks in 10 rules on both builds: private mode, private window, site excluded on the desktop and in the extension, expired, deleted, revoked agent, hidden tab, tab covered by a dialog, permission withdrawn while browsing. A permitted neighbour was found each time, so an empty memory cannot pass. After a restart, 60 of 60 questions kept their rank. The measure explains every loss. The product does not: 7 eligible items were saved by neither path and it reports no gap for them, against a target of zero silent losses.

**What is real and what is simulated**

- Real: the extension and its service worker in Chromium (Electron 45), page layout, scrolling, zoom and display scale, painted pixels, Windows OCR, SigLIP 2, the storage, privacy, search and API code, and the details panel up to the address handed to Windows.
- Simulated: the pages, pictures, items and clues, all written for this test; the site addresses, answered locally; the desktop windows, clock and idle time given to the screen capture; the age of the memories; one pause of the local service. Electron needs a small adapter for incognito state, active tab and manual capture. In half of the sessions the service stops answering for 1.2 seconds.
- Not measured: live sites, Chrome and Edge themselves, a reading queue on a busy computer, the packaged app, and people. The clues are ours, not memories. "Right link" is not the 30-second exact recovery target, which needs a person.

Two showings never paint the same frames: over three showings of the frozen part, the screen path kept 89 to 101 of 107 items. Compare builds with `--keep FOLDER` then `--replay FOLDER`, never with two separate showings. The default run took 8 to 16 minutes on a 12-thread PC shared with other heavy work, above the 5 minutes intended; `--fast` (extension only) took 3 to 5 and the development part 3 to 8. Read times per stage in the report as indicative for the same reason.

**People.** The [protocol and local tool](../tests/measure/recovery/PEOPLE.md) for clues written 1 to 7 days later, against each person's usual tools, are ready and have been run on nobody. Orders are counterbalanced, timeouts and wrong items count at the limit, and nothing leaves the PC.

Method: [TREC tip-of-the-tongue](https://arxiv.org/html/2601.20671v1) for imperfect clues with separate development and test parts, [Lifelog Search Challenge](https://arxiv.org/html/2506.06743v2) for timed searches with penalties, [Wilson intervals](https://www.doi.org/10.1214/SS/1009213286) for small counts.

### Recovery from imperfect clues, after the two largest losses were fixed

31 December 2026, build `af5ae1d` with the fix of post numbers, extension path only (`--fast`). This is a separate showing of the same frozen questions, so small differences mean nothing. Local synthetic feeds, not live sites.

| Extension only | Baseline | Now |
| --- | ---: | ---: |
| Indexed | 53/107 | 107/107 |
| In the first five | 26/107 | 85/107 (79%, 95% Wilson interval 71-86) |
| Right link opens | 26/107 | 85/107 |
| YouTube, X: right link | 26/54, 0/53 | 45/54, 40/53 |

Two causes were removed. The number of a public post inside its exact address is no longer read as a payment card; a card number anywhere else is still refused ([tests](../tests/test_post_numbers.py)). The extension also reads again a public picture already on screen. Losses without a stated reason: 0.

**Still below the targets.** 22 items are kept but not found: clues in the other language succeed 3 times out of 12 and colours 6 out of 12. The next section measures every path on a later build.

### Recovery from imperfect clues, every path

1 January 2027, build `8f8f41e`, the same frozen questions in a new showing. One item shown too briefly is left out.

| | Extension only | Screen only | Both |
| --- | ---: | ---: | ---: |
| Indexed | 107/107 | 91/107 | 107/107 |
| In the first five | 85/107 (79%, 71-86) | 41/107 (38%, 30-48) | 85/107 (79%, 71-86) |
| Right link opens | 85/107 | 0/107 | 85/107 |

With the extension, every partial phrase, wrong word, typo and nearby event is found (48 of 48). The losses are clues in the other language (3 of 12), colors (6 of 12) and pictures without text (8 of 12). Adding the screen to the extension found nothing more here.

The screen alone finds the moment but never the link of the item: a screenshot knows the address of the page, not of each thing on it. It also lost 16 items that were on screen for half a second or more, without saying so.

No forbidden item came out in the 10 privacy rules, and after a restart the 60 questions repeated kept their rank. Something never seen still brings suggestions for 14 of 16 descriptions.

### Build the baseline before tuning

1. Reproduce one never-opened YouTube card and one X post on a local test feed with stable IDs. Include similar neighbors, a page refresh, duplicate appearances, a reordered feed and a failed save. Keep expected IDs and direct links outside the search index.
2. Expand to a held-out set of at least 100 eligible tasks, balanced across both sources and both languages. Reserve different items and queries for development. Vary dwell time, scrolling speed, zoom, display scale and model availability. Define the device, enabled sources, retention and minimum visible duration for each test in advance.
3. Use clues written without copying the exact title. Include color, layout, a partial phrase, an incorrect word and a nearby event. Include text-free pictures. Test the screen-only, extension-only and combined paths separately. Report unsupported cases and very short appearances separately, even if they fall outside a declared target.
4. Add negative controls for absent, private, excluded, expired and deleted items, revoked agents and an obscured tab. Never put private user data in a fixture or a public report. Repeat after restart and with the local service briefly offline.
5. On the packaged app, measure from the start of the search task to the correct destination opening. Verify the destination ID. Count a wrong link as a failure even if its preview looked right. Report a saved copy of an unavailable original separately.

### Proposed release targets

| Measure | How to count it | Target |
| --- | --- | --- |
| Correct source in the first five | Eligible tasks where the correct item appears in the first five distinct results, divided by all eligible tasks, including capture and indexing misses | At least 95% |
| Exact recovery | Eligible tasks where the user opens the expected source within 30 seconds, divided by all eligible tasks with available originals | At least 90% |
| Time to reopen | Median across the same available-source tasks, counting timeouts and wrong destinations at the 30-second limit | Under 10 seconds |
| Provenance | Results with a traceable source, time and explanation, including explicit missing-source states | 100% |
| Privacy violations | Forbidden recordings or disclosures through results, crops, metadata, exports, cached previews or agents in the test matrix | Zero |
| Silent loss | Expected observations with neither a saved item nor a reported gap in an instrumented replay | Zero |

Report counts, denominators, precision, false matches on absent queries and failures by stage. Keep capture gaps separate from ranking misses. Report language, platform and source breakdowns alongside the aggregate. Never count an excluded item as a retrieval miss or a duplicate as another success.

To claim an improvement over other tools, compare participants' usual tools on matched tasks in counterbalanced order. Report completion rates and timeouts for both methods. If the baseline cannot complete a task, report the difference in completion rates rather than a speed multiplier.

### Engineering targets to investigate

On declared reference hardware, measure warm p95 latency from submitting a query to usable results. Aim for under 100 ms for text across one million items and under 500 ms for visual retrieval on a stated index size. Report cold starts separately. Aim for under 2% average machine CPU during light use and under 250 MiB combined idle working set across desktop and service processes. Include hardware, active models, memory pressure, battery drain and storage growth per hour. Report costs alongside missed items so skipping work cannot appear as a performance win.

## Offline independence

The [Windows Sandbox configuration](../tests/clean_install/run.ps1) disables external networking. Its [test script](../tests/clean_install/inside.ps1) installs the packaged app, checks local search readiness, captures synthetic text, searches a local HTML page in Edge when available, exercises approved local clients and uninstalls. This demonstrates operation without an external connection for those tasks. A disabled network cannot establish whether a process attempted an outbound connection.

**Desktop 1.0.1 smoke test.** All 19 checks passed on Windows 11 Enterprise in Windows Sandbox with networking and clipboard redirection disabled. Installation took 31 seconds, first service response 21 seconds and the full run 189 seconds. The test reinstalled over the running app, added an OCR reader from local files, found text from a window and a local Edge page, checked agent approval and access, then verified that uninstall kept the memory. The Edge check used screen OCR. It did not load the extension or test a live feed.

**Desktop 1.1.0 smoke test.** All 20 checks passed in the same offline Windows Sandbox setup. Installation took 40 seconds, first service response 17 seconds and the full run 209 seconds. The extra check verifies that feed image retention is off by default. This is a reinstall over an open copy of the same version. Migration from older profiles remains unverified.

### Release checks still required

1. **Start from a saved copy.** Move the installer, unpacked extension, notices, checksums and optional [model files](../licenses/THIRD_PARTY_MODELS.md#offline-model-layout) to a fresh Windows profile. Block external traffic and leave loopback available. Record OS version and OCR languages. Use no account, cloud key or preexisting profile.
2. **Exercise core operations through the UI.** Before enabling capture, verify that history is empty. Choose a test source, capture a synthetic page, index a local PDF, search, inspect, reopen locally, restart, pause, revoke and delete. Verify disappearance after restart. A missing OCR language must produce an actionable message. Existing text and file search should stay usable.
3. **Repeat with optional features absent.** Decline model downloads and agent setup. Check that keyword search, export, settings and deletion remain available. Then load the verified local visual model and search for a scene without fetching anything. Test a missing or corrupted model and require an explicit error or a safe local fallback.
4. **Inspect connections independently.** Use isolated profiles and synthetic data. Observe DNS and outbound attempts by the desktop processes, workers and extension during startup, indexing, search, idle time and shutdown. Attribute browser and operating-system traffic separately. Require zero unexplained external attempts. Document every intentional connection with its trigger and destination. The built-in [network meter](../SECURITY.md#network-measure) has limited coverage.
5. **Rebuild without the maintainers.** Starting with a published source tag and a prepared cache of documented dependencies, verify that a contributor can build and run the complete application without private credentials. Test restoration from a user-held backup when that feature ships. Record failures separately from runtime connectivity.

Publish only the environment, test steps, aggregate counts and gaps. Do not attach real histories, tokens, recordings or network traces to public reports.

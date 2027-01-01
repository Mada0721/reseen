# Clues from real people, 1 to 7 days later

Not run on anyone yet. It answers one question: from what a person really remembers, does Reseen find the item more often and faster than the tools they already use?

**Who.** Volunteers who agree in writing, can stop at any time and can ask for `erase`. Give each one a number, not a name. Plan with 8 or more people and 12 items each; report every person who started.

**Day 0, 30 minutes.** The person browses YouTube or X as usual, with Reseen recording the sites they chose. A helper notes items that stayed on screen and were not opened, then runs `people.py N add` for each: address, title, and a reminder that names the item without its words. No item from a private window, an excluded site or a message.

**Day 1 to 7.** The person runs `people.py N clue`. They see the reminder only and write what they remember, before any search. Nobody helps and nothing is opened. A clue with three words of the title in a row is kept but not used.

**Same day, the searches.** `people.py N search` gives matched pairs from the same site: one item with Reseen, the other with the person's usual tools (browser history, site search, notes, an assistant they already use). The number of the person and of the pair decides which item gets which tool and which comes first, so that both orders are used equally.

**Counting.** The clock runs until the address of the opened item is pasted. Each search stops at 300 seconds; success within 30 seconds is reported too. A timeout, a wrong item or giving up is a failure and counts 300 seconds in the median. If the usual tools mostly fail, the report gives the two completion rates and no speed multiplier.

**Privacy.** Files stay in `data/measures/people` on the computer used, ignored by git, never read by Reseen and never sent. `people.py report` prints counts and times only. Delete the files when the numbers are published.

**Before saying "10x".** At least one tenth of the usual median time, on pairs finished with both methods, with the interval and the number of people next to it.

# Roadmap

Reseen has one job: help you find again what you saw on your computer, and reopen it. Everything below serves that.

## Before the first release

- [ ] Try the packaged app in Chrome and Edge, from the first start to deletion.
- [ ] Install it on a clean Windows 11, without a network connection.
- [ ] Sign the installer: Windows blocks it where Smart App Control is on.
- [ ] Publish the installer with its checksums and say whether it is signed.

## Next improvements

| Goal | Today |
| --- | --- |
| Open the right link for 90% of blurry memories | 85 of 107 on invented feeds, with the extension. None from screen capture alone: it leads to the page, not to the item |
| Find a page in French, or in another language, by its meaning | Works in English, poorly elsewhere |
| Find a picture by its colors | 6 of 12 |
| Use less than 2% of the processor in light use | About 4% |
| Keep more when you scroll very fast | 12 of 60 items at 0.15 seconds per screen, 60 of 60 at 0.6 |

How these were measured: [measurements](measurements.md).

Still to measure: a full working day (processor, battery, disk and what was missed), and how people who have never used it find something without help.

## Later, if people need it

- Find the moment of a video from its captions.
- Keep the conversations you choose to have with an AI.
- Say when you first saw something, and rebuild a page that disappeared from what was kept.
- macOS, Linux and mobile, and moving a memory between your own devices without a server.

## What Reseen will not become

A personal assistant. It does not read your mail or calendar, plan your day, score your productivity or write for you. There is no paid edition, account, advertising or Reseen server.

## Independence

If this project stopped tomorrow, your copy must keep working. This holds for every change:

- the whole application, its tests and its build are in this repository, under the MIT license;
- capture, search, encryption and permissions run on your computer;
- nothing about you or your use is sent to the maintainers;
- each feature that uses the network says so, and the rest works without it.

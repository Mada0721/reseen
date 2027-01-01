<img src="ui/assets/mark.svg" width="64" alt="">

# Reseen

**Your computer's memory. For you, and for your AIs.**

You saw it once: a video you never clicked, a sentence in a PDF, a page you closed yesterday. Reseen finds it again from whatever you remember, then reopens the source.

Free and open source. No account. Your memory stays encrypted on your PC.

**Windows 11 · English and French · MIT license**

[![Reseen finds again a recipe and a video seen a moment before](docs/images/demo.webp)](https://cdn.jsdelivr.net/gh/Mada0721/reseen@137e22cdbb13ec02f5999b8c564e2a6f7d0baaa6/docs/images/demo.mp4)

[Watch the whole demo, with sound (58 seconds)](https://cdn.jsdelivr.net/gh/Mada0721/reseen@137e22cdbb13ec02f5999b8c564e2a6f7d0baaa6/docs/images/demo.mp4)

![Search results for “electric bike 120 km”, each with its picture and the matching words](docs/images/search.png)

## What it does

| You remember… | Reseen… |
| --- | --- |
| A few words, even with a mistake | searches the text you saw, tolerates typos, and understands “yesterday evening” |
| A picture | finds it from a description, a piece of a screenshot or an area you select |
| “It was just after that video” | shows what came before and after, and your day in **Timeline** |
| What you were doing | lists the last session and reopens only what you choose |

![A day in Timeline, with each app in its own color and the screen at 08:40](docs/images/timeline.png)

These pictures show the real app on an invented day.

It can also share what you choose with any AI agent that runs on your computer. You see what the agent would receive, you accept each program, and you can end its access at any time. [Connect an agent](docs/ai-agents.md).

## Install

1. Download `Reseen-Setup` from the [latest release](../../releases/latest) and open it. You need Windows 11. Nothing else has to be installed, and it works without a network connection.
2. The installer is not signed yet, so Windows may say that it does not know the publisher: choose **More info**, then **Run anyway**. If **Smart App Control** is on, Windows blocks the installer and offers no such choice: Reseen cannot be installed there until it is signed. The release lists the checksum of each file in `SHA256SUMS.txt`.
3. To find the exact link of what you saw on a page, add the browser extension from the same release: unzip it, open `chrome://extensions` or `edge://extensions`, turn on **Developer mode**, choose **Load unpacked** and select the folder.

Reseen then lives near the clock.

### From this repository

You need Windows 11, [Python](https://www.python.org/downloads/) 3.11 or 3.12 and [Node.js](https://nodejs.org/) 22.12 or newer. In PowerShell, from this folder:

```powershell
.\install.bat
.\start.bat
```

The first command downloads the libraries and the text search model (91 MB).

To look around without recording anything of yours, [try it on an invented day](CONTRIBUTING.md#try-it-on-an-invented-day).

## First steps

1. In **Settings → Privacy**, block the apps and sites you never want kept. In **Settings → Security and copies**, copy your recovery key to a safe place outside this PC.
2. In **Settings → General**, turn on **Remember what I see on screen**. Nothing is recorded before that.
3. Look at a few pages, then press `Alt+Space` or `Ctrl+Shift+Space` and type what you remember.

Everything else is optional and off at first:

- **Pictures.** **Settings → Capture → Find an image by describing it** downloads a second model (412 MB) that runs on your PC.
- **Documents.** **Settings → Browser and folders** follows the folders you choose, including scanned PDFs.
- **Copied text.** **Settings → Privacy → Remember copied text**.

## Browser extension

Install it if you want the exact link of a video, post, article or product you only scrolled past. Screen capture alone finds the moment and the page it was on, not the link of each item. It works in Chrome and Edge, on the sites you allow.

1. Open `chrome://extensions` or `edge://extensions`, turn on **Developer mode**, choose **Load unpacked** and select the `browser-extension` folder.
2. In Reseen, choose **Settings → Browser and folders → Copy the key of the extension** and paste it into the extension.
3. Save a page by hand, or allow the sites to remember automatically.

LinkedIn, Facebook, Instagram, TikTok and Reddit say in their terms that they refuse this kind of tool. They stay off until you allow each one, and your account there could be limited. YouTube and X have rules about automated tools too. Screen capture does not depend on the extension.

## Your privacy

- **On your PC.** There is no Reseen server, account, advertising or usage tracking. Search works offline.
- **Encrypted.** The texts and pictures are encrypted for your Windows account. You can add a password.
- **Secrets.** Passwords, keys and card numbers that Reseen recognizes are hidden or refused before anything is saved. It can miss some.
- **Under your control.** Pause, block an app or a site, delete an item or everything, and choose how long to keep the rest. The default is 30 days.

An AI that runs online sends what it reads to its provider, and ending its access does not take that back. [Read the full security page](SECURITY.md).

## Known limits

- Reseen keeps what was visible long enough to be seen by the capture. Very fast scrolling can lose items.
- Searching by meaning, without any word of the page, works in English and poorly in French. Searching by words works in both.
- Some sites give the extension nothing: pages behind a consent wall, or with a password field.
- Light use costs about 4% of the processor on the computer where it was measured. Battery life has not been measured.
- Tested on Windows 11 only, on few computers. The installer is not signed, and Windows blocks it where Smart App Control is on.

[All the measurements, including the bad ones](docs/measurements.md).

## Learn more

- [Connect an AI agent](docs/ai-agents.md)
- [Security and privacy](SECURITY.md)
- [Roadmap](docs/roadmap.md)
- [Architecture](docs/architecture.md)
- [Measurements](docs/measurements.md)
- [Contribute](CONTRIBUTING.md)

Released under the [MIT license](LICENSE). The libraries and models keep [their own licenses](licenses/THIRD_PARTY_NOTICES.md).

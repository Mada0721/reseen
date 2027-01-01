/**
 * Reseen — Automatic capture
 * Registered by the service worker only on sites the person authorized.
 * The service worker applies the capture policy again before anything is sent.
 */
(() => {
  if (globalThis.__reseenCapture) return;
  globalThis.__reseenCapture = true;
  OmniGlimpses.start();

  const TICK_MS = 1000;
  const READ_SECONDS = 8;     // A page must stay visible this long to be remembered.
  const WATCH_SECONDS = 15;   // Same for a video, saved when the person leaves it.
  const MIN_CHARS = 200;

  let address = location.href;
  let seconds = 0;
  let done = false;
  let video = null;           // Latest snapshot of the current video.

  function send(document_) {
    done = true;
    try {
      chrome.runtime.sendMessage({ type: 'AUTO_INGEST', document: document_ }).catch(() => {});
    } catch (_) { clearInterval(timer); /* The extension was updated or removed. */ }
  }

  function leave() {
    if (!done && video) send(video);
    video = null;
  }

  function tick() {
    if (location.href !== address) {
      const sameVideo = OmniPolicy.youTubeId(address) &&
        OmniPolicy.youTubeId(address) === OmniPolicy.youTubeId(location.href);
      address = location.href;
      if (!sameVideo) {
        leave();
        seconds = 0;
        done = false;
      }
    }
    if (done || document.visibilityState !== 'visible') return;
    seconds += 1;

    const id = OmniPolicy.youTubeId(address);
    if (id) {
      if (seconds < WATCH_SECONDS || OmniExtract.videoPosition() === null) return;
      // Cheap position update each second; the full page is read again every 10 seconds.
      if (!video || seconds % 10 === 0) video = OmniExtract.snapshot();
      const position = OmniExtract.videoPosition();
      video.metadata.video_position = position;
      video.url = OmniPolicy.cleanUrl(address, position);
      video.content = video.content.replace(/^Player position [\d:]+$/m,
        `Player position ${OmniPolicy.formatTime(position)}`);
      return;
    }
    if (seconds < READ_SECONDS || seconds % READ_SECONDS) return;
    if (OmniExtract.hasSecretField()) return;
    const page = OmniExtract.snapshot();
    if (page.content.length >= MIN_CHARS) send(page);
  }

  const timer = setInterval(tick, TICK_MS);
  // YouTube changes video without reloading: keep the position of the one being left.
  document.addEventListener('yt-navigate-start', leave);
  window.addEventListener('pagehide', leave);
})();

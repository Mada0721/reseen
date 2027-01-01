// One user-initiated visible-tab image, local to the popup. No background capture.
(function expose(root) {
  function sameTab(tab, current) {
    return Boolean(current?.active && !current.incognito && !tab.incognito &&
      current.id === tab.id && current.windowId === tab.windowId && current.url === tab.url);
  }

  function match(before, after, width, height) {
    const matches = [];
    for (const { bounds, stamp, item } of after) {
      if (!before.some(row => row.item.url === item.url && row.item.content === item.content &&
          row.stamp === stamp && JSON.stringify(row.bounds) === JSON.stringify(bounds))) continue;
      const { left, top, right, bottom, viewportWidth: w, viewportHeight: h, scale } = bounds;
      if (![left, top, right, bottom, w, h, scale, width, height].every(Number.isFinite) ||
          w <= 0 || h <= 0 || scale <= 0 || left < 0 || top < 0 || right > w || bottom > h ||
          right - left < 64 || bottom - top < 36 || Math.abs(width - w * scale) > 1 ||
          Math.abs(height - h * scale) > 1) continue;
      const x = Math.ceil(left * width / w), y = Math.ceil(top * height / h);
      const pixels = [x, y, Math.floor(right * width / w) - x, Math.floor(bottom * height / h) - y];
      if (Math.min(...pixels.slice(2)) >= 24) matches.push({ item, pixels, bounds, stamp });
    }
    return matches;
  }

  async function capture(tab) {
    const check = async () => {
      const [current] = await chrome.tabs.query({ active: true, windowId: tab.windowId });
      if (!sameTab(tab, current)) throw new Error('Tab changed');
    };
    const sample = async () => {
      await check();
      const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id },
        func: url => globalThis.OmniGlimpses.regions(url), args: [tab.url] });
      if (!result) throw new Error('Page unavailable');
      return result;
    };
    const before = await sample();
    if (!before.length) return [];
    await check();
    const screenshot = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'png' });
    const after = await sample();
    await check();
    const image = new Image();
    image.src = screenshot;
    await image.decode();
    const results = [];
    for (const { item, pixels, bounds, stamp } of match(before, after, image.naturalWidth, image.naturalHeight)) {
      const canvas = document.createElement('canvas');
      const scale = Math.min(1, 384 / Math.max(...pixels.slice(2)));
      canvas.width = Math.round(pixels[2] * scale);
      canvas.height = Math.round(pixels[3] * scale);
      if (Math.min(canvas.width, canvas.height) < 24) continue;
      canvas.getContext('2d').drawImage(image, ...pixels, 0, 0, canvas.width, canvas.height);
      const data = canvas.toDataURL('image/jpeg', 0.82);
      if (data.length > 200000 || !data.startsWith('data:image/jpeg;base64,')) continue;
      item.feed_picture = { item_key: item.metadata.item_key, bounds, jpeg: data.split(',')[1] };
      results.push({ ...item, previewStamp: stamp, timestamp: Math.floor(Date.now() / 1000) });
    }
    return results;
  }
  root.OmniRegions = { sameTab, match, capture };
  if (typeof module !== 'undefined') module.exports = root.OmniRegions;
})(globalThis);

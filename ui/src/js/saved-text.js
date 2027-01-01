/**
 * The text of a capture, made readable. What the screen held comes line by line: sentences cut at the
 * edge of a column, menus, buttons, counters. Sentences are joined again, menus become one quiet line.
 * Nothing is lost: the text as it was captured stays one click away, and is what gets copied.
 */
const SavedText = (() => {
  const SAYS = /[\p{L}\p{N}]/u;
  const ENDS = /[.!?…:;»”")\]]$/;
  const wordsIn = line => line.match(/[\p{L}\p{N}'’-]+/gu) || [];

  const sentence = line => {
    const words = wordsIn(line).length;
    return words >= 6 || (words >= 4 && (line.length >= 45 || /[^.…][.!?]$/.test(line)));
  };

  /** [{ kind: 'text' | 'title' | 'menu', lines: [...] }] */
  function blocks(text) {
    const seen = new Set(), found = [];
    let apart = true;      // an empty line, or the start
    for (const raw of String(text || '').split(/\r?\n/)) {
      const line = raw.replace(/\s+/g, ' ').trim();
      if (!line) { apart = true; continue; }
      if (!SAYS.test(line) || (line.length === 1 && !/\p{N}/u.test(line))) continue;    // what an icon is read as
      const key = line.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      const last = found.at(-1);
      const continues = !apart && last?.kind === 'text' && !ENDS.test(last.lines.at(-1).slice(-1)) && /^[\p{Ll}\p{N}(«“"]/u.test(line);
      if (continues) last.lines[last.lines.length - 1] += ` ${line}`;
      else if (sentence(line)) {
        // A short line just above a paragraph is its title, when it says more than a button does.
        if (last?.kind === 'menu') {
          const said = wordsIn(last.lines.at(-1)).length;
          if (last.lines.length === 1 && said > 1) last.kind = 'title';
          else if (said > 3) found.push({ kind: 'title', lines: [last.lines.pop()] });
        }
        if (last?.kind === 'text' && !apart) last.lines.push(line);
        else found.push({ kind: 'text', lines: [line] });
      } else if (last?.kind === 'menu') last.lines.push(line);
      else found.push({ kind: 'menu', lines: [line] });
      apart = false;
    }
    return found;
  }

  const TOO_LONG = 200000;     // looking for close spellings in a longer document would freeze the window

  const FEW = 6;               // a name, a price and a button say something where they are

  /** Fills `root`. `match` is what the search found: { passage, words }. */
  function render(root, text, match) {
    const make = (tag, className, label = '') => {
      const node = document.createElement(tag);
      if (className) node.className = className;
      node.textContent = label;
      return node;
    };
    const words = text.length > TOO_LONG ? [] : match?.words || [];
    const marked = value => (words.length ? Search.markedText(value, { words }) : [document.createTextNode(value)]);
    const nodes = [];
    const proof = match && (match.passage || Search.excerptAround(text, words.join(' '), 320));
    if (proof && (match.passage || words.length)) {
      const quote = make('blockquote', 'text-proof');
      quote.append(make('strong', '', t('What matches your search')));
      const line = make('p', '');
      line.append(...marked(proof.replace(/\s+/g, ' ').trim()));
      quote.append(line);
      nodes.push(quote);
    }
    const found = blocks(text), says = found.some(({ kind }) => kind === 'text');
    const aside = [];        // long menus wait under the text instead of standing before it
    for (const { kind, lines } of found) {
      if (kind !== 'menu') {
        for (const line of lines) {
          const node = make(kind === 'title' ? 'h3' : 'p', '');
          node.append(...marked(line));
          nodes.push(node);
        }
        continue;
      }
      const row = make('p', 'text-menu');
      for (const line of lines) {
        const item = make('span', '');
        item.append(...marked(line));
        row.append(item);
      }
      if (says && lines.length > FEW) aside.push({ row, count: lines.length });
      else nodes.push(row);
    }
    if (aside.length) {
      const more = make('details', 'text-aside');
      more.append(make('summary', '', t('Menus and buttons ({n})', { n: aside.reduce((sum, { count }) => sum + count, 0) })), ...aside.map(({ row }) => row));
      nodes.push(more);
    }
    root.replaceChildren(...nodes);
  }

  return { blocks, render };
})();
if (typeof module !== 'undefined') module.exports = SavedText;

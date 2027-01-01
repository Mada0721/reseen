// Fixed text-only evaluation v1. Keep all titles and clues separate from the development fixture.
const { replay, youtube } = require('./feed');

const vocabulary = {
  en: {
    objects: ['lighthouse', 'bridge', 'bicycle', 'library', 'telescope'],
    settings: ['snow', 'fog', 'rain', 'sunshine', 'sand'],
    subjects: ['photography', 'animation'],
    variants: ['photo', 'cartoon'],
  },
  fr: {
    objects: ['phare', 'pont', 'vélo', 'bibliothèque', 'télescope'],
    settings: ['neige', 'brume', 'pluie', 'soleil', 'sable'],
    subjects: ['photographie', 'animation'],
    variants: ['photo', 'dessin'],
  },
};

async function heldOut() {
  const rows = [];
  for (const [language, words] of Object.entries(vocabulary)) {
    for (const [source, kind] of ['post', 'recommendation'].entries()) {
      for (const [i, object] of words.objects.entries()) {
        for (const [j, setting] of words.settings.entries()) {
          const n = rows.length + 201;
          const url = source ? 'https://www.youtube.com/watch?v=' + String(n).padStart(11, '0')
            : 'https://x.com/fieldnotes/status/' + (30000 + n);
          const subject = words.subjects[source];
          const title = [subject, object, setting].join(' · ');
          const clues = [
            ['reordered', [setting, subject, object]],
            ['missing', [setting, object]],
            ['typo', [object.slice(0, -2) + 'z' + object.slice(-1), subject, setting]],
            ['substitute', [words.variants[source], setting, object]],
            ['extra', [subject, setting, object, language === 'fr' ? 'rivière' : 'river']],
          ];
          const [variant, terms] = clues[(i + j) % clues.length];
          const feed = await replay(source ? youtube : 'https://x.com/home', url, title, null, language);
          await feed.sample();
          await feed.sample();
          rows.push({ url, language, kind, variant, clue: terms.join(' '), documents: feed.worker.sent });
        }
      }
    }
  }
  return rows;
}

heldOut().then(rows => process.stdout.write(JSON.stringify(rows)));

/**
 * Reseen — Language of the extension
 * English is the source text and the key; French is shown when the browser is in French.
 * Loaded before every other script that shows words.
 */
(function expose(root) {
  const FRENCH = {
    // ── Popup ──
    'Checking…': 'Vérification…',
    'Preview uses a temporary image of this tab. Only selected cards can be saved.': 'L’aperçu utilise une image temporaire de cet onglet. Seules les cartes choisies peuvent être enregistrées.',
    'Preview visible cards': 'Prévisualiser les cartes visibles',
    'Card previews {count}. Nothing saved.': 'Aperçus obtenus · {count}. Rien enregistré.',
    'No complete image found. Scroll slightly and try again.': 'Aucune image entière. Faites légèrement défiler la page et réessayez.',
    'Save this card': 'Enregistrer cette carte',
    'The page changed. Check again.': 'La page a changé. Relancez le test.',
    'Link saved. Image depends on desktop privacy settings.': 'Lien enregistré. L’image dépend des réglages de confidentialité de l’application.',
    'Check visible links and images': 'Tester les liens et images visibles',
    'One local check. Nothing will be saved.': 'Test local ponctuel. Rien ne sera enregistré.',
    'Links {links} · Readable images {pictures} · Blocked images {blocked}. Nothing saved.': 'Liens {links} · Images lisibles {pictures} · Images bloquées {blocked}. Rien enregistré.',
    'This page cannot be checked. Nothing saved.': 'Test impossible sur cette page. Rien enregistré.',
    'Running': 'Actif',
    'Reseen is closed': 'Reseen fermé',
    'Pairing key': 'Clé d’association',
    'Pair': 'Associer',
    'Copy the key from Reseen: Settings, Browser and folders.': 'Copiez la clé depuis Reseen : Paramètres, Navigateur et dossiers.',
    'This page': 'Cette page',
    'Keep its text and its link.': 'Garder son texte et son lien.',
    'Learn more': 'En savoir plus',
    'Check this page': 'Tester cette page',
    'Pair the extension': 'Associer l’extension',
    'Save this page': 'Enregistrer cette page',
    'Automatic saving': 'Enregistrement automatique',
    'Pages to remember': 'Pages à retenir',
    'Each item of a list': 'Chaque élément d’une liste',
    'With its own link, even without clicking': 'Avec son propre lien, même sans clic',
    'Its picture': 'Son image',
    'A small copy, when it is fully in view': 'Une petite copie, si elle est entièrement visible',
    'Today this covers YouTube and X only, as you accepted.': 'Pour l’instant, seuls YouTube et X sont concernés, comme vous l’avez accepté.',
    'Extend to all my allowed sites': 'Étendre à tous mes sites autorisés',
    '{site} forbids browser extensions that keep what it shows. Your account there could be limited. The choice is yours: the screen capture of the application, when it is on, can also remember this site.':
      '{site} interdit les extensions de navigateur qui conservent ce qu’il affiche. Votre compte pourrait y être limité. À vous de choisir : la capture d’écran de l’application, si elle est activée, peut aussi retenir ce site.',
    '{site} forbids keeping what it shows with an automatic tool, even while you are signed in. Your account there could be limited. The choice is yours: the screen capture of the application, when it is on, can also remember this site.':
      '{site} interdit de conserver ce qu’il affiche avec un outil automatique, même lorsque vous êtes connecté. Votre compte pourrait y être limité. À vous de choisir : la capture d’écran de l’application, si elle est activée, peut aussi retenir ce site.',
    '{site} forbids collecting what it shows without its written permission. Your account there could be limited. The choice is yours: the screen capture of the application, when it is on, can also remember this site.':
      '{site} interdit de collecter ce qu’il affiche sans son autorisation écrite. Votre compte pourrait y être limité. À vous de choisir : la capture d’écran de l’application, si elle est activée, peut aussi retenir ce site.',
    'Keeps a small copy of each picture fully in view. It is read again without your cookies, from the browser’s own copy or from its image server. This never takes an image of the tab. Also turn on “Keep the pictures of social feeds” in Reseen Settings, Browser and folders.':
      'Garde une petite copie de chaque image entièrement visible. Elle est relue sans vos cookies, depuis la copie du navigateur ou son serveur d’images. Aucune image de l’onglet n’est prise. Activez aussi « Garder les images des réseaux sociaux » dans Paramètres Reseen, Navigateur et dossiers.',
    'Articles, products, videos, posts and results visible in the active tab on allowed sites, even without clicking. Never in messages, mail, accounts, orders or forms.':
      'Articles, produits, vidéos, publications et résultats visibles dans l’onglet actif des sites autorisés, même sans clic. Jamais dans les messages, le courrier, les comptes, les commandes ou les formulaires.',
    'Shown on {site}': 'Affiché sur {site}',
    'YouTube recommendation': 'Recommandation YouTube',
    'X post by @{author}': 'Publication sur X de @{author}',
    'X post with an image by @{author}': 'Publication avec image sur X de @{author}',
    'None, only when I click': 'Aucune, seulement quand je clique',
    'Only the sites I allow': 'Uniquement les sites que j’autorise',
    'Every site, except exclusions': 'Tous les sites, sauf exclusions',
    'Allow': 'Autoriser',
    'Exclude': 'Exclure',
    'Allow {site}': 'Autoriser {site}',
    'Allow {site} anyway': 'Autoriser {site} quand même',
    'Exclude {site}': 'Exclure {site}',
    'Allowed and excluded sites': 'Sites autorisés et exclus',
    '{site} (excluded)': '{site} (exclu)',
    'Give access': 'Donner l’accès',
    'Remove': 'Retirer',
    'Remove {site}': 'Retirer {site}',
    'Nothing is saved unless you click.': 'Rien n’est enregistré sans votre clic.',
    'The browser only gives access to the sites in the list.': 'Le navigateur ne donne accès qu’aux sites de la liste.',
    'Common email, bank, sign-in and payment pages are left out. Add your own exclusions.':
      'Messageries, banques, pages de connexion et de paiement courantes sont écartées. Ajoutez vos propres exclusions.',
    'Saved to your memory.': 'Enregistré dans votre mémoire.',
    'Not saved: excluded page, private mode or sensitive content.':
      'Non enregistré : page exclue, mode privé ou contenu sensible.',
    'Pair the extension first.': 'Associez d’abord l’extension.',
    'Reseen is not responding. Open the app, then try again.':
      'Reseen ne répond pas. Ouvrez l’application puis réessayez.',
    'Access denied. The setting was not changed.': 'Accès refusé : réglage inchangé.',
    'Setting saved.': 'Réglage enregistré.',
    'Saving…': 'Enregistrement…',
    'Not enough text on this page.': 'Pas assez de texte sur cette page.',
    'Video saved at {time}.': 'Vidéo enregistrée à {time}.',
    'The browser does not allow reading this page.': 'Le navigateur ne permet pas de lire cette page.',
    'This pairing key is not valid.': 'Clé d’association invalide.',
    'Extension paired.': 'Extension associée.',
  };

  const pick = name => (/^fr(?:[-_]|$)/i.test(name || '') ? 'fr' : 'en');
  let language = pick(root.chrome?.i18n?.getUILanguage?.() || root.navigator?.language);

  /** The text in the language on screen; {name} is replaced by values.name. */
  function t(text, values = {}) {
    const words = (language === 'fr' && FRENCH[text]) || text;
    return words.replace(/\{(\w+)\}/g, (match, name) => (name in values ? String(values[name]) : match));
  }

  /** The text written in an HTML file; what scripts add goes through t(). */
  function translatePage(document) {
    document.documentElement.lang = language;
    const walker = document.createTreeWalker(document.body, 4 /* text */);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      const text = node.nodeValue.trim().replace(/\s+/g, ' ');
      if (text && t(text) !== text) node.nodeValue = t(text);
    }
    for (const node of document.querySelectorAll('[aria-label]')) {
      node.setAttribute('aria-label', t(node.getAttribute('aria-label')));
    }
  }

  const api = { FRENCH, t, translatePage, get language() { return language; },
    setLanguage(name) { language = pick(name); } };
  root.OmniText = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);

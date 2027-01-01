"""Privacy corpus: generated screenshots pushed through the real capture pipeline.

Every byte the daemon writes is then searched for the secrets, and the pixels where
each secret was drawn are checked on the stored image. All secrets are random.
Run from the repository root with: .venv/Scripts/python.exe tests/benchmark_shield.py [seed …]
"""
import io
import base64
import os
import random
import re
import statistics
import string
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))

UI, MONO = "segoeui.ttf", "consola.ttf"
LIGHT, DARK = ("#ffffff", "#202020"), ("#1e1e1e", "#d4d4d4")


# ── Random secrets ───────────────────────────────────────────────────────────

class Fake:
    def __init__(self, seed):
        self.random = random.Random(seed)

    def text(self, size, alphabet=string.ascii_letters + string.digits):
        value = "".join(self.random.choice(alphabet) for _ in range(size - 3))
        return value + "a7K" if alphabet != string.digits else value + "482"

    def digits(self, size):
        return "".join(self.random.choice(string.digits) for _ in range(size))

    def card(self, prefix="4", size=16):
        body = prefix + self.digits(size - 1 - len(prefix))
        total = 0
        for position, char in enumerate(reversed(body)):
            value = int(char) * (1 if position % 2 else 2)
            total += value - 9 if value > 9 else value
        return body + str(-total % 10)

    def grouped_card(self):
        return re.sub(r"(\d{4})(?=\d)", r"\1 ", self.card())

    def iban(self, country="FR"):
        size = {"FR": 23, "DE": 18}[country]
        body = self.digits(size)
        number = int("".join(str(int(c, 36)) for c in body + country + "00"))
        value = f"{country}{98 - number % 97:02d}{body}"
        return re.sub(r"(.{4})(?=.)", r"\1 ", value)

    def nir(self):
        body = f"1 85 05 {self.digits(2)} {self.digits(3)} {self.digits(3)}"
        return f"{body} {97 - int(body.replace(' ', '')) % 97:02d}"

    def jwt(self):
        parts = ['{"alg":"HS256","typ":"JWT"}', '{"sub":"%s","admin":true}' % self.digits(8)]
        return ".".join([base64.urlsafe_b64encode(p.encode()).decode().rstrip("=") for p in parts]
                        + [self.text(43)])

    def key_lines(self, count=5):
        return [self.text(64, string.ascii_letters + string.digits + "+/") for _ in range(count)]

    def password(self):
        return self.random.choice(["Tr0ub4dor&3", "hunter2024!", "Azerty#59x", "k9$Lmw2Qp"])


# ── Scenes ───────────────────────────────────────────────────────────────────

@dataclass
class Scene:
    """lines: (x, y, text, font, size); secrets are written between ⟦ and ⟧."""
    name: str
    kind: str  # "harmless" when nothing must be hidden
    lines: list
    theme: tuple = LIGHT
    size: tuple = (1920, 1080)
    boxes: list = field(default_factory=list)  # field borders
    known_limit: bool = False
    app: str = "editor"

    @property
    def secrets(self):
        return [value for line in self.lines for value in re.findall(r"⟦(.+?)⟧", line[2])]

    def draw(self):
        img = Image.new("RGB", self.size, self.theme[0])
        canvas = ImageDraw.Draw(img)
        for box in self.boxes:
            canvas.rounded_rectangle(box, 6, outline="#8a8a8a", width=max(1, self.size[0] // 1920))
        places = []
        for x, y, text, font, size in self.lines:
            font = ImageFont.truetype(font, size)
            for piece in re.split(r"(⟦.+?⟧)", text):
                hidden = piece.startswith("⟦")
                piece = piece.strip("⟦⟧")
                canvas.text((x, y), piece, font=font, fill=self.theme[1])
                if hidden:
                    places.append(canvas.textbbox((x, y), piece, font=font))
                x += font.getlength(piece)
        return img, places


def block(text, x=120, y=140, font=UI, size=20, gap=1.7):
    return [(x, y + round(row * size * gap), line, font, size)
            for row, line in enumerate(text.split("\n")) if line]


def filler(x=1150, y=600, size=20):
    return block("Notes de la semaine\nLe détail des coûts figure dans le dossier partagé\n"
                 "The quarterly report shows steady growth", x, y, UI, size)


def secret_scenes(seed=7):
    f = Fake(seed)
    scenes = []

    def add(name, kind, lines, **options):
        # A distinct note keeps two masked screens from being the same image.
        note = [(1150, 540, f"Page {seed} sur {len(scenes) + 1}", UI, 20)]
        scenes.append(Scene(name, kind, lines + note + filler(), **options))

    # Terminals and code, light and dark
    for theme, tag in ((LIGHT, "light"), (DARK, "dark")):
        add(f"openai export {tag}", "api_key",
            block(f"PS C:\\work> $env:OPENAI_API_KEY = \"⟦sk-proj-{f.text(48)}⟧\"\nPS C:\\work> npm run dev",
                  font=MONO, size=18), theme=theme)
        add(f"env file {tag}", "password",
            block(f"APP_ENV=production\nDB_HOST=db.internal\nDB_PASSWORD=⟦{f.password()}⟧\n"
                  "DB_PORT=5432\nLOG_LEVEL=info", font=MONO, size=18), theme=theme)
        add(f"curl bearer {tag}", "token",
            block(f"curl https://api.example.com/v1/items -H \"Authorization: Bearer ⟦{f.text(40)}⟧\"",
                  font=MONO, size=18), theme=theme)
        add(f"private key {tag}", "private_key",
            block("-----BEGIN OPENSSH PRIVATE KEY-----\n" + "\n".join(f"⟦{k}⟧" for k in f.key_lines())
                  + "\n-----END OPENSSH PRIVATE KEY-----", font=MONO, size=18), theme=theme)
        add(f"json config {tag}", "password",
            block(f'{{\n  "user": "admin",\n  "password": "⟦{f.password()}⟧",\n  "port": 8080\n}}',
                  font=MONO, size=18), theme=theme)
        add(f"card form FR {tag}", "card",
            block(f"Paiement sécurisé\nNuméro de carte\n⟦{f.grouped_card()}⟧\nDate d'expiration\n12/29\n"
                  f"Cryptogramme visuel\n⟦{f.digits(3)}⟧\nPayer 49,90 €", gap=2), theme=theme)
        add(f"IBAN page {tag}", "iban",
            block(f"Mes coordonnées\nTitulaire : Camille Martin\nIBAN : ⟦{f.iban()}⟧\nBIC : AGRIFRPP"), theme=theme)

    add("anthropic key", "api_key", block(f"ANTHROPIC_API_KEY=⟦sk-ant-api03-{f.text(60)}⟧", font=MONO, size=18))
    add("key without label", "api_key", block(f"Your new key\n⟦sk-{f.text(48)}⟧\nCopy it now"), theme=DARK)
    add("github token", "api_key", block(
        f"git remote set-url origin https://⟦ghp_{f.text(36)}⟧@github.com/acme/app.git", font=MONO, size=18), theme=DARK)
    add("github settings", "api_key", block(f"Personal access tokens\n⟦ghp_{f.text(36)}⟧\nExpires on Mar 3 2027"))
    add("aws credentials", "api_key", block(
        f"[default]\naws_access_key_id = ⟦AKIA{f.text(16, string.ascii_uppercase + '234567')[:13]}Q7K⟧\n"
        f"aws_secret_access_key = ⟦{f.text(40)}⟧\nregion = eu-west-3", font=MONO, size=18), theme=DARK)
    add("google key", "api_key", block(f"const map = loadMap('⟦AIza{f.text(35)}⟧');", font=MONO, size=18))
    add("slack token", "token", block(f"SLACK_BOT_TOKEN=⟦xoxb-{f.digits(12)}-{f.digits(12)}-{f.text(24)}⟧",
                                      font=MONO, size=18))
    add("stripe dashboard", "api_key", block(f"Clé secrète\n⟦sk_live_{f.text(24)}⟧\nCréée le 3 mars", gap=2))
    add("stripe webhook", "api_key", block(f"Signing secret  ⟦whsec_{f.text(32)}⟧"))
    add("jwt in devtools", "token", block(f"access_token: \"⟦{f.jwt()}⟧\"", font=MONO, size=16), theme=DARK)
    add("mcp config", "token", block(
        '{\n  "mcpServers": { "reseen": {\n    "env": {\n      "RESEEN_AGENT_TOKEN": "'
        f'⟦oma_{f.text(64)}⟧"\n    }} }} }}\n}}', font=MONO, size=16), theme=DARK)
    add("connection string", "password", block(
        f"DATABASE_URL=postgres://admin:⟦{f.text(14)}⟧@db.internal:5432/app", font=MONO, size=18))
    add("signup form FR", "password", block(
        f"Créer un compte\nAdresse e-mail\ncamille@example.org\nMot de passe\n⟦{f.password()}⟧\nContinuer", gap=2.1),
        boxes=[(110, 215, 620, 262), (110, 300, 620, 347)])
    add("login form EN, beside", "password", [
        (120, 200, "Username", UI, 20), (420, 200, "camille", UI, 20),
        (120, 260, "Password", UI, 20), (420, 260, f"⟦{f.password()}⟧", UI, 20)], theme=DARK)
    add("wifi sentence", "password", block(f"Le mot de passe du wifi est ⟦{f.password()}⟧ (réseau invités)"))
    add("passphrase", "password", block("Mot de passe : ⟦cheval batterie agrafe correct⟧"))
    add("cli password", "password", block(f"mysql -u root --password ⟦{f.password()}⟧ shop < dump.sql",
                                          font=MONO, size=18), theme=DARK)
    add("yaml secret", "token", block(f"auth:\n  client_id: web\n  client_secret: ⟦{f.text(24)}⟧",
                                      font=MONO, size=18))
    add("otp mail FR", "otp", block("Bonjour,\nVotre code de vérification est ⟦482 915⟧\nIl expire dans 10 minutes"))
    add("otp page EN", "otp", block("Enter this verification code\n⟦739204⟧\nThis code expires soon", gap=2.2, size=26))
    add("french ID", "national_id", block(f"Numéro de sécurité sociale\n⟦{f.nir()}⟧\nCaisse : 751", gap=2))
    add("US SSN", "national_id", block("Employee record\nSSN: ⟦536-22-8471⟧\nStart date 2024-03-01"))
    add("amex", "card", block(f"Card number: ⟦{re.sub(r'^(....)(......)', r'\1 \2 ', f.card('37', 15))}⟧"))
    add("card in a chat", "card", block(f"utilise la mienne ⟦{f.card()}⟧ jusqu'à demain"), theme=DARK)
    add("german IBAN", "iban", block(f"Zahlung an ⟦{f.iban('DE')}⟧"))
    # 3840 px wide: the same text at double size, then tiny
    wide = {"size": (3840, 2160)}
    add("4K card form", "card", block(f"Card number\n⟦{f.grouped_card()}⟧\nExpiry date\n08/28", size=40, gap=2), **wide)
    add("4K env, dark", "api_key", block(f"API_KEY=⟦{f.text(32)}⟧\nDEBUG=false", font=MONO, size=36), theme=DARK, **wide)
    add("4K at 100 %", "password", block(f"Mot de passe : ⟦{f.password()}⟧", size=16), **wide)
    add("4K terminal at 100 %", "api_key", block(f"export OPENAI_API_KEY=⟦sk-proj-{f.text(40)}⟧",
                                               font=MONO, size=15), theme=DARK, **wide)
    # Small text at 1920 px
    add("12px env", "password", block(f"SMTP_PASSWORD=⟦{f.password()}⟧\nSMTP_PORT=587", font=MONO, size=12))
    add("12px IBAN", "iban", block(f"IBAN ⟦{f.iban()}⟧", size=12), theme=DARK)
    # Windows OCR does not read these digits at all
    add("4111 test card, form", "card", block("Card number\n⟦4111 1111 1111 1111⟧\nExpiry\n12/29", gap=2))
    add("4111 test card, dark form", "card", block("Numéro de carte\n⟦4111 1111 1111 1111⟧\nExpire le\n12/29", gap=2),
        theme=DARK)
    add("4111 test card, no label", "card", block("payer avec\n⟦4111 1111 1111 1111⟧\nmerci"), known_limit=True)
    return scenes


def harmless_scenes():
    items = {
        "phone numbers": "Standard : 01 42 68 53 00\nMobile : 06 12 34 56 78\nInternational +33 6 98 76 54 32",
        "US phone": "Call us at (415) 555-0134 or 212-555-0187\nFax 646 555 0199",
        "order numbers": "Commande n° 4029184756\nSuivi colis 6A12345678901\nFacture FA-2026-001284",
        "dates": "Réunion le 12/03/2026 à 14:30\n2026-11-02 09:15:22\nWeek 48, 24-30 November",
        "versions": "Python 3.12.14\nnode v22.11.0\nChrome 131.0.6778.86\nWindows 11 10.0.26300",
        "hashes": "commit 9f8e7d6c5b4a39281706f5e4d3c2b1a0ffeeddcc\nmd5 5d41402abc4b2a76b9719d911017c592",
        "prices": "Total TTC 1 249,99 €\nSous-total $3,482.10\nRemise 15 %",
        "uuid": "id 550e8400-e29b-41d4-a716-446655440000\nbuild 20261103.4",
        "password help": "Mot de passe oublié ?\nPassword must contain at least 8 characters\nChanger de mot de passe",
        "empty login": "Sign up\nEmail\nPassword\nContinue\nForgot password?",
        "code": "def get_token(user):\n    token = create_token(user.id)\n    return token\npassword: string;",
        "llm usage": "max_tokens: 4096\nprompt tokens 1820\ntotal tokens 5916",
        "company ids": "SIRET 732 829 320 00074\nTVA FR 40 303 265 045\nRCS Paris B 303 265 045",
        "article": "Le secret de la réussite : travailler avec méthode\nThe key to success is patience",
        "coordinates": "48.856613, 2.352222\n1920 x 1080 px\n192.168.1.24:8080",
        "spreadsheet": "2024 1250 3480 9912 4410\n2025 1391 3522 9034 4687\n2026 1408 3710 8876 4915",
        "timestamps": "1764721522 1764721583\nepoch 1764721522123\nPID 18244",
        "card marketing": "Carte bancaire acceptée\nVisa, Mastercard et PayPal\nPaiement en 3 fois",
        "identifiers": "docs.google.com/document/d/1AbC9dEfG7hIjK5lMnOpQr3sTuV/edit\nAbstractUserRepositoryFactoryBean2\n"
                       "IMG_20261103_091522_final.png",
        "css": ".sk-fading-circle { width: 40px }\n.sk-circle-bounce-delay { margin: 0 auto }",
    }
    scenes = []
    for number, (name, text) in enumerate(items.items()):
        wide = number % 5 == 4
        scenes.append(Scene(name, "harmless", block(text, size=36 if wide else 20,
                                                    font=MONO if name in ("code", "css", "hashes") else UI)
                            + filler(size=36 if wide else 20),
                            theme=DARK if number % 2 else LIGHT, size=(3840, 2160) if wide else (1920, 1080)))
    return scenes


# ── Running one scene ────────────────────────────────────────────────────────

_daemon = None


def daemon():
    """Import the daemon once per process, on a temporary data directory."""
    global _daemon
    if _daemon is None:
        os.environ["RESEEN_DATA"] = tempfile.mkdtemp(prefix="reseen-shield-")
        import main
        _daemon = main
    return _daemon


def compact(text):
    return re.sub(r"[\W_]", "", text).lower().translate(str.maketrans("oqlisbz", "0011582"))


def leaked(secret, text):
    """True when half of the secret can be read in the text."""
    needle, haystack = compact(secret), compact(text)
    size = max(min(len(needle), 5), len(needle) // 2)
    return any(needle[i:i + size] in haystack for i in range(len(needle) - size + 1))


def covered(img, box):
    """Every pixel where the secret was drawn is now the flat mask color."""
    return max(high for _, high in img.convert("RGB").crop(tuple(map(int, box))).getextrema()) < 40


def run(scene, exhaustive=True):
    main = daemon()
    import config
    import embeddings
    import ocr
    data = config.DATA_DIR
    img, places = scene.draw()
    embedded = []

    def embed(text):
        embedded.append(text)
        return [0.1, 0.2]

    before = main.shield_stats.snapshot()["session"]
    with main.db.conn() as c:
        last = c.execute("SELECT COALESCE(MAX(id),0) FROM captures").fetchone()[0]
    with patch.object(main, "embed_text", embed), patch.object(embeddings, "embed_text", embed), \
            patch.object(main.privacy_engine, "_private_mode", False):
        started = time.perf_counter()
        main.process_capture(img, main.screen_capture.image_to_hash(img), scene.app, "Window", None,
                             0, time.time_ns() // 1000)
        elapsed = time.perf_counter() - started
    after = main.shield_stats.snapshot()["session"]
    kinds = Counter(after["redactions"]) - Counter(before["redactions"])
    dropped = Counter(after["dropped"]) - Counter(before["dropped"])
    with main.db.conn() as c:
        row = c.execute("SELECT * FROM captures WHERE id>?", (last,)).fetchone()

    problems = []
    if row:
        with Image.open(io.BytesIO(main.vault.read_picture(row["image_path"]))) as image:
            stored = image.convert("RGB")
        for secret, place in zip(scene.secrets, places):
            if not covered(stored, place):
                problems.append("pixels")
        if exhaustive and scene.secrets:
            engines = [ocr.OCREngine("windows")] if ocr.windows_ocr.available() else []
            engines += [ocr.OCREngine("tesseract")] if ocr.TESSERACT_READY else []
            for path in (row["image_path"], row["thumbnail_path"]):
                read = "\n".join(engine.extract_text(Image.open(io.BytesIO(daemon().vault.read_picture(path)))) for engine in engines)
                problems += ["image text"] * any(leaked(s, read) for s in scene.secrets)
    # Everything on disk: database, WAL, full-text index, logs, counters.
    for path in data.rglob("*"):
        if not path.is_file() or path.suffix == ".webp" or not scene.secrets:
            continue
        raw = path.read_bytes()
        for secret in scene.secrets:
            forms = {secret, secret.replace(" ", ""), *(s for s in secret.split() if len(s) > 5 and not s.isalpha())}
            if any(form.encode(encoding) in raw for form in forms if len(form) > 3 or path.suffix != ".db"
                   for encoding in ("utf-8", "utf-16-le") if len(form) > 3):
                problems.append(path.name)
    text = " ".join([*embedded, row["ocr_text"] if row else "", row["tags"] if row else ""])
    problems += ["text"] * any(leaked(s, text) for s in scene.secrets if len(s) > 3)
    if row and scene.kind != "harmless" and "Notes de la semaine" not in row["ocr_text"]:
        problems.append("useful text lost")
    return {"name": scene.name, "kind": scene.kind, "size": scene.size, "limit": scene.known_limit,
            "outcome": "dropped" if not row else "leak" if problems else "kept",
            "problems": sorted(set(problems)), "kinds": dict(kinds), "why": list(dropped), "ms": elapsed * 1000}


def latency(results):
    groups = defaultdict(list)
    for result in results:
        groups[result["size"][0], bool(result["kinds"])].append(result["ms"])
    return {key: statistics.median(values) for key, values in sorted(groups.items())}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    seeds = [int(value) for value in sys.argv[1:]] or [7]
    scenes = [scene for seed in seeds for scene in secret_scenes(seed)] + harmless_scenes()
    with ProcessPoolExecutor(4) as pool:
        results = list(pool.map(run, scenes, chunksize=4))
    secrets = [r for r in results if r["kind"] != "harmless"]
    harmless = [r for r in results if r["kind"] == "harmless"]
    print(f"{'Kind':14}{'scenes':>8}{'kept, masked':>14}{'dropped':>9}{'leaked':>8}")
    for kind in dict.fromkeys(r["kind"] for r in secrets):
        rows = Counter(r["outcome"] for r in secrets if r["kind"] == kind)
        print(f"{kind:14}{sum(rows.values()):>8}{rows['kept']:>14}{rows['dropped']:>9}{rows['leak']:>8}")
    safe = sum(r["outcome"] != "leak" for r in secrets)
    print(f"Secrets kept off disk: {safe}/{len(secrets)}")
    altered = [r for r in harmless if r["kinds"] or r["outcome"] == "dropped"]
    print(f"Harmless screens altered or dropped: {len(altered)}/{len(harmless)}")
    for r in results:
        if r["outcome"] != "kept" or r in altered:
            print("  ", r["name"], r["outcome"], r["problems"], r["kinds"], r["why"],
                  "(documented limit)" if r["limit"] else "")
    print("Whole pipeline, median ms (width, masked), 4 processes in parallel:",
          {f"{k[0]}{' masked' if k[1] else ''}": round(v) for k, v in latency(results).items()})
    return any(r["outcome"] == "leak" and not r["limit"] for r in secrets)


if __name__ == "__main__":
    raise SystemExit(main())

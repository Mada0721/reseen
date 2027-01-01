"""
Reseen — The memory is encrypted on the disk
One random key per computer account, kept in `memory.key` and wrapped by Windows (DPAPI), so
that only this account opens it. The database goes through SQLCipher (AES-256), journal
included; each picture is sealed with AES-256-GCM. A copied disk, a backup or another account
sees noise. A program running as the same person can still ask Windows for the key, unless
there is a password. A new password makes a new key: until the last file is written again with
it, `memory.key` holds both, so that an interruption loses nothing.
"""
import base64
import hashlib
import hmac
import logging
import os
import secrets
import sys
import threading
import time
import unicodedata
from contextlib import closing
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlcipher3 import dbapi2 as sqlite3

from config import CAPTURES_DIR, DATA_DIR, DB_PATH

log = logging.getLogger("reseen.vault")

KEY_PATH = DATA_DIR / "memory.key"
RECOVERY_PATH = DATA_DIR / "recovery-key.txt"   # put here by a person who lost the Windows account
SEALED = b"OMNIv1\0\0"
PLAIN_DATABASE = b"SQLite format 3\0"
_lock = threading.Lock()
_master: bytes | None = None
_older: list[bytes] = []       # keys that still open a part of the memory, while it is written again
_fits: dict[str, bytes] = {}   # which key opens each database, when there are several
_closer: tuple[bytes, bytes] | None = None   # salt and stretched password, to write memory.key again
_stored = b""                  # memory.key as it was read
_waiting = False               # a new key waits for the next start
_password = ""
PASSWORD = b"OMNIpw1\0"
KEYS = b"OMNIks1\0"
SHORTEST = 8


class Locked(RuntimeError):
    """The memory is there, but this Windows account cannot open it."""


class Renewing(RuntimeError):
    """A new key is replacing the old one: neither opens everything yet."""


class NeedsPassword(Locked):
    """The person protected the memory with a password that was not given, or is wrong."""


# ── The key ───────────────────────────────────────────────

def _windows():
    import win32crypt
    return win32crypt


def _wrap(key: bytes) -> bytes:
    return _windows().CryptProtectData(key, "Reseen memory", None, None, None, 0)


def _unwrap(blob: bytes) -> bytes:
    return _windows().CryptUnprotectData(blob, None, None, None, 0)[1]


def _write(path: Path, content: bytes):
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _header(path: Path, size: int = 16) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(size)
    except FileNotFoundError:
        return b""


def master() -> bytes:
    global _master
    with _lock:
        if _master is None:
            _master = _load()
        return _master


def use_password(password: str):
    global _password
    _password = password


def _stretch(password: str, salt: bytes) -> bytes:
    """Slow and heavy on purpose, so that guessing is too."""
    text = unicodedata.normalize("NFKC", password).encode()
    return hashlib.scrypt(text, salt=salt, n=2 ** 17, r=8, p=1, maxmem=2 ** 28, dklen=32)


def _close(content: bytes, closer: tuple[bytes, bytes]) -> bytes:
    nonce = secrets.token_bytes(12)
    return PASSWORD + closer[0] + nonce + AESGCM(closer[1]).encrypt(nonce, content, PASSWORD)


def _pack(keys: list[bytes]) -> bytes:
    return keys[0] if len(keys) == 1 else KEYS + b"".join(keys)


def _unpack(content: bytes) -> list[bytes]:
    if len(content) == 32:
        return [content]
    keys = [content[i:i + 32] for i in range(len(KEYS), len(content), 32)]
    if not content.startswith(KEYS) or not keys or len(keys[-1]) != 32:
        raise Locked("memory.key is damaged")
    return keys


def _open(blob: bytes, password: str) -> bytes:
    if not password:
        raise NeedsPassword("no password was given")
    try:
        return AESGCM(_stretch(password, blob[8:24])).decrypt(blob[24:36], blob[36:], PASSWORD)
    except InvalidTag as exc:
        raise NeedsPassword("the password is wrong") from exc


def has_password() -> bool:
    return _unwrap(KEY_PATH.read_bytes()).startswith(PASSWORD)


def check_password(password: str):
    """Before showing what opens the memory without it. Raises NeedsPassword when it is wrong."""
    stored = _unwrap(KEY_PATH.read_bytes())
    if stored.startswith(PASSWORD):
        _open(stored, password)


def set_password(new: str, current: str = ""):
    """An empty new password takes the protection away. A new one also brings a new key, so that an
    older copy of memory.key and the earlier recovery key open nothing of what is on the disk. This
    process goes on with the key it has; the next start writes the memory again with the new one."""
    global _waiting
    master()
    with _lock:
        stored = _unwrap(KEY_PATH.read_bytes())
        content = _open(stored, current) if stored.startswith(PASSWORD) else stored
        if new and len(new) < SHORTEST:
            raise ValueError("Too short")
        if new:
            content = _pack([secrets.token_bytes(32), *_unpack(content)])
            salt = secrets.token_bytes(16)
        _write(KEY_PATH, _wrap(_close(content, (salt, _stretch(new, salt))) if new else content))
        again = _unwrap(KEY_PATH.read_bytes())
        if (_open(again, new) if new else again) != content:
            _write(KEY_PATH, _wrap(stored))
            raise RuntimeError("The password was not kept")
        _waiting = _waiting or bool(new)


def _load() -> bytes:
    global _password, _older, _closer, _stored, _waiting
    _older, _closer, _stored, _waiting = [], None, b"", False
    _fits.clear()
    if RECOVERY_PATH.exists():
        key = read_code(RECOVERY_PATH.read_text(encoding="utf-8-sig"))
        if not _opens(DB_PATH, key):
            raise Locked("recovery-key.txt does not open this memory")
        _write(KEY_PATH, _wrap(key))
        shred(RECOVERY_PATH)
        return key
    if KEY_PATH.exists():
        try:
            key = _unwrap(KEY_PATH.read_bytes())
        except Exception as exc:
            raise Locked("This Windows account cannot open the memory. Save your recovery key as "
                         f"{RECOVERY_PATH} and start Reseen again.") from exc
        _stored = key
        if key.startswith(PASSWORD):
            key = _open(_stored, _password)
            if len(key) != 32:   # it will be written again without the older keys
                _closer = _stored[8:24], _stretch(_password, _stored[8:24])
            _password = ""
        key, *_older = _unpack(key)
        return key
    # A new key beside a memory sealed with another one would hide it for good.
    if _header(DB_PATH) not in (b"", PLAIN_DATABASE):
        raise Locked(f"memory.key is missing. Save your recovery key as {RECOVERY_PATH} "
                     "and start Reseen again.")
    key = secrets.token_bytes(32)
    _write(KEY_PATH, _wrap(key))
    if _unwrap(KEY_PATH.read_bytes()) != key:
        raise Locked("Windows did not keep the key")
    return key


def _part(purpose: str, key: bytes | None = None) -> bytes:
    return hmac.new(key or master(), b"omnimind " + purpose.encode(), hashlib.sha256).digest()


def recovery_code() -> str:
    """The key as groups of letters, with a check so that a typing mistake is seen."""
    key = master()
    if renewing():
        raise Renewing("The key is being replaced")
    text = base64.b32encode(key + hashlib.sha256(key).digest()[:3]).decode()
    return "-".join(text[i:i + 7] for i in range(0, len(text), 7))


def read_code(code: str) -> bytes:
    try:
        raw = base64.b32decode("".join(c for c in code.upper() if c.isalnum()))
    except ValueError:
        raw = b""
    if len(raw) != 35 or hashlib.sha256(raw[:32]).digest()[:3] != raw[32:]:
        raise Locked("The recovery key has a typing mistake")
    return raw[:32]


def is_open() -> bool:
    return _master is not None


# ── The database ──────────────────────────────────────────

def _key_of(path: Path) -> bytes:
    """While the key is being replaced, the database may still need the older one."""
    newest = master()
    if not _older:
        return newest
    if found := _fits.get(str(path)):
        return found
    file = path if isinstance(path, Path) else Path(str(path).removeprefix("file:///").removeprefix("file:").split("?")[0])
    for key in (newest, *_older):
        if _opens(file, key):
            _fits[str(path)] = key
            return key
    return newest


def connect(path=None, key: bytes | None = None, **options):
    """`key`: of a backup, which has its own."""
    path = path or DB_PATH   # an address (file:…?mode=ro) stays as it is
    key = _part("database", key or _key_of(path)).hex()
    c = sqlite3.connect(str(path), **options)
    try:
        c.execute(f"PRAGMA key=\"x'{key}'\"")
    except BaseException:
        c.close()
        raise
    return c


def _opens(path: Path, key: bytes) -> bool:
    if not path.exists():
        return False
    with closing(sqlite3.connect(str(path))) as c:
        try:
            c.execute(f"PRAGMA key=\"x'{_part('database', key).hex()}'\"")
            c.execute("SELECT count(*) FROM sqlite_master").fetchone()
            return True
        except sqlite3.DatabaseError:
            return False


def _content(c, schema="main") -> tuple:
    objects = c.execute(f"SELECT type,name,coalesce(sql,'') FROM {schema}.sqlite_master "
                        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    counts = [(name, c.execute(f'SELECT count(*) FROM {schema}."{name}"').fetchone()[0])
              for kind, name, _sql in objects if kind == "table"]
    return objects, counts, c.execute(f"PRAGMA {schema}.user_version").fetchone()[0]


def _move(source: Path, target: Path):
    """Another program may be reading the file for a moment."""
    for attempt in range(40):
        try:
            return os.replace(source, target)
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(.25)


def _copy(source, target: Path):
    """The whole database closed with the newest key, read back before it is trusted."""
    with closing(source) as c:
        target.unlink(missing_ok=True)
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = _content(c)
        c.execute(f"ATTACH DATABASE ? AS sealed KEY \"x'{_part('database').hex()}'\"", (str(target),))
        c.execute("SELECT sqlcipher_export('sealed')").fetchall()
        c.execute(f"PRAGMA sealed.user_version={int(before[2])}")
        c.execute("DETACH DATABASE sealed")
        # No -wal or -shm left beside the old file.
        if c.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise RuntimeError("Another program uses the memory; it was left as it was")
    with closing(connect(target)) as c:
        if _content(c) != before or c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("The encrypted copy differs; the memory was left as it was")
    with target.open("rb+") as handle:
        os.fsync(handle.fileno())


def renewing() -> bool:
    return _waiting or bool(_older)


def renew_database(path: Path = DB_PATH) -> bool:
    """Before anything opens it: the database goes under the newest key, or stays as it was."""
    master()                                       # reading memory.key tells whether there are older keys
    if not renewing():
        return False
    renewed, previous = path.with_name(path.name + ".renewed"), path.with_name(path.name + ".previous")
    if not path.exists() and previous.exists():    # stopped between the two renames
        _move(previous, path)
    if not path.exists():
        return False
    if _opens(path, master()):
        if previous.exists():                      # stopped before the older file was erased
            shred(previous)
        return False
    try:
        _copy(connect(path, timeout=10, isolation_level=None), renewed)
    except Exception as exc:                       # no room for a copy, for instance: the next start tries again
        renewed.unlink(missing_ok=True)
        log.error("The database keeps its older key for now: %s", type(exc).__name__)
        return False
    try:
        _move(path, previous)
    except OSError as exc:                         # another program is reading the file
        renewed.unlink(missing_ok=True)
        log.error("The database keeps its older key for now: %s", type(exc).__name__)
        return False
    try:
        _move(renewed, path)
    except OSError:
        _move(previous, path)
        return False
    _fits.clear()
    shred(previous)
    log.info("The database has its new key")
    return True


def finish_renewal(folder: Path = CAPTURES_DIR, others=(), pause: float = 1.0) -> bool:
    """Writes the pictures again with the newest key, then forgets the older ones. `others`: small
    files sealed in the same way. Rests as long as it works; a start continues where another stopped."""
    global _older, _closer, _stored
    if not _older or not _opens(DB_PATH, master()):
        return False
    newest, left = AESGCM(_part("pictures")), 0
    for path in [*others, *(Path(entry.path) for entry in (os.scandir(folder) if folder.is_dir() else ()))]:
        begun = time.monotonic()
        try:
            content = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
            if not content.startswith(SEALED):
                continue
            try:
                newest.decrypt(content[8:20], content[20:], SEALED)
                continue
            except InvalidTag:
                pass
            try:
                plain = unseal(content)
            except OSError:
                continue                           # damaged: no key opens it
            temporary = path.with_name(path.name + ".sealing")
            temporary.write_bytes(seal(plain))
            if path.exists():                      # not deleted meanwhile
                os.replace(temporary, path)
            else:
                temporary.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            left += 1
        finally:
            time.sleep(pause * (time.monotonic() - begun))
    if left:
        log.warning("%d files keep the older key until the next start", left)
        return False
    with _lock:
        if _unwrap(KEY_PATH.read_bytes()) != _stored:
            return False                           # the password changed meanwhile: the next start goes on
        content = _pack([_master])
        _write(KEY_PATH, _wrap(_close(content, _closer) if _closer else content))
        _older, _closer, _stored = [], None, b""
        _fits.clear()
    log.info("The whole memory has its new key")
    return True


def encrypt_database(path: Path = DB_PATH) -> bool:
    """Once, for a memory written by an earlier version. The readable file only goes after its
    encrypted copy was read back whole, and an interruption at any point loses nothing."""
    sealed, plain = path.with_name(path.name + ".sealed"), path.with_name(path.name + ".plain")
    if not path.exists() and plain.exists():       # stopped between the two renames
        _move(plain, path)
    if _header(path) != PLAIN_DATABASE:
        if path.exists() and plain.exists():       # stopped before the readable file was erased
            if not _opens(path, master()):
                raise Locked("The encrypted memory cannot be opened")
            shred(plain)
        return False
    _part("database")                              # the key is safely stored before anything else
    _copy(sqlite3.connect(str(path), timeout=10, isolation_level=None), sealed)
    _move(path, plain)
    _move(sealed, path)
    shred(plain)
    log.info("The memory is now encrypted")
    return True


# ── The pictures ──────────────────────────────────────────

def seal(content: bytes, key: bytes | None = None) -> bytes:
    nonce = secrets.token_bytes(12)
    return SEALED + nonce + AESGCM(_part("pictures", key)).encrypt(nonce, content, SEALED)


def unseal(content: bytes, keys=None) -> bytes:
    if not content.startswith(SEALED):
        if keys:
            raise OSError("Not sealed")
        return content                             # written by an earlier version
    for key in keys or (master(), *_older):
        try:
            return AESGCM(_part("pictures", key)).decrypt(content[8:20], content[20:], SEALED)
        except InvalidTag:
            continue
    raise OSError("A picture is damaged or was sealed with another key")


def read_picture(path) -> bytes:
    return unseal(Path(path).read_bytes())


def write_picture(path, content: bytes):
    _write(Path(path), seal(content))


def encrypt_pictures(folder: Path = CAPTURES_DIR, stop: threading.Event | None = None) -> int:
    """Seals in place what an earlier version left readable."""
    done = 0
    for entry in list(os.scandir(folder)) if folder.is_dir() else ():
        if stop and stop.is_set():
            break
        path = Path(entry.path)
        try:
            if not entry.name.endswith((".webp", ".avif")) or not entry.is_file(follow_symlinks=False):
                continue
            if _header(path, len(SEALED)) == SEALED:
                continue
            temporary = path.with_name(path.name + ".sealing")
            temporary.write_bytes(seal(path.read_bytes()))
            os.replace(temporary, path)
            done += 1
        except OSError:
            continue                               # deleted or read meanwhile: the next start finishes
    if done:
        log.info("Pictures encrypted: %d", done)
    return done


def shred(path: Path):
    """Overwrites a readable file before removing it. An SSD may still keep older blocks."""
    with path.open("rb+") as handle:
        left = os.fstat(handle.fileno()).st_size
        while left > 0:
            left -= handle.write(b"\0" * min(left, 1 << 20))
        handle.flush()
        os.fsync(handle.fileno())
    path.unlink()


if __name__ == "__main__":
    sys.exit(0 if _opens(DB_PATH, master()) else 1)

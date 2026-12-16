"""Persistent, single-password authentication for the HTTPS market pages."""
from contextlib import closing, contextmanager
from hashlib import scrypt, sha256
import secrets
import sqlite3
from time import time

from backend.app.core.config import data_root


LIFETIME = 30 * 24 * 3600
FAILURE_WINDOW = 5 * 60
MAX_FAILURES = 5


def path():
    return data_root() / "config" / "market_access.sqlite3"


def derive(password, salt):
    return scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3,
                  maxmem=64 * 1024 * 1024, dklen=32)


@contextmanager
def database():
    # Only the password setup command creates a database. Never initialize on a web request.
    with closing(sqlite3.connect(path().as_uri() + "?mode=rw", uri=True)) as db, db:
        yield db


def set_password(password):
    if not password or len(password) > 256:
        raise ValueError("密码不能为空或超过 256 个字符")
    salt = secrets.token_bytes(16)
    digest = derive(password, salt)
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.touch(mode=0o600, exist_ok=True)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, salt BLOB, digest BLOB)")
        db.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash BLOB PRIMARY KEY, expires INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS failures (at INTEGER)")
        db.execute("INSERT OR REPLACE INTO account VALUES (1, ?, ?)", (salt, digest))
        db.execute("DELETE FROM sessions")
        db.execute("DELETE FROM failures")


def token_hash(token):
    return sha256(token.encode()).digest()


def login(password, previous):
    # Serialize checks for the single shared account, including across worker restarts.
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        now = int(time())
        db.execute("DELETE FROM failures WHERE at <= ?", (now - FAILURE_WINDOW,))
        count, first = db.execute("SELECT count(*), min(at) FROM failures").fetchone()
        if count >= MAX_FAILURES:
            return None, first + FAILURE_WINDOW - now
        salt, digest = db.execute("SELECT salt, digest FROM account WHERE id=1").fetchone()
        if not secrets.compare_digest(derive(password, salt), digest):
            db.execute("INSERT INTO failures VALUES (?)", (now,))
            return None, 0
        db.execute("DELETE FROM failures")
        db.execute("DELETE FROM sessions WHERE expires <= ? OR token_hash = ?", (now, token_hash(previous)))
        db.execute("DELETE FROM sessions WHERE rowid IN "
                   "(SELECT rowid FROM sessions ORDER BY rowid DESC LIMIT -1 OFFSET 15)")
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES (?, ?)", (token_hash(token), now + LIFETIME))
        return token, 0


def valid(token):
    if len(token) != 43:
        return False
    with database() as db:
        return db.execute("SELECT 1 FROM sessions WHERE token_hash = ? AND expires > ?",
                          (token_hash(token), int(time()))).fetchone() is not None


def logout(token):
    if token:
        with database() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

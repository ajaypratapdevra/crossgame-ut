"""SQLite storage. Every write path runs inside ``BEGIN IMMEDIATE`` so writers are serialised.

The schema is deliberately plain SQL so it ports to PostgreSQL (swap ``BEGIN IMMEDIATE`` for
``SELECT ... FOR UPDATE`` on the wallet row and the import-usage row).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    nominal         REAL NOT NULL CHECK (nominal > 0),      -- UT per unit when healthy
    target_supply   REAL NOT NULL CHECK (target_supply > 0),-- healthy balance per active player
    income_ref      REAL NOT NULL CHECK (income_ref > 0),   -- typical daily earn per player (cap unit)
    rate            REAL NOT NULL,                          -- current UT per unit
    faucet_ema      REAL NOT NULL DEFAULT 0,                -- smoothed units/day entering the game
    last_snapshot_day INTEGER,
    secret          TEXT NOT NULL,
    created_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS rate_history (
    game_id TEXT NOT NULL REFERENCES games(id),
    day     INTEGER NOT NULL,
    rate    REAL NOT NULL,
    supply_index REAL NOT NULL,
    PRIMARY KEY (game_id, day)
);

CREATE TABLE IF NOT EXISTS wallets (
    id              TEXT PRIMARY KEY,
    created_at      REAL NOT NULL,
    last_convert_at REAL                                    -- drives the per-wallet cooldown
);

-- one wallet links to at most ONE account per game, and a game account belongs to at most ONE wallet
CREATE TABLE IF NOT EXISTS links (
    wallet_id       TEXT NOT NULL REFERENCES wallets(id),
    game_id         TEXT NOT NULL REFERENCES games(id),
    game_account_id TEXT NOT NULL,
    PRIMARY KEY (wallet_id, game_id),
    UNIQUE (game_id, game_account_id)
);

CREATE TABLE IF NOT EXISTS accounts (
    id             TEXT PRIMARY KEY,
    asset          TEXT NOT NULL,                           -- 'UT' or 'G:<game_id>'
    allow_negative INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS balances (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    balance    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS transfers (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL,                             -- sell | buy | swap | release
    wallet_id    TEXT,
    game_id      TEXT,
    idem_key     TEXT,
    request_hash TEXT,
    response     TEXT,
    created_at   REAL NOT NULL,
    UNIQUE (wallet_id, idem_key)
);

-- immutable, append-only; the sum of amounts per (transfer, asset) is always zero
CREATE TABLE IF NOT EXISTS entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_id INTEGER NOT NULL REFERENCES transfers(id),
    account_id  TEXT NOT NULL REFERENCES accounts(id),
    asset       TEXT NOT NULL,
    amount      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_transfer ON entries(transfer_id);
CREATE INDEX IF NOT EXISTS entries_account ON entries(account_id);

CREATE TABLE IF NOT EXISTS locks (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    wallet_id TEXT NOT NULL REFERENCES wallets(id),
    amount    INTEGER NOT NULL,
    unlock_at REAL NOT NULL,
    released  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS locks_due ON locks(released, unlock_at);

CREATE TABLE IF NOT EXISTS import_usage (
    game_id TEXT NOT NULL REFERENCES games(id),
    day     INTEGER NOT NULL,
    units   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (game_id, day)
);
"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Serialised write transaction."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")

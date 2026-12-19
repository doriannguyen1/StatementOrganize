"""SQLite storage for the budget: accounts, categories, monthly plans, transactions.

This module is the shared contract used by the sheet importer, the CSV
loader and the Budget pages. Money is stored as integer cents; dates as
'YYYY-MM-DD' text; months as 'YYYY-MM' text.

Conventions
-----------
* transactions.kind is 'expense', 'income' or 'transfer'.
* expense:  amount > 0 is money spent, < 0 is a refund. account_id = paid from.
* income:   account_id = deposited into.
* transfer: account_id = source, to_account_id = destination. amount > 0.
* Balance of an account = initial_balance + income into it + transfers into it
  - expenses from it - transfers out of it.
* import_key de-duplicates imports: see make_import_keys().
"""

import hashlib
import sqlite3
from collections import Counter
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "budget.db"
SCHEMA_VERSION = 1

ACCOUNT_KINDS = ["checking", "savings", "credit", "investment", "loan", "other"]
TXN_KINDS = ["expense", "income", "transfer"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS accounts (
    id                    INTEGER PRIMARY KEY,
    name                  TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind                  TEXT NOT NULL DEFAULT 'other'
                          CHECK (kind IN ('checking','savings','credit','investment','loan','other')),
    initial_balance_cents INTEGER NOT NULL DEFAULT 0,
    sort_order            INTEGER NOT NULL DEFAULT 0,
    archived              INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS categories (
    id                     INTEGER PRIMARY KEY,
    name                   TEXT NOT NULL COLLATE NOCASE,
    kind                   TEXT NOT NULL CHECK (kind IN ('expense','income')),
    sort_order             INTEGER NOT NULL DEFAULT 0,
    use_rollover           INTEGER NOT NULL DEFAULT 0,  -- unspent plan carries into later months
    initial_rollover_cents INTEGER NOT NULL DEFAULT 0,
    in_monthly_total       INTEGER NOT NULL DEFAULT 1,  -- counted in the month's "Actual" expense total
    archived               INTEGER NOT NULL DEFAULT 0,
    UNIQUE (name, kind)
);

CREATE TABLE IF NOT EXISTS budget_plan (
    category_id  INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    month        TEXT NOT NULL,          -- 'YYYY-MM'
    amount_cents INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category_id, month)
);

CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY,
    kind          TEXT NOT NULL CHECK (kind IN ('expense','income','transfer')),
    date          TEXT NOT NULL,         -- 'YYYY-MM-DD'
    amount_cents  INTEGER NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    category_id   INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    account_id    INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    to_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    source        TEXT NOT NULL DEFAULT 'manual',  -- e.g. 'sheet:Budget 2026', 'csv:activity.csv'
    import_key    TEXT UNIQUE,
    notes         TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Remembered name matches for adding statements: a name in the files (from_name)
-- is added as one of the budget's names (to_name). kind: account, expense, income.
CREATE TABLE IF NOT EXISTS name_matches (
    kind      TEXT NOT NULL CHECK (kind IN ('account','expense','income')),
    from_name TEXT NOT NULL COLLATE NOCASE,
    to_name   TEXT NOT NULL,
    PRIMARY KEY (kind, from_name)
);

-- Accounts the user has checked against their bank for a month (Monthly page).
CREATE TABLE IF NOT EXISTS account_checks (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    month      TEXT NOT NULL,            -- 'YYYY-MM'
    checked_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (account_id, month)
);

-- Statement rows the user deleted from the budget: adding the same statement
-- again doesn't bring them back (matched by import_key).
CREATE TABLE IF NOT EXISTS deleted_imports (
    import_key  TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    deleted_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Subscriptions the user added on the Subscriptions page (ones the app can't
-- find by itself, like yearly plans). match: text from the statement
-- description, to find its charges.
CREATE TABLE IF NOT EXISTS my_subscriptions (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    every_months INTEGER NOT NULL DEFAULT 1 CHECK (every_months > 0),
    match        TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Subscriptions the app found that the user removed (not really subscriptions).
CREATE TABLE IF NOT EXISTS hidden_subscriptions (
    sub_key   TEXT PRIMARY KEY,
    name      TEXT NOT NULL DEFAULT '',
    hidden_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_txn_date     ON transactions(date);
CREATE INDEX IF NOT EXISTS ix_txn_category ON transactions(category_id);
CREATE INDEX IF NOT EXISTS ix_txn_account  ON transactions(account_id);
CREATE INDEX IF NOT EXISTS ix_txn_to_acct  ON transactions(to_account_id);

-- Transactions with names instead of ids, amounts in dollars.
CREATE VIEW IF NOT EXISTS v_transactions AS
SELECT t.id, t.kind, t.date, substr(t.date, 1, 7) AS month,
       t.amount_cents / 100.0 AS amount, t.description,
       c.name AS category, a.name AS account, ta.name AS to_account,
       t.source, t.notes, t.import_key
FROM transactions t
LEFT JOIN categories c  ON c.id  = t.category_id
LEFT JOIN accounts   a  ON a.id  = t.account_id
LEFT JOIN accounts   ta ON ta.id = t.to_account_id;
"""


# ------------------------------------------------------------------ basics --

def connect(path=DB_PATH):
    """Open (and create if needed) the budget database."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.commit()
    return conn


def to_cents(value):
    """'$1,234.50' / '1234.5' / 1234.5 / '-3.00' -> int cents. Blank -> 0."""
    if value is None:
        return 0
    if isinstance(value, int):
        return value * 100
    if isinstance(value, float):
        return int(round(value * 100))
    text = str(value).strip().replace("$", "").replace(",", "")
    if not text:
        return 0
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    cents = int(round(float(text) * 100))
    return -cents if negative else cents


def to_iso_date(value):
    """datetime/date/'12/10/2026'/'2026-12-10'/'12/10/26' -> '2026-12-10'."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%m-%d-%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date: {value!r}")


def clean_name(name):
    """Names are compared after trimming spaces (the sheet has stray trailing spaces)."""
    return " ".join(str(name or "").split())


# ---------------------------------------------------------- import de-dupe --

def make_import_keys(rows):
    """Stable de-duplication keys for a batch of transactions.

    rows: iterable of dicts with kind, date (ISO), amount_cents, description,
    and account (name, the 'paid from' / 'deposited to' / source account).
    Identical rows in one batch (e.g. two $3.00 coffees on the same day) get
    different keys via an occurrence counter, so they are both kept. Importing
    the same rows again produces the same keys, so they are skipped.
    """
    seen = Counter()
    keys = []
    for r in rows:
        base = "|".join([
            r["kind"], r["date"], str(r["amount_cents"]),
            clean_name(r.get("description", "")).upper(),
            clean_name(r.get("account", "")).upper(),
        ])
        seen[base] += 1
        keys.append(hashlib.sha1(f"{base}|{seen[base]}".encode("utf-8")).hexdigest())
    return keys


# ---------------------------------------------------------- lookups / CRUD --

def get_or_create_account(conn, name, kind="other"):
    name = clean_name(name)
    if not name:
        return None
    row = conn.execute("SELECT id FROM accounts WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM accounts").fetchone()[0]
    return conn.execute("INSERT INTO accounts(name, kind, sort_order) VALUES (?, ?, ?)",
                        (name, kind, order)).lastrowid


def get_or_create_category(conn, name, kind):
    name = clean_name(name)
    if not name:
        return None
    row = conn.execute("SELECT id FROM categories WHERE name = ? AND kind = ?", (name, kind)).fetchone()
    if row:
        return row["id"]
    order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM categories WHERE kind = ?",
                         (kind,)).fetchone()[0]
    return conn.execute("INSERT INTO categories(name, kind, sort_order) VALUES (?, ?, ?)",
                        (name, kind, order)).lastrowid


def list_accounts(conn, include_archived=False):
    sql = "SELECT * FROM accounts" + ("" if include_archived else " WHERE archived = 0") + " ORDER BY sort_order, name"
    return [dict(r) for r in conn.execute(sql)]


def list_categories(conn, kind=None, include_archived=False):
    where, args = [], []
    if kind:
        where.append("kind = ?")
        args.append(kind)
    if not include_archived:
        where.append("archived = 0")
    sql = "SELECT * FROM categories" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY kind, sort_order, name"
    return [dict(r) for r in conn.execute(sql, args)]


def set_plan(conn, category_id, month, amount_cents):
    conn.execute(
        "INSERT INTO budget_plan(category_id, month, amount_cents) VALUES (?, ?, ?) "
        "ON CONFLICT(category_id, month) DO UPDATE SET amount_cents = excluded.amount_cents",
        (category_id, month, amount_cents))


def insert_transactions(conn, rows, source):
    """Insert a batch of transactions, skipping ones already imported.

    rows: dicts with kind, date (any format to_iso_date accepts), amount
    (dollars, any format to_cents accepts) or amount_cents, description,
    category (name or ''), account (name), to_account (name, transfers only),
    notes (optional). Unknown accounts and categories are created.
    Returns (inserted_count, skipped_count).
    """
    prepared = []
    for r in rows:
        kind = r["kind"]
        if kind not in TXN_KINDS:
            raise ValueError(f"Bad transaction kind: {kind!r}")
        cents = r["amount_cents"] if "amount_cents" in r else to_cents(r["amount"])
        prepared.append({
            "kind": kind,
            "date": to_iso_date(r["date"]),
            "amount_cents": cents,
            "description": str(r.get("description") or "").strip(),
            "category": clean_name(r.get("category", "")),
            "account": clean_name(r.get("account", "")),
            "to_account": clean_name(r.get("to_account", "")),
            "notes": r.get("notes", ""),
        })
    keys = make_import_keys(prepared)

    deleted = deleted_import_keys(conn, keys)
    inserted = skipped = 0
    with conn:
        for r, key in zip(prepared, keys):
            if key in deleted:  # deleted from the budget earlier: don't bring it back
                skipped += 1
                continue
            cat_kind = "income" if r["kind"] == "income" else "expense"
            cur = conn.execute(
                "INSERT OR IGNORE INTO transactions"
                "(kind, date, amount_cents, description, category_id, account_id, to_account_id, source, import_key, notes)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["kind"], r["date"], r["amount_cents"], r["description"],
                 get_or_create_category(conn, r["category"], cat_kind) if r["kind"] != "transfer" else None,
                 get_or_create_account(conn, r["account"]),
                 get_or_create_account(conn, r["to_account"]) if r["kind"] == "transfer" else None,
                 source, key, r["notes"]))
            if cur.rowcount:
                inserted += 1
            else:
                skipped += 1
    return inserted, skipped


def _keys_in(conn, table, keys):
    """Which of these import keys are in table (transactions or deleted_imports)."""
    keys, found = list(keys), set()
    for i in range(0, len(keys), 500):  # SQLite caps the number of ? per query
        chunk = keys[i:i + 500]
        found.update(r[0] for r in conn.execute(
            f"SELECT import_key FROM {table} WHERE import_key IN ({','.join('?' * len(chunk))})", chunk))
    return found


def deleted_import_keys(conn, keys):
    """Which of these import keys belong to statement rows deleted from the budget."""
    return _keys_in(conn, "deleted_imports", keys)


def known_import_keys(conn, keys):
    """Which of these import keys are in the budget, or were deleted from it (so
    adding the statement again must not bring them back)."""
    return _keys_in(conn, "transactions", keys) | deleted_import_keys(conn, keys)


def remember_deleted(conn, txn_ids):
    """Record statement-imported transactions about to be deleted, so adding the
    statement again doesn't bring them back. Call inside the deleting transaction."""
    for txn_id in txn_ids:
        conn.execute(
            "INSERT OR IGNORE INTO deleted_imports(import_key, description) "
            "SELECT import_key, description FROM transactions "
            "WHERE id = ? AND import_key IS NOT NULL AND source LIKE 'csv:%'", (int(txn_id),))


def month_bounds(month):
    """'2026-12' -> ('2026-12-01', '2027-01-01')"""
    y, m = map(int, month.split("-"))
    start = f"{y:04d}-{m:02d}-01"
    end = f"{y + (m == 12):04d}-{(m % 12) + 1:02d}-01"
    return start, end

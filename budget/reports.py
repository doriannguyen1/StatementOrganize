"""Budget math: monthly and annual summaries, account balances, saving edits.

No Streamlit here, so everything can be checked from a plain script.
All money is integer cents (columns end in ``_cents``); the pages convert
to dollars for display with ``dollars()``.

The rules copy the "Budget 2026" Google Sheet:

* Spent      = sum of expenses in the category that month (refunds are negative).
* Rollover   = only for categories with use_rollover: initial rollover
               + plan for earlier months of the same year
               - expenses in earlier months of the same year.
* Remaining  = Budgeted - Spent + Rollover.
* "Actual expenses" headline = Spent over categories with in_monthly_total = 1
  (uncategorized spending counts too).
* Account balance at month end = initial balance + income in + transfers in
  - expenses out - transfers out, for everything dated before the month ends.
"""

import calendar
import re

import pandas as pd

from budget import db as bdb
from budget.db import (TXN_KINDS, clean_name, month_bounds, to_iso_date)

MONTH_LABELS = [calendar.month_abbr[m] for m in range(1, 13)]  # Jan..Dec
UNCATEGORIZED = "Uncategorized"


def dollars(df, columns=None):
    """Copy of df with every *_cents column (or the given ones) turned into a dollars
    column named without the suffix."""
    out = df.copy()
    cols = columns or [c for c in out.columns if c.endswith("_cents")]
    for col in cols:
        out[col.removesuffix("_cents")] = out[col] / 100.0
        if col.endswith("_cents"):
            out = out.drop(columns=col)
    return out


def _year_start(month):
    return f"{month[:4]}-01"


# ------------------------------------------------------------------ months --

def transaction_months(conn):
    """Months ('YYYY-MM') that have any transactions, newest first."""
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT substr(date, 1, 7) FROM transactions ORDER BY 1 DESC")]


def budget_years(conn):
    """Years with transactions or plans, newest first."""
    rows = conn.execute(
        "SELECT substr(date, 1, 4) FROM transactions UNION SELECT substr(month, 1, 4) FROM budget_plan")
    return sorted({int(r[0]) for r in rows if r[0]}, reverse=True)


def is_empty(conn):
    txns = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    cats = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    return txns == 0 and cats == 0


# ----------------------------------------------------------------- monthly --

def expense_table(conn, month):
    """One row per expense category for the month.

    Columns: category_id, Category, in_monthly_total, use_rollover,
    budgeted_cents, spent_cents, rollover_cents (<NA> when the category does not
    roll over), remaining_cents. Hidden (archived) categories are left out, budget
    and all, unless they have spending that month. An Uncategorized row (category_id None) is
    added when there is uncategorized spending.
    """
    start, end = month_bounds(month)
    year_start = _year_start(month)
    rows = conn.execute(
        """
        SELECT c.id, c.name, c.in_monthly_total, c.use_rollover, c.archived,
               c.initial_rollover_cents,
               COALESCE((SELECT amount_cents FROM budget_plan p
                         WHERE p.category_id = c.id AND p.month = :month), 0) AS budgeted,
               COALESCE((SELECT SUM(amount_cents) FROM transactions t
                         WHERE t.kind = 'expense' AND t.category_id = c.id
                           AND t.date >= :start AND t.date < :end), 0) AS spent,
               COALESCE((SELECT SUM(amount_cents) FROM budget_plan p
                         WHERE p.category_id = c.id AND p.month >= :ystart AND p.month < :month), 0) AS plan_before,
               COALESCE((SELECT SUM(amount_cents) FROM transactions t
                         WHERE t.kind = 'expense' AND t.category_id = c.id
                           AND t.date >= :ydate AND t.date < :start), 0) AS spent_before
        FROM categories c
        WHERE c.kind = 'expense'
        ORDER BY c.sort_order, c.name
        """,
        {"month": month, "start": start, "end": end, "ystart": year_start,
         "ydate": f"{month[:4]}-01-01"}).fetchall()

    out = []
    for r in rows:
        if r["archived"] and not r["spent"]:
            continue
        rollover = (r["initial_rollover_cents"] + r["plan_before"] - r["spent_before"]
                    if r["use_rollover"] else None)
        out.append({
            "category_id": r["id"], "Category": r["name"],
            "in_monthly_total": bool(r["in_monthly_total"]), "use_rollover": bool(r["use_rollover"]),
            "budgeted_cents": r["budgeted"], "spent_cents": r["spent"], "rollover_cents": rollover,
            "remaining_cents": r["budgeted"] - r["spent"] + (rollover or 0),
        })

    uncategorized = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0), COUNT(*) FROM transactions "
        "WHERE kind = 'expense' AND category_id IS NULL AND date >= ? AND date < ?",
        (start, end)).fetchone()
    if uncategorized[1]:
        out.append({
            "category_id": None, "Category": UNCATEGORIZED, "in_monthly_total": True,
            "use_rollover": False, "budgeted_cents": 0, "spent_cents": uncategorized[0],
            "rollover_cents": None, "remaining_cents": -uncategorized[0],
        })
    cols = ["category_id", "Category", "in_monthly_total", "use_rollover", "budgeted_cents",
            "spent_cents", "rollover_cents", "remaining_cents"]
    df = pd.DataFrame(out, columns=cols)
    df["rollover_cents"] = df["rollover_cents"].astype("Int64")  # <NA> when no rollover
    return df


def income_table(conn, month):
    """One row per income category: category_id, Category, planned_cents,
    actual_cents, diff_cents (actual - planned). Uncategorized income gets its own row.
    Hidden categories are left out unless they have income that month."""
    start, end = month_bounds(month)
    rows = conn.execute(
        """
        SELECT c.id, c.name, c.archived,
               COALESCE((SELECT amount_cents FROM budget_plan p
                         WHERE p.category_id = c.id AND p.month = :month), 0) AS planned,
               COALESCE((SELECT SUM(amount_cents) FROM transactions t
                         WHERE t.kind = 'income' AND t.category_id = c.id
                           AND t.date >= :start AND t.date < :end), 0) AS actual
        FROM categories c
        WHERE c.kind = 'income'
        ORDER BY c.sort_order, c.name
        """, {"month": month, "start": start, "end": end}).fetchall()
    out = [{"category_id": r["id"], "Category": r["name"], "planned_cents": r["planned"],
            "actual_cents": r["actual"], "diff_cents": r["actual"] - r["planned"]}
           for r in rows if not (r["archived"] and not r["actual"])]
    unc = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0), COUNT(*) FROM transactions "
        "WHERE kind = 'income' AND category_id IS NULL AND date >= ? AND date < ?",
        (start, end)).fetchone()
    if unc[1]:
        out.append({"category_id": None, "Category": UNCATEGORIZED, "planned_cents": 0,
                    "actual_cents": unc[0], "diff_cents": unc[0]})
    return pd.DataFrame(out, columns=["category_id", "Category", "planned_cents",
                                      "actual_cents", "diff_cents"])


def account_balances(conn, month):
    """Per account: account_id, Account, kind, spent_cents (expenses paid from it
    this month), balance_cents (at the end of the month), last_date (latest
    transaction touching it before the month ends, or None).

    Archived accounts are left out unless they have a non-zero balance or
    spending that month.
    """
    start, end = month_bounds(month)
    rows = conn.execute(
        """
        SELECT a.id, a.name, a.kind, a.archived, a.initial_balance_cents,
               COALESCE((SELECT SUM(amount_cents) FROM transactions t
                         WHERE t.kind = 'expense' AND t.account_id = a.id
                           AND t.date >= :start AND t.date < :end), 0) AS spent,
               COALESCE((SELECT SUM(CASE
                           WHEN t.kind = 'income'   AND t.account_id    = a.id THEN  t.amount_cents
                           WHEN t.kind = 'transfer' AND t.to_account_id = a.id THEN  t.amount_cents
                           WHEN t.kind = 'expense'  AND t.account_id    = a.id THEN -t.amount_cents
                           WHEN t.kind = 'transfer' AND t.account_id    = a.id THEN -t.amount_cents
                           ELSE 0 END)
                         FROM transactions t
                         WHERE (t.account_id = a.id OR t.to_account_id = a.id)
                           AND t.date < :end), 0) AS change,
               (SELECT MAX(t.date) FROM transactions t
                 WHERE (t.account_id = a.id OR (t.kind = 'transfer' AND t.to_account_id = a.id))
                   AND t.date < :end) AS last_date
        FROM accounts a
        ORDER BY a.sort_order, a.name
        """, {"start": start, "end": end}).fetchall()
    out = []
    for r in rows:
        balance = r["initial_balance_cents"] + r["change"]
        if r["archived"] and not balance and not r["spent"]:
            continue
        out.append({"account_id": r["id"], "Account": r["name"], "kind": r["kind"],
                    "spent_cents": r["spent"], "balance_cents": balance, "last_date": r["last_date"]})
    return pd.DataFrame(out, columns=["account_id", "Account", "kind", "spent_cents",
                                      "balance_cents", "last_date"])


def checked_accounts(conn, month):
    """Ids of the accounts marked as checked for 'YYYY-MM'.

    A check is cleared once a transaction for that account (either side of a
    transfer) is added after it, dated in that month or earlier: the balance
    that was checked has changed.
    """
    with conn:
        conn.execute(
            "DELETE FROM account_checks WHERE month = ? AND EXISTS ("
            "  SELECT 1 FROM transactions t"
            "  WHERE (t.account_id = account_checks.account_id OR t.to_account_id = account_checks.account_id)"
            "    AND substr(t.date, 1, 7) <= account_checks.month"
            "    AND t.created_at > account_checks.checked_at)", (month,))
    return {r[0] for r in conn.execute(
        "SELECT account_id FROM account_checks WHERE month = ?", (month,))}


def set_account_checks(conn, month, account_ids, checked):
    """Mark (checked=True) or unmark the given accounts for 'YYYY-MM'."""
    with conn:
        for account_id in account_ids:
            if checked:
                conn.execute("INSERT OR IGNORE INTO account_checks(account_id, month) VALUES (?, ?)",
                             (int(account_id), month))
            else:
                conn.execute("DELETE FROM account_checks WHERE account_id = ? AND month = ?",
                             (int(account_id), month))


def monthly_summary(conn, month):
    """Everything the Monthly page shows, for 'YYYY-MM'.

    Returns a dict with DataFrames ``expenses``, ``income``, ``accounts`` (see
    the functions above) and ``totals``: planned_expenses_cents (all categories),
    planned_counted_cents (only categories counted in the monthly total),
    spent_all_cents (every expense category), actual_expenses_cents (headline:
    only categories counted in the monthly total), planned_income_cents,
    actual_income_cents, saved_cents (actual income - headline expenses),
    excluded_categories (names left out of the headline), accounts_spent_cents,
    accounts_balance_cents.
    """
    expenses = expense_table(conn, month)
    income = income_table(conn, month)
    accounts = account_balances(conn, month)
    counted = expenses[expenses["in_monthly_total"]]
    actual_expenses = int(counted["spent_cents"].sum())
    actual_income = int(income["actual_cents"].sum())
    excluded = expenses.loc[~expenses["in_monthly_total"], "Category"].tolist()
    totals = {
        "planned_expenses_cents": int(expenses["budgeted_cents"].sum()),
        "planned_counted_cents": int(counted["budgeted_cents"].sum()),
        "spent_all_cents": int(expenses["spent_cents"].sum()),
        "actual_expenses_cents": actual_expenses,
        "planned_income_cents": int(income["planned_cents"].sum()),
        "actual_income_cents": actual_income,
        "saved_cents": actual_income - actual_expenses,
        "excluded_categories": excluded,
        "accounts_spent_cents": int(accounts["spent_cents"].sum()),
        "accounts_balance_cents": int(accounts["balance_cents"].sum()),
    }
    return {"month": month, "expenses": expenses, "income": income,
            "accounts": accounts, "totals": totals}


# ------------------------------------------------------------------ annual --

def _grid(conn, year, kind):
    """Category x month grid of transaction sums (cents) for one kind."""
    cats = conn.execute(
        "SELECT id, name, archived FROM categories WHERE kind = ? ORDER BY sort_order, name",
        (kind,)).fetchall()
    sums = conn.execute(
        "SELECT category_id, CAST(substr(date, 6, 2) AS INTEGER) AS m, SUM(amount_cents) AS total "
        "FROM transactions WHERE kind = ? AND date >= ? AND date < ? "
        "GROUP BY category_id, m",
        (kind, f"{year:04d}-01-01", f"{year + 1:04d}-01-01")).fetchall()
    by_cat = {}
    for s in sums:
        by_cat.setdefault(s["category_id"], [0] * 12)[s["m"] - 1] = s["total"]

    rows = []
    for c in cats:
        values = by_cat.get(c["id"], [0] * 12)
        if c["archived"] and not any(values):
            continue
        rows.append([c["name"]] + values)
    if None in by_cat:
        rows.append([UNCATEGORIZED] + by_cat[None])
    df = pd.DataFrame(rows, columns=["Category"] + MONTH_LABELS)
    df["Total"] = df[MONTH_LABELS].sum(axis=1).astype("int64")
    df["Average"] = df["Total"] / 12.0
    return df


# Left out of the Annual page's spending total (still in its table and in Net savings).
NOT_ANNUAL_SPENDING = {"Fronting The Check"}


def annual_summary(conn, year):
    """Everything the Annual page shows for an int year.

    Returns a dict of DataFrames, all in cents:
    * ``income``   - Category, Jan..Dec, Total, Average (Total / 12)
    * ``expenses`` - same, every expense category (Housing etc. included)
    * ``summary``  - rows Income / Expenses / Net savings, columns Jan..Dec, Total, Average.
      Expenses leaves out NOT_ANNUAL_SPENDING (money paid for others, mostly paid
      back as Reimbursements income); Net savings still counts it, so it's what
      actually stayed in your accounts.
    * ``left_out`` - {category name: cents} of NOT_ANNUAL_SPENDING spent this year
    """
    year = int(year)
    income = _grid(conn, year, "income")
    expenses = _grid(conn, year, "expense")
    cols = MONTH_LABELS + ["Total"]
    inc = income[cols].sum(axis=0)
    spent_all = expenses[cols].sum(axis=0)
    others = expenses["Category"].isin(NOT_ANNUAL_SPENDING)
    exp = expenses.loc[~others, cols].sum(axis=0)
    left_out = {r["Category"]: int(r["Total"]) for _, r in expenses[others].iterrows() if r["Total"]}
    summary = pd.DataFrame([inc, exp, inc - spent_all], index=["Income", "Expenses", "Net savings"])
    summary = summary.astype("int64")
    summary["Average"] = summary["Total"] / 12.0
    summary.index.name = "Row"
    summary = summary.reset_index()
    return {"year": year, "income": income, "expenses": expenses, "summary": summary,
            "left_out": left_out}


def grid_dollars(df):
    """Annual grid in cents -> dollars (money columns only)."""
    out = df.copy()
    for col in MONTH_LABELS + ["Total", "Average"]:
        out[col] = out[col] / 100.0
    return out


# ------------------------------------------------------------ transactions --

def query_transactions(conn, start=None, end=None, kinds=None, category_ids=None,
                       include_uncategorized=False, account_ids=None, text=""):
    """Transactions matching the filters, newest first (cents, ids and names).

    start/end are ISO dates (inclusive). category_ids / account_ids are lists of
    ids (None = no filter); include_uncategorized adds rows with no category when
    category_ids is given. account_ids matches either side of a transfer.
    text matches description or notes (case-insensitive).
    """
    where, args = [], []
    if start:
        where.append("t.date >= ?")
        args.append(start)
    if end:
        where.append("t.date <= ?")
        args.append(end)
    if kinds:
        where.append(f"t.kind IN ({','.join('?' * len(kinds))})")
        args += list(kinds)
    if category_ids is not None:
        parts = []
        if category_ids:
            parts.append(f"t.category_id IN ({','.join('?' * len(category_ids))})")
            args += list(category_ids)
        if include_uncategorized:
            parts.append("t.category_id IS NULL")
        where.append("(" + " OR ".join(parts) + ")" if parts else "0")
    if account_ids:
        marks = ",".join("?" * len(account_ids))
        where.append(f"(t.account_id IN ({marks}) OR t.to_account_id IN ({marks}))")
        args += list(account_ids) * 2
    if text and text.strip():
        where.append("(t.description LIKE ? OR t.notes LIKE ?)")
        args += [f"%{text.strip()}%"] * 2
    sql = (
        "SELECT t.id, t.kind, t.date, t.amount_cents, t.description, t.category_id, "
        "c.name AS category, t.account_id, a.name AS account, t.to_account_id, "
        "ta.name AS to_account, t.notes, t.source "
        "FROM transactions t "
        "LEFT JOIN categories c ON c.id = t.category_id "
        "LEFT JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN accounts ta ON ta.id = t.to_account_id"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " ORDER BY t.date DESC, t.id DESC")
    rows = [dict(r) for r in conn.execute(sql, args)]
    return pd.DataFrame(rows, columns=["id", "kind", "date", "amount_cents", "description",
                                       "category_id", "category", "account_id", "account",
                                       "to_account_id", "to_account", "notes", "source"])


def _lookup(conn):
    cats = {(r["name"].lower(), r["kind"]): r["id"]
            for r in conn.execute("SELECT id, name, kind FROM categories")}
    accts = {r["name"].lower(): r["id"] for r in conn.execute("SELECT id, name FROM accounts")}
    return cats, accts


def _resolve(row, cats, accts):
    """Validate one transaction dict (names, dollars-or-cents) -> column values.
    Raises ValueError with a friendly message."""
    kind = row["kind"]
    if kind not in TXN_KINDS:
        raise ValueError(f"Unknown type “{kind}”.")
    try:
        date = to_iso_date(row["date"])
    except ValueError:
        raise ValueError(f"“{row['date']}” isn't a date.") from None
    cents = row.get("amount_cents")
    if cents is None:
        amount = row.get("amount")
        if amount is None or pd.isna(amount):
            raise ValueError("Every transaction needs an amount.")
        cents = int(round(float(amount) * 100))
    cents = int(cents)
    if kind == "transfer" and cents <= 0:
        raise ValueError("Transfer amounts must be more than $0.")

    category = clean_name(row.get("category") or "")
    category_id = None
    if kind != "transfer" and category:
        category_id = cats.get((category.lower(), kind))
        if category_id is None:
            raise ValueError(f"“{category}” isn't an {kind} category.")

    account = clean_name(row.get("account") or "")
    account_id = accts.get(account.lower()) if account else None
    if account and account_id is None:
        raise ValueError(f"Unknown account “{account}”.")
    to_account_id = None
    if kind == "transfer":
        to_account = clean_name(row.get("to_account") or "")
        if not account or not to_account:
            raise ValueError("Transfers need both a 'from' and a 'to' account.")
        to_account_id = accts.get(to_account.lower())
        if to_account_id is None:
            raise ValueError(f"Unknown account “{to_account}”.")
        if to_account_id == account_id:
            raise ValueError("A transfer can't go to the same account it comes from.")
    return {"kind": kind, "date": date, "amount_cents": cents,
            "description": str(row.get("description") or "").strip(),
            "category_id": category_id, "account_id": account_id, "to_account_id": to_account_id,
            "notes": str(row.get("notes") or "").strip()}


def add_transaction(conn, row, source="manual"):
    """Insert one transaction given names (kind, date, amount in dollars or
    amount_cents, description, category, account, to_account, notes). Returns its id."""
    cats, accts = _lookup(conn)
    v = _resolve(row, cats, accts)
    with conn:
        cur = conn.execute(
            "INSERT INTO transactions(kind, date, amount_cents, description, category_id, "
            "account_id, to_account_id, source, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (v["kind"], v["date"], v["amount_cents"], v["description"], v["category_id"],
             v["account_id"], v["to_account_id"], source, v["notes"]))
    return cur.lastrowid


def save_transaction_changes(conn, updates, delete_ids=()):
    """Apply edits in one SQL transaction (all or nothing).

    updates: list of dicts with id plus the same fields as add_transaction.
    Returns (updated_count, deleted_count). Raises ValueError (nothing saved)
    if any row is invalid.
    """
    cats, accts = _lookup(conn)
    resolved = []
    for row in updates:
        try:
            resolved.append((int(row["id"]), _resolve(row, cats, accts)))
        except ValueError as exc:
            desc = row.get("description") or ""
            raise ValueError(f"{row.get('date', '')} {desc}: {exc}".strip()) from None
    with conn:
        for txn_id, v in resolved:
            conn.execute(
                "UPDATE transactions SET kind = ?, date = ?, amount_cents = ?, description = ?, "
                "category_id = ?, account_id = ?, to_account_id = ?, notes = ? WHERE id = ?",
                (v["kind"], v["date"], v["amount_cents"], v["description"], v["category_id"],
                 v["account_id"], v["to_account_id"], v["notes"], txn_id))
        delete_ids = list(delete_ids)
        bdb.remember_deleted(conn, delete_ids)
        for txn_id in delete_ids:
            conn.execute("DELETE FROM transactions WHERE id = ?", (int(txn_id),))
    return len(resolved), len(list(delete_ids))


# -------------------------------------------------------------------- plan --

def plan_grid(conn, year):
    """Rows = non-archived categories (expense first, then income), columns
    category_id, kind, Category, Jan..Dec in cents."""
    year = int(year)
    cats = conn.execute(
        "SELECT id, name, kind FROM categories WHERE archived = 0 "
        "ORDER BY CASE kind WHEN 'expense' THEN 0 ELSE 1 END, sort_order, name").fetchall()
    plans = conn.execute(
        "SELECT category_id, CAST(substr(month, 6, 2) AS INTEGER) AS m, amount_cents "
        "FROM budget_plan WHERE month LIKE ?", (f"{year:04d}-%",)).fetchall()
    by_cat = {}
    for p in plans:
        by_cat.setdefault(p["category_id"], [0] * 12)[p["m"] - 1] = p["amount_cents"]
    rows = [[c["id"], c["kind"], c["name"]] + by_cat.get(c["id"], [0] * 12) for c in cats]
    return pd.DataFrame(rows, columns=["category_id", "kind", "Category"] + MONTH_LABELS)


def save_plan_grid(conn, year, grid_cents):
    """grid_cents: DataFrame with category_id and Jan..Dec in cents. Writes every
    cell of the year in one SQL transaction. Returns the number of cells changed."""
    year = int(year)
    old = plan_grid(conn, year).set_index("category_id")
    changed = 0
    with conn:
        for row in grid_cents.to_dict("records"):
            cid = int(row["category_id"])
            for i, label in enumerate(MONTH_LABELS):
                value = row[label]
                cents = 0 if value is None or pd.isna(value) else int(value)
                before = int(old.at[cid, label]) if cid in old.index else 0
                if cents == before:
                    continue
                conn.execute(
                    "INSERT INTO budget_plan(category_id, month, amount_cents) VALUES (?, ?, ?) "
                    "ON CONFLICT(category_id, month) DO UPDATE SET amount_cents = excluded.amount_cents",
                    (cid, f"{year:04d}-{i + 1:02d}", cents))
                changed += 1
    return changed


# ------------------------------------------------------- categories / accounts --

def _flag(value):
    return 1 if (value is not None and not pd.isna(value) and bool(value)) else 0


def _int(value, default=0):
    return default if value is None or pd.isna(value) else int(value)


def save_categories(conn, rows):
    """rows: dicts with id (None/NaN for new), name, kind, sort_order, use_rollover,
    initial_rollover_cents, in_monthly_total, archived. Updates by id (so renames
    keep history) and inserts new ones, in one SQL transaction.
    Returns (updated, added). Raises ValueError (nothing saved) on bad input."""
    seen = set()
    clean = []
    for r in rows:
        name = clean_name(r.get("name"))
        kind = r.get("kind")
        if not name:
            continue  # blank row the user added and left empty
        if kind not in ("expense", "income"):
            raise ValueError(f"Pick spending or income for “{name}”.")
        if (name.lower(), kind) in seen:
            raise ValueError(f"There are two {kind} categories called “{name}”.")
        seen.add((name.lower(), kind))
        raw_id = r.get("id")
        clean.append({
            "id": None if raw_id is None or pd.isna(raw_id) else int(raw_id),
            "name": name, "kind": kind, "sort_order": _int(r.get("sort_order")),
            "use_rollover": _flag(r.get("use_rollover")),
            "initial_rollover_cents": _int(r.get("initial_rollover_cents")),
            "in_monthly_total": _flag(r.get("in_monthly_total", 1)),
            "archived": _flag(r.get("archived")),
        })
    old_kinds = {row["id"]: row["kind"] for row in conn.execute("SELECT id, kind FROM categories")}
    for c in clean:
        if c["id"] is not None and old_kinds.get(c["id"]) not in (None, c["kind"]):
            used = conn.execute("SELECT COUNT(*) FROM transactions WHERE category_id = ?",
                                (c["id"],)).fetchone()[0]
            if used:
                raise ValueError(f"“{c['name']}” already has {used} transactions, so it can't "
                                 "switch between spending and income. Make a new category instead.")
    updated = added = 0
    try:
        with conn:
            for c in clean:
                if c["id"] is None:
                    conn.execute(
                        "INSERT INTO categories(name, kind, sort_order, use_rollover, initial_rollover_cents, "
                        "in_monthly_total, archived) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (c["name"], c["kind"], c["sort_order"], c["use_rollover"],
                         c["initial_rollover_cents"], c["in_monthly_total"], c["archived"]))
                    added += 1
                else:
                    conn.execute(
                        "UPDATE categories SET name = ?, kind = ?, sort_order = ?, use_rollover = ?, "
                        "initial_rollover_cents = ?, in_monthly_total = ?, archived = ? WHERE id = ?",
                        (c["name"], c["kind"], c["sort_order"], c["use_rollover"],
                         c["initial_rollover_cents"], c["in_monthly_total"], c["archived"], c["id"]))
                    updated += 1
    except Exception as exc:  # sqlite3.IntegrityError: name clash with a category not in the table
        raise ValueError(f"Couldn't save categories: {exc}") from None
    return updated, added


def save_accounts(conn, rows):
    """rows: dicts with id (None/NaN for new), name, kind, initial_balance_cents,
    sort_order, archived. Same rules as save_categories. Returns (updated, added)."""
    from budget.db import ACCOUNT_KINDS
    seen = set()
    clean = []
    for r in rows:
        name = clean_name(r.get("name"))
        if not name:
            continue
        kind = r.get("kind") or "other"
        if kind not in ACCOUNT_KINDS:
            raise ValueError(f"“{kind}” isn't an account type.")
        if name.lower() in seen:
            raise ValueError(f"There are two accounts called “{name}”.")
        seen.add(name.lower())
        raw_id = r.get("id")
        clean.append({
            "id": None if raw_id is None or pd.isna(raw_id) else int(raw_id),
            "name": name, "kind": kind,
            "initial_balance_cents": _int(r.get("initial_balance_cents")),
            "sort_order": _int(r.get("sort_order")), "archived": _flag(r.get("archived")),
        })
    updated = added = 0
    try:
        with conn:
            for a in clean:
                if a["id"] is None:
                    conn.execute(
                        "INSERT INTO accounts(name, kind, initial_balance_cents, sort_order, archived) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (a["name"], a["kind"], a["initial_balance_cents"], a["sort_order"], a["archived"]))
                    added += 1
                else:
                    conn.execute(
                        "UPDATE accounts SET name = ?, kind = ?, initial_balance_cents = ?, sort_order = ?, "
                        "archived = ? WHERE id = ?",
                        (a["name"], a["kind"], a["initial_balance_cents"], a["sort_order"], a["archived"], a["id"]))
                    updated += 1
    except Exception as exc:
        raise ValueError(f"Couldn't save accounts: {exc}") from None
    return updated, added


# --------------------------------------------------------------- net worth --

ACCOUNT_GROUPS = {"checking": "Cash", "savings": "Cash", "investment": "Investments",
                  "credit": "Debts", "loan": "Debts"}
NET_WORTH_GROUPS = ["Cash", "Investments", "Debts", "Other"]


def net_worth_by_month(conn):
    """Account balances at the end of every month from the first transaction to
    the latest, summed by group (Cash, Investments, Debts, Other).

    Returns a DataFrame: month ('YYYY-MM'), plus one *_cents column per group and
    net_worth_cents (all of them together). Debts are negative.
    """
    months = sorted(transaction_months(conn))
    if not months:
        return pd.DataFrame(columns=["month", "net_worth_cents"])
    first, last = months[0], months[-1]
    out = []
    y, m = int(first[:4]), int(first[5:7])
    while f"{y:04d}-{m:02d}" <= last:
        month = f"{y:04d}-{m:02d}"
        acc = account_balances(conn, month)
        groups = acc["kind"].map(ACCOUNT_GROUPS).fillna("Other")
        sums = acc.groupby(groups)["balance_cents"].sum()
        row = {"month": month}
        for g in NET_WORTH_GROUPS:
            row[f"{g.lower()}_cents"] = int(sums.get(g, 0))
        row["net_worth_cents"] = int(acc["balance_cents"].sum())
        out.append(row)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return pd.DataFrame(out)


# ----------------------------------------------------------- subscriptions --

_NOISE = re.compile(r"^(aplpay|tst\*|sq \*|sp \*|pp\*|paypal \*)\s*", re.I)

# Housing costs (rent, utilities, renters insurance) are bills, not subscriptions.
NOT_SUBSCRIPTIONS = {"Rent & Utilities"}


def _merchant_key(description):
    """Description -> a key that stays the same from charge to charge: lowercase,
    payment-app prefixes and store/reference numbers dropped."""
    s = description.split("~")[0]  # Ally adds "~ Future Amount: ... ~ Tran: ..." to some
    s = _NOISE.sub("", s.strip().lower())
    s = re.sub(r"[#*]?\d[\d-]*", " ", s)        # store numbers, reference ids
    s = re.sub(r"[^a-z&.' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _is_monthly(dates, amounts):
    """At least 3 different months, about one charge a month on roughly the same
    day, few skipped months, and most charges within 10% (or $1) of the usual
    amount. A bill that lands on the same day nearly every month may vary more."""
    months = sorted({d[:7] for d in dates})
    if len(months) < 3 or len(dates) > 1.5 * len(months):
        return False
    y0, m0 = map(int, months[0].split("-"))
    y1, m1 = map(int, months[-1].split("-"))
    if len(months) < 0.7 * ((y1 - y0) * 12 + m1 - m0 + 1):
        return False
    days = [int(d[8:10]) for d in dates]
    usual_day = sorted(days)[len(days) // 2]
    on_day = [min(abs(d - usual_day), 31 - abs(d - usual_day)) <= 4 for d in days]
    if sum(on_day) < 0.75 * len(days):
        return False
    usual = pd.Series(amounts).median()
    close = [abs(a - usual) <= max(usual * 0.10, 100) for a in amounts]
    needed = 0.5 if sum(on_day) >= 0.9 * len(days) else 0.75
    return sum(close) >= needed * len(amounts)


def find_subscriptions(conn, active_days=45):
    """Charges that look like monthly subscriptions or bills (housing costs,
    see NOT_SUBSCRIPTIONS, are left out).

    Groups expenses by merchant (see _merchant_key). A merchant whose charges are
    monthly and steady counts as one subscription; otherwise each steady price
    it charges is checked on its own (one Apple bill line can hide several),
    unless it is charged more than four times a month (a shop, not a bill).

    Returns a DataFrame, biggest yearly cost first: Name (most common
    description), Category, usual_cents, charges, months, first_date, last_date,
    active (charged within active_days of the latest transaction), yearly_cents,
    key (stays the same between runs; used to remove one, see hide_subscription).
    """
    rows = conn.execute(
        """
        SELECT t.date, t.amount_cents, t.description, c.name AS category
        FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
        WHERE t.kind = 'expense' AND t.amount_cents > 0 AND t.description != ''
        ORDER BY t.date
        """).fetchall()
    cols = ["Name", "Category", "usual_cents", "charges", "months", "first_date",
            "last_date", "active", "yearly_cents", "key"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame([dict(r) for r in rows])
    df = df[~df["category"].isin(NOT_SUBSCRIPTIONS)]
    if df.empty:
        return pd.DataFrame(columns=cols)
    df["key"] = df["description"].map(_merchant_key)
    df = df[df["key"] != ""]
    latest = pd.Timestamp(conn.execute("SELECT MAX(date) FROM transactions").fetchone()[0])

    def summarize(g, key):
        usual = int(g["amount_cents"].median())
        last = g["date"].max()
        return {
            "Name": " ".join(g["description"].mode().iloc[0].split()),
            "Category": g["category"].mode().iloc[0] if g["category"].notna().any() else UNCATEGORIZED,
            "usual_cents": usual, "charges": len(g), "months": g["date"].str[:7].nunique(),
            "first_date": g["date"].min(), "last_date": last,
            "active": (latest - pd.Timestamp(last)).days <= active_days,
            "yearly_cents": usual * 12, "key": key,
        }

    found = []
    for key, g in df.groupby("key"):
        if _is_monthly(g["date"].tolist(), g["amount_cents"].tolist()):
            found.append(summarize(g, key))
            continue
        if len(g) > 4 * g["date"].str[:7].nunique():
            continue  # a shop visited many times a month, not a bill
        for amount, p in g.groupby("amount_cents"):
            if _is_monthly(p["date"].tolist(), p["amount_cents"].tolist()):
                found.append(summarize(p, f"{key}|{amount}"))
    out = pd.DataFrame(found, columns=cols)
    return out.sort_values(["active", "yearly_cents"], ascending=False, ignore_index=True)


# ------------------------------------------------- subscriptions you manage --

SUB_FREQUENCIES = {1: "Monthly", 3: "Every 3 months", 6: "Every 6 months", 12: "Yearly"}


def add_my_subscription(conn, name, amount_cents, every_months=1, match=""):
    """Add a subscription by hand. match: text from its statement description
    (optional), used to find its charges. Raises ValueError on bad input."""
    name = clean_name(name)
    if not name:
        raise ValueError("Give the subscription a name.")
    if not amount_cents or amount_cents <= 0:
        raise ValueError("Enter what it costs each time it charges.")
    if int(every_months) not in SUB_FREQUENCIES:
        raise ValueError("Pick how often it charges.")
    with conn:
        conn.execute("INSERT INTO my_subscriptions(name, amount_cents, every_months, match) VALUES (?, ?, ?, ?)",
                     (name, int(amount_cents), int(every_months), str(match or "").strip()))


def delete_my_subscription(conn, sub_id):
    with conn:
        conn.execute("DELETE FROM my_subscriptions WHERE id = ?", (int(sub_id),))


def hide_subscription(conn, key, name=""):
    """Remove a found subscription from the list (it isn't really one)."""
    with conn:
        conn.execute("INSERT OR IGNORE INTO hidden_subscriptions(sub_key, name) VALUES (?, ?)", (key, name))


def unhide_subscription(conn, key):
    with conn:
        conn.execute("DELETE FROM hidden_subscriptions WHERE sub_key = ?", (key,))


def hidden_subscriptions(conn):
    """{key: name} of found subscriptions the user removed."""
    return {r["sub_key"]: r["name"] for r in conn.execute(
        "SELECT sub_key, name FROM hidden_subscriptions ORDER BY name")}


def all_subscriptions(conn, active_days=45):
    """Found subscriptions (find_subscriptions) minus removed ones, plus the
    user's own. A found one whose name contains one of the user's match texts
    is left out, since the user's entry covers it.

    Same columns as find_subscriptions, plus source ("found" or "yours"), id
    (yours only) and every_months. For yours, usual_cents is the cost per month
    (a $120 yearly plan is $10 a month) and the dates and charge count come from
    expenses whose description contains its match text and whose amount is
    within 10% (or $1) of its price. Yours always count as
    active: delete them when they're canceled.
    """
    found = find_subscriptions(conn, active_days)
    hidden = hidden_subscriptions(conn)
    found = found[~found["key"].isin(hidden)].assign(source="found", id=None, every_months=1)
    rows = []
    for m in conn.execute("SELECT * FROM my_subscriptions ORDER BY name"):
        match = m["match"]
        charges = []
        if match:
            charges = conn.execute(
                "SELECT t.date, c.name AS category FROM transactions t "
                "LEFT JOIN categories c ON c.id = t.category_id "
                "WHERE t.kind = 'expense' AND instr(UPPER(t.description), UPPER(?)) > 0 "
                "  AND ABS(t.amount_cents - ?) <= MAX(? / 10, 100) "  # its price, not other shopping there
                "ORDER BY t.date", (match, m["amount_cents"], m["amount_cents"])).fetchall()
            found = found[~found["Name"].str.upper().str.contains(match.upper(), regex=False)]
        cats = pd.Series([c["category"] for c in charges if c["category"]], dtype=object)
        rows.append({
            "Name": m["name"], "Category": cats.mode().iloc[0] if len(cats) else "",
            "usual_cents": round(m["amount_cents"] / m["every_months"]), "charges": len(charges),
            "months": len({c["date"][:7] for c in charges}),
            "first_date": charges[0]["date"] if charges else None,
            "last_date": charges[-1]["date"] if charges else None,
            "active": True, "yearly_cents": round(m["amount_cents"] * 12 / m["every_months"]),
            "key": f"mine|{m['id']}", "source": "yours", "id": m["id"], "every_months": m["every_months"],
        })
    mine = pd.DataFrame(rows, columns=list(found.columns))
    out = pd.concat([found, mine], ignore_index=True) if len(mine) else found.reset_index(drop=True)
    return out.sort_values(["active", "yearly_cents"], ascending=False, ignore_index=True)

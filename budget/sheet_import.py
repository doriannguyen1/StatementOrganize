"""Import a yearly budget Google Sheet ("Budget 2026", "Budget 2025", ...),
exported as .xlsx, into budget.db.

Reads the Setup tab (categories, monthly plan, accounts) and the Expenses,
Income and Transfers tabs. The Monthly/Annual Summary tabs are reports and
are not imported: the app computes them from the data.

Each year is its own import (source 'sheet:Budget <year>'), so re-importing
one year never touches another.

The newest year imported is the anchor: its category settings and order and
its account starting balances are what the app uses. Importing an older year
adds history before it without changing any of that:
* categories and accounts the newest year doesn't have are added at the end,
  archived (they still show in the months they were used);
* account starting balances are adjusted so every balance from the newest
  year on stays exactly the same; accounts the newest year doesn't list are
  taken to be closed by then (balance 0). The older sheet's own starting
  balances are only compared, and differences are reported (they usually mean
  a sheet is missing some transactions, or an account was renamed);
* rows dated in the newest year or later are skipped: that year's sheet has them;
* data/sheet_renames.json (kept out of git) renames accounts and categories in
  older sheets only, for when a name meant something else back then:
  {"account": {"Old name": "Budget name"}, "expense": {...}, "income": {...}}

Usage:
    from budget import db as budget_db
    from budget.sheet_import import import_budget_workbook
    conn = budget_db.connect()
    report = import_budget_workbook("data/Budget 2026.xlsx", conn)
"""

import json
from pathlib import Path

import openpyxl

from budget import db as budget_db
from budget import load as budget_load

SOURCE_PREFIX = "sheet:Budget "
RENAMES_PATH = Path(__file__).resolve().parent.parent / "data" / "sheet_renames.json"


def load_renames(path=RENAMES_PATH):
    """{(kind, OLD NAME UPPER): new name} from the renames file, if there is one."""
    path = Path(path)
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {(kind, budget_db.clean_name(old).upper()): budget_db.clean_name(new)
            for kind, pairs in raw.items() for old, new in pairs.items()}


def source_for(year):
    return f"{SOURCE_PREFIX}{year}"

# Known typos in the sheet -> the real account name.
ACCOUNT_ALIASES = {"Chase Freeedom Flex": "Chase Freedom Flex"}

# Categories left out of the month's "Actual" expense total (as the sheet's
# Monthly Summary does: total - Housing - Fronting The Check).
NOT_IN_MONTHLY_TOTAL = {"housing", "fronting the check"}

MONTH_COLS = range(3, 15)          # C..N = January..December
HEADER_ROW, FIRST_DATA_ROW = 9, 10

# Setup tab layout
SETUP_YEAR_CELL = "C8"
INCOME_CAT_ROWS = range(16, 36)    # B16:B35
EXPENSE_CAT_ROWS = range(46, 71)   # B46:B70
ACCOUNT_ROWS = range(78, 103)      # B78:B102
COL_ROLLOVER, COL_INITIAL_ROLLOVER = 16, 17   # P, Q

# Data tab layout: tab -> (kind, column names for B..F). Older sheets (2023)
# have an extra Description column after Location in Expenses: it is skipped.
DATA_TABS = {
    "Expenses": ("expense", ["date", "amount", "description", "category", "account"]),
    "Income": ("income", ["date", "amount", "description", "account", "category"]),
    "Transfers": ("transfer", ["date", "amount", "description", "account", "to_account"]),
}


def guess_account_kind(name):
    n = name.lower()
    if "checking" in n:
        return "checking"
    if "savings" in n:
        return "savings"
    if any(w in n for w in ("401k", "roth", "invest", "indvidual", "individual", "hsa")):
        return "investment"
    if "student loan" in n:
        return "loan"
    if any(w in n for w in ("amex", "chase", "venturex", "bilt", "boa visa", "citibank", "wf signature")):
        return "credit"
    return "other"


def _is_blank(v):
    return v is None or (isinstance(v, str) and not v.strip())


def _truthy(v):
    if isinstance(v, str):
        return v.strip().upper() in ("TRUE", "YES", "1")
    return bool(v)


class _Names:
    """Cleans names, applies typo fixes and the saved name matches (Plan &
    setup -> Name matches), and records what was changed, for the report."""

    def __init__(self, matches=None, conn=None, renames=None):
        self.normalized = {}   # raw -> cleaned (whitespace only)
        self.aliased = {}      # "from -> to": count
        self.matches = matches or {}
        self.renames = renames or {}
        # Names differing only in capitals are the same: the budget's spelling
        # wins, then the first one seen.
        self.spelling = {"account": {}, "expense": {}, "income": {}}
        if conn is not None:
            for r in conn.execute("SELECT name FROM accounts"):
                self.spelling["account"][r["name"].upper()] = r["name"]
            for r in conn.execute("SELECT name, kind FROM categories"):
                self.spelling[r["kind"]][r["name"].upper()] = r["name"]

    def category(self, raw, kind):
        return self._match(kind, self._clean(raw))

    def account(self, raw):
        name = self._clean(raw)
        if name in ACCOUNT_ALIASES:
            name = self._count(name, ACCOUNT_ALIASES[name])
        return self._match("account", name)

    def _match(self, kind, name):
        if not name:
            return name
        to = self.renames.get((kind, name.upper())) or self.matches.get((kind, name.upper()))
        if to and to != name:
            name = self._count(name, to)
        same = self.spelling[kind].setdefault(name.upper(), name)
        return self._count(name, same) if same != name else name

    def _count(self, name, to):
        key = f"{name} -> {to}"
        self.aliased[key] = self.aliased.get(key, 0) + 1
        return to

    def _clean(self, raw):
        if _is_blank(raw):
            return ""
        raw = str(raw)
        name = budget_db.clean_name(raw)
        if name != raw:
            self.normalized[repr(raw)] = name
        return name


def _sheet_year(wb):
    return int(wb["Setup"][SETUP_YEAR_CELL].value)


def _read_setup(wb, conn, names, report, anchor):
    """anchor=True: this is the newest year, so its settings, order and
    starting balances win. Otherwise only missing names are added (archived)
    and starting balances are returned for comparison: {account_id: cents}."""
    ws = wb["Setup"]
    year = _sheet_year(wb)
    months = [f"{year:04d}-{m:02d}" for m in range(1, 13)]
    plan_rows = 0
    sheet_balances = {}

    for kind, rows in (("income", INCOME_CAT_ROWS), ("expense", EXPENSE_CAT_ROWS)):
        order = 0
        for r in rows:
            name = names.category(ws.cell(r, 2).value, kind)
            if not name:
                continue
            order += 1
            if kind == "expense":
                use_rollover = 1 if _truthy(ws.cell(r, COL_ROLLOVER).value) else 0
                initial = budget_db.to_cents(ws.cell(r, COL_INITIAL_ROLLOVER).value)
                in_total = 0 if name.lower() in NOT_IN_MONTHLY_TOTAL else 1
            else:
                use_rollover, initial, in_total = 0, 0, 1
            existed = conn.execute("SELECT 1 FROM categories WHERE name = ? AND kind = ?",
                                   (name, kind)).fetchone()
            cat_id = budget_db.get_or_create_category(conn, name, kind)
            if anchor:
                conn.execute(
                    "UPDATE categories SET sort_order=?, use_rollover=?, initial_rollover_cents=?, "
                    "in_monthly_total=?, archived=0 WHERE id=?",
                    (order, use_rollover, initial, in_total, cat_id))
            elif not existed:
                conn.execute(
                    "UPDATE categories SET use_rollover=?, initial_rollover_cents=?, in_monthly_total=?, "
                    "archived=1 WHERE id=?", (use_rollover, initial, in_total, cat_id))
                report["added_archived"].append(f"{name} ({kind} category)")
            for month, c in zip(months, MONTH_COLS):
                v = ws.cell(r, c).value
                if _is_blank(v):
                    continue
                budget_db.set_plan(conn, cat_id, month, budget_db.to_cents(v))
                plan_rows += 1
            report["categories"][kind] += 1

    order = 0
    for r in ACCOUNT_ROWS:
        name = names.account(ws.cell(r, 2).value)
        if not name:
            continue
        order += 1
        existed = conn.execute("SELECT 1 FROM accounts WHERE name = ?", (name,)).fetchone()
        acct_id = budget_db.get_or_create_account(conn, name, guess_account_kind(name))
        sheet_balances[acct_id] = budget_db.to_cents(ws.cell(r, 3).value)
        if anchor:
            conn.execute("UPDATE accounts SET sort_order=?, archived=0 WHERE id=?", (order, acct_id))
        elif not existed:
            conn.execute("UPDATE accounts SET archived=1 WHERE id=?", (acct_id,))
            report["added_archived"].append(f"{name} (account)")
        report["accounts"] += 1

    conn.commit()
    report["year"] = year
    report["plan_rows"] = plan_rows
    return sheet_balances


def _extra_description_col(ws, kind):
    """Older Expenses tabs: Date, Amount, Location, Description, Category, Account."""
    header = [str(ws.cell(HEADER_ROW, c).value or "").strip().lower() for c in range(2, 8)]
    return kind == "expense" and header[2:4] == ["location", "description"]


def _read_tab(ws, kind, fields, names, tab_report, before=None):
    """before: ISO date; rows on or after it are skipped (counted in tab_report)."""
    rows = []
    skip_extra = _extra_description_col(ws, kind)
    for r, values in enumerate(ws.iter_rows(min_row=FIRST_DATA_ROW, min_col=2, max_col=7, values_only=True),
                               start=FIRST_DATA_ROW):
        values = list(values) + [None] * (6 - len(values))
        values = values[:3] + values[4:] if skip_extra else values[:5]
        if all(_is_blank(v) for v in values):
            continue
        rec = dict(zip(fields, values))
        problem = None
        if _is_blank(rec["date"]):
            problem = "no date"
        elif _is_blank(rec["amount"]):
            problem = "no amount"
        else:
            try:
                budget_db.to_iso_date(rec["date"])
                amount = budget_db.to_cents(rec["amount"])
            except (ValueError, TypeError) as e:
                problem = str(e)
        if problem:
            tab_report["invalid"].append(f"row {r}: {problem}")
            continue
        if before and budget_db.to_iso_date(rec["date"]) >= before:
            tab_report["later_skipped"] += 1
            continue
        row = {
            "kind": kind,
            "date": rec["date"],
            "amount_cents": amount,
            "description": "" if rec["description"] is None else str(rec["description"]).strip(),
            "account": names.account(rec["account"]),
        }
        if kind == "transfer":
            row["to_account"] = names.account(rec["to_account"])
        else:
            row["category"] = names.category(rec["category"], kind)
            if not row["category"]:
                tab_report["uncategorized"] += 1
        rows.append(row)
    return rows


def imported_years(conn):
    """Years already imported from budget sheets."""
    years = set()
    for (src,) in conn.execute("SELECT DISTINCT source FROM transactions WHERE source LIKE ?",
                               (SOURCE_PREFIX + "%",)):
        tail = src[len(SOURCE_PREFIX):]
        if tail.isdigit():
            years.add(int(tail))
    return years


def balances_before(conn, day):
    """{account_id: balance at the start of day (ISO date)}."""
    return {r["id"]: r["initial_balance_cents"] + r["change"] for r in conn.execute(
        """
        SELECT a.id, a.initial_balance_cents,
               COALESCE((SELECT SUM(CASE
                           WHEN t.kind = 'income'   AND t.account_id    = a.id THEN  t.amount_cents
                           WHEN t.kind = 'transfer' AND t.to_account_id = a.id THEN  t.amount_cents
                           WHEN t.kind = 'expense'  AND t.account_id    = a.id THEN -t.amount_cents
                           WHEN t.kind = 'transfer' AND t.account_id    = a.id THEN -t.amount_cents
                           ELSE 0 END)
                         FROM transactions t
                         WHERE (t.account_id = a.id OR t.to_account_id = a.id) AND t.date < ?), 0) AS change
        FROM accounts a""", (day,))}


def _set_balance_on(conn, account_id, day, cents):
    """Set the starting balance so the balance at the start of day is cents."""
    now = balances_before(conn, day)[account_id]
    conn.execute("UPDATE accounts SET initial_balance_cents = initial_balance_cents + ? WHERE id = ?",
                 (cents - now, account_id))


def import_budget_workbook(xlsx_path, conn, replace=False, renames_path=RENAMES_PATH):
    """Import one year's budget workbook into the database. Returns a report dict.

    replace=True first deletes transactions previously imported from this
    year's sheet (source 'sheet:Budget <year>'), so an edited sheet can be
    re-imported. Without it, rows already in the database are skipped.
    """
    wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
    year = _sheet_year(wb)
    source = source_for(year)
    others = imported_years(conn) - {year}
    anchor_year = max(others | {year})
    anchor = anchor_year == year
    anchor_day = f"{anchor_year}-01-01"
    names = _Names(budget_load.load_name_matches(conn), conn,
                   renames=None if anchor else load_renames(renames_path))
    report = {
        "file": str(xlsx_path),
        "replaced": 0,
        "categories": {"expense": 0, "income": 0},
        "accounts": 0,
        "tabs": {},
        "anchor": anchor,
        "anchor_year": anchor_year,
        "added_archived": [],
        "balance_differences": [],
    }

    # Every balance from the newest year on is kept as it is now.
    kept = {} if anchor else balances_before(conn, anchor_day)

    if replace:
        with conn:
            report["replaced"] = conn.execute("DELETE FROM transactions WHERE source = ?", (source,)).rowcount

    sheet_balances = _read_setup(wb, conn, names, report, anchor)

    for tab, (kind, fields) in DATA_TABS.items():
        tab_report = {"read": 0, "inserted": 0, "duplicates_skipped": 0, "invalid": [], "uncategorized": 0,
                      "later_skipped": 0}
        rows = _read_tab(wb[tab], kind, fields, names, tab_report, before=None if anchor else anchor_day)
        tab_report["read"] = len(rows) + len(tab_report["invalid"]) + tab_report["later_skipped"]
        inserted, skipped = budget_db.insert_transactions(conn, rows, source=source)
        tab_report["inserted"], tab_report["duplicates_skipped"] = inserted, skipped
        report["tabs"][tab] = tab_report
    wb.close()

    year_day = f"{year}-01-01"
    with conn:
        if anchor:
            for acct_id, cents in sheet_balances.items():
                _set_balance_on(conn, acct_id, year_day, cents)
        else:
            # Accounts the newest year has keep their balances; ones it doesn't
            # list were closed by then.
            for acct_id in balances_before(conn, anchor_day):
                _set_balance_on(conn, acct_id, anchor_day, kept.get(acct_id, 0))
            got = balances_before(conn, year_day)
            names_by_id = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM accounts")}
            for acct_id, cents in sheet_balances.items():
                if got[acct_id] != cents:
                    report["balance_differences"].append(
                        (names_by_id[acct_id], cents, got[acct_id]))

    report["aliases_applied"] = names.aliased
    report["names_normalized"] = names.normalized
    report["uncategorized"] = sum(t["uncategorized"] for t in report["tabs"].values())
    return report

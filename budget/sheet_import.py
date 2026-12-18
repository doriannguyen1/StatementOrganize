"""Import the "Budget 2026" Google Sheet (exported as .xlsx) into budget.db.

Reads the Setup tab (categories, monthly plan, accounts) and the Expenses,
Income and Transfers tabs. The Monthly/Annual Summary tabs are reports and
are not imported: the app computes them from the data.

Usage:
    from budget import db as budget_db
    from budget.sheet_import import import_budget_workbook
    conn = budget_db.connect()
    report = import_budget_workbook("data/Budget 2026.xlsx", conn)
"""

from datetime import date, datetime

import openpyxl

from budget import db as budget_db

SOURCE = "sheet:Budget 2026"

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

# Data tab layout: tab -> (kind, column names for B..F)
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
    """Cleans names and records what was changed, for the report."""

    def __init__(self):
        self.normalized = {}   # raw -> cleaned (whitespace only)
        self.aliased = {}      # raw -> real name: count

    def category(self, raw):
        return self._clean(raw)

    def account(self, raw):
        name = self._clean(raw)
        if name in ACCOUNT_ALIASES:
            key = f"{name} -> {ACCOUNT_ALIASES[name]}"
            self.aliased[key] = self.aliased.get(key, 0) + 1
            name = ACCOUNT_ALIASES[name]
        return name

    def _clean(self, raw):
        if _is_blank(raw):
            return ""
        raw = str(raw)
        name = budget_db.clean_name(raw)
        if name != raw:
            self.normalized[repr(raw)] = name
        return name


def _read_setup(wb, conn, names, report):
    ws = wb["Setup"]
    year = int(ws[SETUP_YEAR_CELL].value)
    months = [f"{year:04d}-{m:02d}" for m in range(1, 13)]
    plan_rows = 0

    for kind, rows in (("income", INCOME_CAT_ROWS), ("expense", EXPENSE_CAT_ROWS)):
        order = 0
        for r in rows:
            name = names.category(ws.cell(r, 2).value)
            if not name:
                continue
            order += 1
            if kind == "expense":
                use_rollover = 1 if _truthy(ws.cell(r, COL_ROLLOVER).value) else 0
                initial = budget_db.to_cents(ws.cell(r, COL_INITIAL_ROLLOVER).value)
                in_total = 0 if name.lower() in NOT_IN_MONTHLY_TOTAL else 1
            else:
                use_rollover, initial, in_total = 0, 0, 1
            cat_id = budget_db.get_or_create_category(conn, name, kind)
            conn.execute(
                "UPDATE categories SET sort_order=?, use_rollover=?, initial_rollover_cents=?, in_monthly_total=? "
                "WHERE id=?", (order, use_rollover, initial, in_total, cat_id))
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
        acct_id = budget_db.get_or_create_account(conn, name, guess_account_kind(name))
        conn.execute("UPDATE accounts SET initial_balance_cents=?, sort_order=? WHERE id=?",
                     (budget_db.to_cents(ws.cell(r, 3).value), order, acct_id))
        report["accounts"] += 1

    conn.commit()
    report["year"] = year
    report["plan_rows"] = plan_rows


def _read_tab(ws, kind, fields, names, tab_report):
    rows = []
    for r, values in enumerate(ws.iter_rows(min_row=FIRST_DATA_ROW, min_col=2, max_col=6, values_only=True),
                               start=FIRST_DATA_ROW):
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
            row["category"] = names.category(rec["category"])
            if not row["category"]:
                tab_report["uncategorized"] += 1
        rows.append(row)
    return rows


def import_budget_workbook(xlsx_path, conn, replace=False):
    """Import the budget workbook into the database. Returns a report dict.

    replace=True first deletes transactions previously imported from the sheet
    (source 'sheet:Budget 2026'), so an edited sheet can be re-imported.
    Without it, rows already in the database are skipped.
    """
    wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
    names = _Names()
    report = {
        "file": str(xlsx_path),
        "replaced": 0,
        "categories": {"expense": 0, "income": 0},
        "accounts": 0,
        "tabs": {},
    }

    if replace:
        with conn:
            report["replaced"] = conn.execute("DELETE FROM transactions WHERE source = ?", (SOURCE,)).rowcount

    _read_setup(wb, conn, names, report)

    for tab, (kind, fields) in DATA_TABS.items():
        tab_report = {"read": 0, "inserted": 0, "duplicates_skipped": 0, "invalid": [], "uncategorized": 0}
        rows = _read_tab(wb[tab], kind, fields, names, tab_report)
        tab_report["read"] = len(rows) + len(tab_report["invalid"])
        inserted, skipped = budget_db.insert_transactions(conn, rows, source=SOURCE)
        tab_report["inserted"], tab_report["duplicates_skipped"] = inserted, skipped
        report["tabs"][tab] = tab_report

    wb.close()
    report["aliases_applied"] = names.aliased
    report["names_normalized"] = names.normalized
    report["uncategorized"] = sum(t["uncategorized"] for t in report["tabs"].values())
    return report

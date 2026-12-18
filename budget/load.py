"""Turn cleaned statement transactions into budget-database rows.

No Streamlit here: the Organize page (ui/organize.py) shows the proposals from
to_budget_rows() in an editable table, then saves them with
budget_db.insert_transactions() via proposals_to_db_rows().

Rules (matching how the Budget 2026 sheet records things):
* Card purchases -> Expense on the card's account.
* Card payments (AUTOPAY, PAYMENT - THANK YOU, ...) -> Skip: the payment is
  recorded once, as a transfer out of the bank (from the Ally file).
* Other card credits (statement credits, refunds) -> Expense with a negative amount.
* Ally INCOME -> Income into the Ally account, category = cleaned category.
* Ally EXPENSES -> Expense from the Ally account.
* Ally TRANSFER OUT / IN -> Transfer; the other account is guessed from the
  description (TRANSFER_GUESSES), or left blank for the user to pick.
* Ally OTHER -> Skip (the user decides).
* Old formats (c1_legacy, bilt) -> not offered (no reliable columns).
"""

import difflib
import os
import re
from datetime import date, timedelta
from pathlib import Path

from budget import db as budget_db

IMPORT_KINDS = ["Expense", "Income", "Transfer", "Skip"]
CARD_FORMATS = {"chase", "c1_venture", "amex"}
UNSUPPORTED_FORMATS = {"c1_legacy", "bilt"}
PROPOSAL_COLS = ["import_as", "date", "amount", "description", "category", "account",
                 "to_account", "reason", "file"]

# Description text (case-insensitive, first match wins) -> the other account of an
# Ally transfer. An empty name means "can't tell, the user must pick".
TRANSFER_GUESSES = [
    ("Savings", "Ally Savings"),
    ("AMEX EPAYMENT", "Amex Gold"),
    ("CAPITAL ONE CRCARDPMT", "C1 VentureX"),
    ("BILT", "Bilt"),
    ("SCHWAB BROKERAGE", "Schwab Indvidual"),
    ("CHASE CREDIT CRD", ""),  # several Chase cards: the user picks which one
    ("STUDNTLOAN", "Student Loans"),
    ("CITI AUTOPAY", "Citibank Costco"),
    ("WF Credit Card", "WF Signature"),
]

# How card refunds / statement credits are recorded. False: an Expense with a negative
# amount, keeping the purchase's category. True: Income of the positive amount into the
# card's account, category REFUND_INCOME_CATEGORY (what most of the Budget 2026 sheet's
# rows do, e.g. "$10 PAZE CREDIT" -> income / Misc / Chase Sapphire Reserve).
REFUNDS_AS_INCOME = False
REFUND_INCOME_CATEGORY = "Misc"

# Card-side rows that are the monthly bill payment (already counted as a bank transfer).
CARD_PAYMENT_PATTERN = re.compile(
    r"AUTOPAY|AUTO PAY|AUTOMATIC PAYMENT|PAYMENT\s*-?\s*THANK|THANK YOU|MOBILE PAYMENT"
    r"|ONLINE PAYMENT|PAYMENT RECEIVED|EPAYMENT|AUTOPAY PYMT",
    re.IGNORECASE,
)


def db_path():
    """The budget database: BUDGET_DB env var if set, else budget.db at the project root."""
    return Path(os.environ.get("BUDGET_DB") or budget_db.DB_PATH)


def guess_transfer_account(description):
    text = str(description or "").upper()
    for keyword, account in TRANSFER_GUESSES:
        if keyword.upper() in text:
            return account
    return ""


def is_card_payment(description):
    return bool(CARD_PAYMENT_PATTERN.search(str(description or "")))


def _number(value):
    try:
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def _iso(value):
    try:
        return budget_db.to_iso_date(value)
    except (ValueError, TypeError):
        return ""


def to_budget_rows(fmt, txns, settings, file=""):
    """One proposal dict per transaction (see PROPOSAL_COLS). Legacy formats -> []."""
    if fmt in UNSUPPORTED_FORMATS:
        return []
    ally_account = settings.get("account_names", {}).get("ally", "") or "Ally Checking"
    out = []
    for t in txns:
        section = str(t.get("Section") or "").strip().upper()
        description = str(t.get("Description") or "")
        category = str(t.get("Category") or "")
        account = str(t.get("Account") or "")
        amount = _number(t.get("Amount"))
        p = {"import_as": "Skip", "date": _iso(t.get("Date")),
             "amount": abs(amount) if amount is not None else None,
             "description": description, "category": category, "account": account,
             "to_account": "", "reason": "", "file": file}

        if fmt in CARD_FORMATS:
            if section == "CREDIT":
                if is_card_payment(description):
                    p["reason"] = "card payment: recorded as a transfer from your bank"
                elif REFUNDS_AS_INCOME:
                    p["import_as"] = "Income"
                    p["category"] = REFUND_INCOME_CATEGORY
                    p["reason"] = "refund or statement credit: recorded as income"
                else:
                    p["import_as"] = "Expense"
                    if p["amount"] is not None:
                        p["amount"] = -p["amount"]
                    p["reason"] = "refund or statement credit: lowers spending"
            else:
                p["import_as"] = "Expense"
        elif fmt == "ally":
            p["account"] = account or ally_account
            if section == "INCOME":
                p["import_as"] = "Income"
                p["category"] = category or "Misc"
            elif section == "EXPENSES":
                p["import_as"] = "Expense"
            elif section == "TRANSFER OUT":
                p["import_as"] = "Transfer"
                p["category"] = ""
                p["to_account"] = guess_transfer_account(description)
                p["reason"] = ("transfer out: check the To account" if p["to_account"]
                               else "transfer out: pick the To account")
            elif section == "TRANSFER IN":
                p["import_as"] = "Transfer"
                p["category"] = ""
                p["to_account"] = p["account"]
                p["account"] = guess_transfer_account(description)
                p["reason"] = ("transfer in: check the From account" if p["account"]
                               else "transfer in: pick the From account (Account column)")
            else:
                p["reason"] = "not sorted by the Ally rules: change Import as if it belongs in the budget"
        else:
            p["import_as"] = "Expense"

        if p["import_as"] != "Skip" and (not p["date"] or p["amount"] is None):
            p["import_as"] = "Skip"
            p["reason"] = "missing or unreadable date/amount"
        out.append(p)
    return out


def match_card_payments(proposals, max_days=7):
    """Fill blank To accounts of bank transfers from card payments in the other files.

    A bank transfer out with no To account (e.g. CHASE CREDIT CRD AUTOPAY) gets the
    card whose statement shows a payment of the same amount within max_days.
    Modifies and returns the list.
    """
    from datetime import date

    def day(p):
        try:
            return date.fromisoformat(p["date"])
        except (TypeError, ValueError):
            return None

    payments = [p for p in proposals if p["import_as"] == "Skip" and p["account"]
                and p["reason"].startswith("card payment") and day(p)]
    used = set()
    for t in proposals:
        if t["import_as"] != "Transfer" or t["to_account"] or not day(t) or t["amount"] is None:
            continue
        for i, p in enumerate(payments):
            if (i not in used and abs(abs(p["amount"]) - abs(t["amount"])) < 0.005
                    and abs((day(p) - day(t)).days) <= max_days):
                used.add(i)
                t["to_account"] = p["account"]
                t["reason"] = f"matched the payment on your {p['account']} statement"
                break
    return proposals


def _text(value):
    if value is None:
        return ""
    try:
        if value != value:  # NaN
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def row_problems(p):
    """Why a (non-Skip) proposal can't be saved, or '' if it's fine."""
    kind = _text(p.get("import_as"))
    if kind == "Skip" or not kind:
        return ""
    if kind not in IMPORT_KINDS:
        return f"unknown type “{kind}”"
    if not _iso(p.get("date")):
        return "missing date"
    if _number(p.get("amount")) is None:
        return "missing amount"
    if not _text(p.get("account")):
        return "missing account" if kind != "Transfer" else "missing From account"
    if kind == "Transfer":
        if not _text(p.get("to_account")):
            return "missing To account"
        if budget_db.clean_name(p.get("account")).upper() == budget_db.clean_name(p.get("to_account")).upper():
            return "From and To are the same account"
    return ""


def proposals_to_db_rows(proposals):
    """Proposals (DataFrame or list of dicts) -> rows for budget_db.insert_transactions.

    Skip rows are dropped. Raises ValueError if a row can't be saved (see row_problems).
    """
    records = proposals.to_dict("records") if hasattr(proposals, "to_dict") else list(proposals)
    rows = []
    for p in records:
        kind = _text(p.get("import_as"))
        if kind in ("", "Skip"):
            continue
        problem = row_problems(p)
        if problem:
            raise ValueError(f"{_text(p.get('description')) or 'A row'}: {problem}")
        amount = _number(p.get("amount"))
        if kind == "Transfer":
            amount = abs(amount)
        rows.append({
            "kind": kind.lower(),
            "date": _iso(p.get("date")),
            "amount_cents": budget_db.to_cents(amount),
            "description": _text(p.get("description")),
            "category": "" if kind == "Transfer" else _text(p.get("category")),
            "account": _text(p.get("account")),
            "to_account": _text(p.get("to_account")) if kind == "Transfer" else "",
        })
    return rows


def existing_keys(conn, rows):
    """Which of these rows (one statement's batch) are already in the database.

    Mirrors insert_transactions' preparation, so the keys match exactly.
    Returns a list of booleans, one per row.
    """
    prepared = [{
        "kind": r["kind"],
        "date": budget_db.to_iso_date(r["date"]),
        "amount_cents": r["amount_cents"] if "amount_cents" in r else budget_db.to_cents(r["amount"]),
        "description": str(r.get("description") or "").strip(),
        "account": budget_db.clean_name(r.get("account", "")),
    } for r in rows]
    keys = budget_db.make_import_keys(prepared)
    found = set()
    for i in range(0, len(keys), 500):
        chunk = keys[i:i + 500]
        q = "SELECT import_key FROM transactions WHERE import_key IN (%s)" % ",".join("?" * len(chunk))
        found.update(r[0] for r in conn.execute(q, chunk))
    return [k in found for k in keys]


# ------------------------------------------------------- possible duplicates --

NEAR_MATCH_DAYS = 3


def _norm(text):
    return " ".join(str(text or "").upper().split())


def _similarity(a, b):
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def flag_possible_duplicates(conn, proposals, days=NEAR_MATCH_DAYS):
    """Mark rows that nearly match a transaction already in the budget.

    A near match is the same account and amount, dated within `days`, but not an
    exact duplicate (exact ones are skipped automatically on save). Catches a bank
    changing the description or date between downloads, and rows edited by hand
    after an earlier import. A new refund (negative expense) also matches an older
    credit recorded as income of the same amount on the same account.

    Flagged rows default to Skip with a note naming the match; the user can switch
    them back. Each budget transaction can be claimed by one row only, and
    transactions that a row in this upload matches exactly are never claimed, so
    two genuine identical charges don't hide each other. Modifies proposals in
    place and returns how many were flagged.
    """
    if conn is None:
        return 0

    active = [p for p in proposals if p["import_as"] != "Skip" and p["date"] and p["amount"] is not None]
    if not active:
        return 0

    # Exact matches, keyed per file the same way saving does.
    exact_keys, by_file = {}, {}
    for p in active:
        by_file.setdefault(p["file"], []).append(p)
    for group in by_file.values():
        rows = [{"kind": p["import_as"].lower(), "date": p["date"],
                 "amount_cents": budget_db.to_cents(p["amount"]),
                 "description": str(p["description"] or "").strip(),
                 "account": budget_db.clean_name(p["account"])} for p in group]
        for p, key in zip(group, budget_db.make_import_keys(rows)):
            exact_keys[id(p)] = key
    present = set()
    keys = list(exact_keys.values())
    for i in range(0, len(keys), 500):
        chunk = keys[i:i + 500]
        present.update(r[0] for r in conn.execute(
            "SELECT import_key FROM transactions WHERE import_key IN (%s)" % ",".join("?" * len(chunk)), chunk))

    # Candidate budget transactions in the date window, minus exact matches.
    dates = sorted(p["date"] for p in active)
    lo = (date.fromisoformat(dates[0]) - timedelta(days=days)).isoformat()
    hi = (date.fromisoformat(dates[-1]) + timedelta(days=days)).isoformat()
    candidates = [dict(r) for r in conn.execute(
        "SELECT t.id, t.kind, t.date, t.amount_cents, t.description, t.import_key, "
        "       UPPER(a.name) AS account, UPPER(ta.name) AS to_account "
        "FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN accounts ta ON ta.id = t.to_account_id "
        "WHERE t.date BETWEEN ? AND ?", (lo, hi))]
    claimed = {c["id"] for c in candidates if c["import_key"] in present}

    flagged = 0
    for p in active:
        if exact_keys[id(p)] in present:
            continue
        kind = p["import_as"].lower()
        cents = budget_db.to_cents(p["amount"])
        account = budget_db.clean_name(p["account"]).upper()
        day = date.fromisoformat(p["date"])
        best = None
        for c in candidates:
            if c["id"] in claimed or (c["account"] or "") != account:
                continue
            same = c["kind"] == kind and c["amount_cents"] == cents
            refund_vs_income = (kind == "expense" and cents < 0 and c["kind"] == "income"
                                and c["amount_cents"] == -cents)
            if not (same or refund_vs_income):
                continue
            gap = abs((date.fromisoformat(c["date"]) - day).days)
            if gap > days:
                continue
            score = (gap, -_similarity(p["description"], c["description"]))
            if best is None or score < best[0]:
                best = (score, c)
        if best is None:
            continue
        c = best[1]
        claimed.add(c["id"])
        flagged += 1
        p["import_as"] = "Skip"
        recorded = " (recorded as income)" if c["kind"] != kind else ""
        p["reason"] = (f"possible duplicate of {c['date']} · {c['description'][:40]} · "
                       f"${abs(c['amount_cents']) / 100:,.2f}{recorded}, already in your budget. "
                       "Change Add as if it's a different transaction")
    return flagged

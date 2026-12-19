"""Find statement rows that are already in the budget, before they're added.

Run in this order on the proposals from budget.load.to_budget_rows (after names
are matched); each check sets the rows it catches to Skip with a note:

1. existing_keys / exact matches: the same row saved before (same import key),
   or one the user deleted. These are skipped on save without a note.
2. flag_possible_duplicates: the same amount moving the same way on the same
   account within a few days (a bank changed the date or description, or the
   row was recorded as another kind).
3. flag_splits: one charge recorded in the budget as 2-4 parts, e.g. your share
   plus Fronting The Check.
4. flag_combined: the reverse, 2-4 charges recorded in the budget as one entry.

No Streamlit here.
"""

import difflib
import itertools
import re
from datetime import date, timedelta

from budget import db as budget_db

NEAR_MATCH_DAYS = 3
SPLIT_CATEGORY = "Fronting The Check"
_MAX_PARTS = (2, 3, 4)       # how many parts a split or a combined charge can have
_MAX_CANDIDATES = 10         # closest rows tried when looking for parts that add up
_SIMILAR = 0.8               # descriptions at least this alike count as the same merchant


# ------------------------------------------------------------------ text --

def normalize(text):
    """Upper case with single spaces."""
    return " ".join(str(text or "").upper().split())


def similarity(a, b):
    """0..1, how alike two descriptions are."""
    return difflib.SequenceMatcher(None, normalize(a), normalize(b)).ratio()


_MERCHANT_PREFIX = re.compile(r"^(TST\s*\*|SQ\s*\*|SP\s+|CL\s*\*|PY\s*\*|DD\s*\*|PAYPAL\s*\*|TOAST\s*\*)\s*")


def merchant_key(description):
    """The first real word of a description, for matching rows named differently
    ("SUSHI CHO _1", "Sweetwater 1/1 (Mine)", "TST*NEVER ON SUNDAY" ->
    SUSHI, SWEETWATER, NEVER)."""
    text = _MERCHANT_PREFIX.sub("", normalize(description))
    words = re.findall(r"[A-Z]{3,}", text)
    return words[0] if words else text


def _same_merchant(a, b):
    return merchant_key(a) == merchant_key(b) or similarity(a, b) >= _SIMILAR


# ----------------------------------------------------------------- helpers --

def _cents(p):
    return budget_db.to_cents(p["amount"])


def _money(cents):
    return f"${cents / 100:,.2f}"


def _account(name):
    return budget_db.clean_name(name).upper()


def _days_apart(a, b):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _window(proposals, days):
    """(first date - days, last date + days) of the proposals, as ISO strings."""
    dates = sorted(p["date"] for p in proposals)
    lo = date.fromisoformat(dates[0]) - timedelta(days=days)
    hi = date.fromisoformat(dates[-1]) + timedelta(days=days)
    return lo.isoformat(), hi.isoformat()


def _usable(proposals, kinds):
    """Proposals of these Add as kinds with a date and an amount."""
    return [p for p in proposals if p["import_as"] in kinds and p["date"] and p["amount"] is not None]


def _flows(kind, account, to_account=""):
    """{(ACCOUNT, +1 in / -1 out)}: which way a transaction moves money."""
    if kind == "transfer":
        return {(account, -1), (to_account, 1)} - {("", -1), ("", 1)}
    return {(account, 1 if kind == "income" else -1)}


def _best_combination(items, target, amount, score):
    """The fewest items (2-4) whose amounts add up to target, lowest score first;
    None if no combination does."""
    for size in _MAX_PARTS:
        best = None
        for combo in itertools.combinations(items, size):
            if sum(amount(x) for x in combo) == target:
                s = score(combo)
                if best is None or s < best[0]:
                    best = (s, list(combo))
        if best:
            return best[1]
    return None


# ------------------------------------------------------------ exact matches --

def _import_keys(rows):
    """Import keys for rows of one statement, made the way saving makes them.
    rows: dicts with kind, date, amount_cents, description, account."""
    return budget_db.make_import_keys([{
        "kind": r["kind"], "date": budget_db.to_iso_date(r["date"]),
        "amount_cents": r["amount_cents"],
        "description": str(r.get("description") or "").strip(),
        "account": budget_db.clean_name(r.get("account", "")),
    } for r in rows])


def existing_keys(conn, rows):
    """Which of these rows (one statement's batch, as from
    load.proposals_to_db_rows) are already in the budget or were deleted from it.
    Returns a list of booleans, one per row."""
    keys = _import_keys([dict(r, amount_cents=r["amount_cents"] if "amount_cents" in r
                              else budget_db.to_cents(r["amount"])) for r in rows])
    found = budget_db.known_import_keys(conn, keys)
    return [k in found for k in keys]


def _exact_matches(conn, proposals):
    """({id(proposal): import key}, the keys already in the budget or deleted)."""
    keys, by_file = {}, {}
    for p in proposals:
        by_file.setdefault(p["file"], []).append(p)
    for group in by_file.values():
        rows = [{"kind": p["import_as"].lower(), "date": p["date"], "amount_cents": _cents(p),
                 "description": p["description"], "account": p["account"]} for p in group]
        keys.update(zip(map(id, group), _import_keys(rows)))
    return keys, budget_db.known_import_keys(conn, keys.values())


def _not_saved_yet(conn, proposals):
    """(proposals with no exact match in the budget, the matched keys)."""
    keys, present = _exact_matches(conn, proposals) if proposals else ({}, set())
    return [p for p in proposals if keys[id(p)] not in present], present


# ------------------------------------------------------ possible duplicates --

def flag_possible_duplicates(conn, proposals, days=NEAR_MATCH_DAYS):
    """Mark rows that nearly match a transaction already in the budget.

    A near match is the same amount moving money the same way on the same
    account, dated within `days`, whatever kind it was recorded as (a Zelle from
    yourself recorded as income instead of a transfer), but not an exact
    duplicate (those are skipped on save). Catches a bank changing the
    description or date between downloads, and rows edited by hand after an
    earlier import. A new refund (negative expense) also matches an older credit
    recorded as income of the same amount on the same account.

    Each budget transaction can be claimed by one row only, and ones that a row
    in this upload matches exactly are never claimed, so two genuine identical
    charges don't hide each other. Modifies proposals in place; returns how many
    were flagged.
    """
    if conn is None:
        return 0
    usable = _usable(proposals, ("Expense", "Income", "Transfer"))
    if not usable:
        return 0
    todo, present = _not_saved_yet(conn, usable)
    lo, hi = _window(usable, days)
    candidates = [dict(r) for r in conn.execute(
        "SELECT t.id, t.kind, t.date, t.amount_cents, t.description, t.import_key, "
        "       UPPER(a.name) AS account, UPPER(ta.name) AS to_account "
        "FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN accounts ta ON ta.id = t.to_account_id "
        "WHERE t.date BETWEEN ? AND ?", (lo, hi))]
    claimed = {c["id"] for c in candidates if c["import_key"] in present}

    flagged = 0
    for p in todo:
        kind, cents = p["import_as"].lower(), _cents(p)
        flows = _flows(kind, _account(p["account"]), _account(p.get("to_account", "")))
        best = None
        for c in candidates:
            if c["id"] in claimed or _days_apart(c["date"], p["date"]) > days:
                continue
            same_money = (c["amount_cents"] == cents and
                          bool(flows & _flows(c["kind"], c["account"] or "", c["to_account"] or "")))
            refund_vs_income = (kind == "expense" and cents < 0 and c["kind"] == "income"
                                and c["amount_cents"] == -cents and (c["account"] or "") == _account(p["account"]))
            if same_money or refund_vs_income:
                score = (_days_apart(c["date"], p["date"]), -similarity(p["description"], c["description"]))
                if best is None or score < best[0]:
                    best = (score, c)
        if best is None:
            continue
        c = best[1]
        claimed.add(c["id"])
        flagged += 1
        recorded = " (recorded as income)" if c["kind"] != kind else ""
        p["import_as"] = "Skip"
        p["reason"] = (f"possible duplicate of {c['date']} · {c['description'][:40]} · "
                       f"{_money(abs(c['amount_cents']))}{recorded}, already in your budget. "
                       "Change Add as if it's a different transaction")
    return flagged


# ------------------------------------------------------------------- splits --

def _expense_rows(conn, lo, hi, sql_tail=""):
    """Budget expenses dated lo..hi, with upper-cased account names and the
    category. sql_tail: more conditions and an ORDER BY."""
    return [dict(r) for r in conn.execute(
        "SELECT t.id, t.date, t.amount_cents, t.description, t.import_key, "
        "       UPPER(a.name) AS account, k.name AS category "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN categories k ON k.id = t.category_id "
        f"WHERE t.kind = 'expense' AND t.date BETWEEN ? AND ? {sql_tail}", (lo, hi))]


def _parts_text(rows):
    return " + ".join(f"{_money(r['amount_cents'])} {r['category'] or 'no category'}" for r in rows)


def _split_that_adds_up(p, near):
    """2-4 of the near rows that add up to charge p: fewest dates, then closest."""
    return _best_combination(
        near, _cents(p), amount=lambda r: r["amount_cents"],
        score=lambda combo: (len({r["date"] for r in combo}),
                             max(_days_apart(r["date"], p["date"]) for r in combo)))


def _split_that_is_off(p, near):
    """The near rows on the date closest to charge p, if they include a Fronting
    The Check part but don't add up to the charge."""
    by_date = {}
    for r in near:
        by_date.setdefault(r["date"], []).append(r)
    for d in sorted(by_date, key=lambda d: _days_apart(d, p["date"])):
        rows = by_date[d]
        if sum(r["amount_cents"] for r in rows) != _cents(p) and any(
                r["category"] == SPLIT_CATEGORY for r in rows):
            return rows
    return None


def flag_splits(conn, proposals, days=NEAR_MATCH_DAYS):
    """Check statement charges against splits already in the budget.

    A split is one charge recorded as 2-4 expenses (e.g. your share in Eating Out
    and the rest in Fronting The Check) on the same account and merchant, dated
    within `days` of the charge; the parts may be named differently ("SUSHI CHO
    _1", "SUSHI CHO _2"). If the parts add up to the charge, the row is set to
    Skip as already in the budget. If the parts on a date, including a Fronting
    The Check part, don't add up, the row is set to Skip too (adding it would
    count the charge twice) and listed as off. Splits that add up are matched
    before any are called off, so same-merchant charges on nearby days don't
    take each other's parts.

    Run after flag_possible_duplicates. Modifies proposals in place; returns
    (matched, off): lists of (proposal, note).
    """
    matched, off = [], []
    if conn is None:
        return matched, off
    todo, present = _not_saved_yet(conn, _usable(proposals, ("Expense",)))
    if not todo:
        return matched, off
    candidates = [r for r in _expense_rows(conn, *_window(todo, days)) if r["import_key"] not in present]
    used = set()
    for adds_up in (True, False):
        for p in todo:
            if p["import_as"] == "Skip":
                continue
            near = sorted((r for r in candidates
                           if r["id"] not in used and r["account"] == _account(p["account"])
                           and _days_apart(r["date"], p["date"]) <= days
                           and _same_merchant(r["description"], p["description"])),
                          key=lambda r: _days_apart(r["date"], p["date"]))[:_MAX_CANDIDATES]
            rows = _split_that_adds_up(p, near) if adds_up else _split_that_is_off(p, near)
            if rows is None:
                continue
            used.update(r["id"] for r in rows)
            total = sum(r["amount_cents"] for r in rows)
            p["import_as"] = "Skip"
            if adds_up:
                note = f"split in your budget: {_parts_text(rows)} = {_money(total)}"
                p["reason"] = note + ", matches this charge"
                matched.append((p, note))
            else:
                note = (f"split doesn't add up: your budget has {_parts_text(rows)} = {_money(total)}, "
                        f"the statement says {_money(_cents(p))} (off by {_money(_cents(p) - total)})")
                p["reason"] = note + ". Fix it on Transactions"
                off.append((p, note))
    return matched, off


# ---------------------------------------------------------- combined charges --

def flag_combined(conn, proposals, days=NEAR_MATCH_DAYS):
    """The reverse of a split: 2-4 statement charges (credits included) that the
    budget has as one entry, e.g. two $62.53 tickets recorded as "United
    $125.06". The charges must be the same account and merchant, dated within
    `days` of the entry, and add up to it exactly. Only entries typed in or from
    a budget sheet count, not ones from earlier statements.

    Run after flag_possible_duplicates and flag_splits. Sets the charges to Skip;
    returns a list of (proposals, note), one per budget entry.
    """
    found = []
    if conn is None:
        return found
    todo, present = _not_saved_yet(conn, _usable(proposals, ("Expense",)))
    if len(todo) < 2:
        return found
    for e in _expense_rows(conn, *_window(todo, days), sql_tail="AND t.source NOT LIKE 'csv:%' ORDER BY t.date"):
        if e["import_key"] in present:
            continue
        near = [p for p in todo
                if p["import_as"] == "Expense" and _account(p["account"]) == e["account"]
                and _days_apart(p["date"], e["date"]) <= days
                and _same_merchant(p["description"], e["description"])][:_MAX_CANDIDATES]
        combo = _best_combination(near, e["amount_cents"], amount=_cents,
                                  score=lambda c: max(_days_apart(p["date"], e["date"]) for p in c))
        if combo is None:
            continue
        parts = " + ".join(_money(_cents(p)) for p in combo)
        note = (f"{len(combo)} charges ({parts}) are one entry in your budget: {e['date']} "
                f"{e['description'][:30]} {_money(e['amount_cents'])} {e['category'] or ''}").rstrip()
        for p in combo:
            p["import_as"] = "Skip"
            p["reason"] = "combined in your budget: " + note
        found.append((combo, note))
    return found

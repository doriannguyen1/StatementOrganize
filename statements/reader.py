"""Detects which bank a CSV came from, runs its handler, and builds output rows.

Used by both the app (ui/organize.py) and the command line (cli/organize.py).
"""

import csv
import io
import os

from statements.handlers.ally import SECTIONS, AllyHandler
from statements.handlers.amex import AmexHandler
from statements.handlers.capital_one import C1VentureHandler
from statements.handlers.chase import ChaseHandler
from statements.handlers.legacy import BiltHandler, C1Handler

# key -> (label shown in the app, handler)
FORMATS = {
    "chase": ("Chase", ChaseHandler),
    "c1_venture": ("Capital One", C1VentureHandler),
    "amex": ("American Express", AmexHandler),
    "ally": ("Ally Bank", AllyHandler),
    "c1_legacy": ("Capital One (old format)", C1Handler),
    "bilt": ("Bilt (old format)", BiltHandler),
}
LEGACY_FORMATS = {"c1_legacy", "bilt"}
CARD_HEADER = ["Date", "Amount", "Description", "Category", "Account"]


def decode_csv(data):
    """Bytes -> list of rows. Bank exports are usually UTF-8, sometimes Windows-1252."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    return [row for row in csv.reader(io.StringIO(text, newline=""))]


def detect_format(filename, rows):
    """Guess the bank from the header row, then fall back to the file name."""
    header = [h.strip().lower() for h in rows[0]] if rows else []
    cols = set(header)
    if {"transaction date", "post date", "description", "type", "amount"} <= cols:
        return "chase"
    if {"transaction date", "posted date", "card no.", "description", "debit", "credit"} <= cols:
        return "c1_venture"
    if header == ["date", "description", "amount"]:
        return "amex"
    if {"date", "time", "amount", "type", "description"} <= cols:
        return "ally"

    name = filename.lower()
    if "c1 venture" in name or "venture" in name or "transaction_download" in name:
        return "c1_venture"
    if "c1" in name:
        return "c1_legacy"
    if "chase" in name:
        return "chase"
    if "bilt" in name:
        return "bilt"
    if "amex" in name or "activity" in name:
        return "amex"
    if "ally" in name or "transactions" in name:
        return "ally"
    return None


def parse(fmt, rows, filename, settings):
    return FORMATS[fmt][1].parse(rows, filename, settings)


def output_rows(fmt, txns):
    """Rows for the cleaned CSV, laid out the same way as before the app existed."""
    if fmt in LEGACY_FORMATS:
        return [t["_raw"] for t in txns]

    if fmt != "ally":
        return [CARD_HEADER] + [
            [t["Date"], t["Amount"], t["Description"], t["Category"], t["Account"]] for t in txns
        ]

    rows = []
    for section in SECTIONS:
        rows.append([section])
        for t in (t for t in txns if t["Section"] == section):
            base = [t["Date"], t["Amount"], t["Description"]]
            if section in ("INCOME", "TRANSFER OUT"):
                rows.append(base + [t["Account"], t["Category"]])
            elif section == "TRANSFER IN":
                rows.append(base + [t["Category"], t["Account"]])
            elif section == "EXPENSES":
                rows.append(base + [t["Category"], t["Account"]])
            else:  # OTHER
                rows.append(base + ([t["Category"], t["Account"]] if t["Category"] or t["Account"] else []))
        rows.append([])
    return rows


def rows_to_csv(rows):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(rows)
    return buf.getvalue()


class Reader:
    """Command-line runner: input/<file>.csv -> output/<file>.csv"""

    def __init__(self, settings):
        self.settings = settings

    def read(self, filename):
        with open(os.path.join("input", filename), "rb") as f:
            rows = decode_csv(f.read())
        fmt = detect_format(filename, rows)
        if fmt is None:
            print(f"  Skipped: couldn't tell which bank {filename} is from.")
            return
        txns = parse(fmt, rows, filename, self.settings)
        os.makedirs("output", exist_ok=True)
        with open(os.path.join("output", filename), "w", newline="", encoding="utf-8-sig") as f:
            f.write(rows_to_csv(output_rows(fmt, txns)))
        print(f"  {FORMATS[fmt][0]}: {len(txns)} transactions")

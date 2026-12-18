"""Import the budget spreadsheet (exported from Google Sheets as .xlsx) into budget.db.

Run from the project folder:

    python -m cli.import_budget_sheet                      # data/Budget 2026.xlsx -> budget.db
    python -m cli.import_budget_sheet path/to/Budget.xlsx --db budget.db
    python -m cli.import_budget_sheet --replace            # re-import after editing the sheet
"""

import argparse
import sys
from pathlib import Path

from budget import db as budget_db
from budget.sheet_import import import_budget_workbook

ROOT = Path(__file__).resolve().parent.parent


def print_report(report, db_path):
    print(f"Imported {report['file']} (year {report['year']}) into {db_path}")
    if report["replaced"]:
        print(f"  Removed {report['replaced']} transactions from the previous import first.")
    cats = report["categories"]
    print(f"  Setup: {cats['expense']} expense categories, {cats['income']} income categories, "
          f"{report['accounts']} accounts, {report['plan_rows']} monthly plan amounts.")
    for tab, t in report["tabs"].items():
        line = f"  {tab}: {t['read']} rows read, {t['inserted']} added"
        if t["duplicates_skipped"]:
            line += f", {t['duplicates_skipped']} already in the database (skipped)"
        if t["invalid"]:
            line += f", {len(t['invalid'])} skipped because they were incomplete"
        print(line + ".")
        for problem in t["invalid"]:
            print(f"      - {problem}")
    if report["uncategorized"]:
        print(f"  {report['uncategorized']} transactions have no category; you can set one in the app.")
    for fix, count in report["aliases_applied"].items():
        print(f"  Fixed a typo in an account name: {fix} ({count} times).")
    if report["names_normalized"]:
        print("  Removed extra spaces from: " + ", ".join(report["names_normalized"]))


def main(argv=None):
    p = argparse.ArgumentParser(description="Import the budget spreadsheet into the budget database.")
    p.add_argument("xlsx", nargs="?", default=str(ROOT / "data" / "Budget 2026.xlsx"),
                   help="the .xlsx file (default: data/Budget 2026.xlsx)")
    p.add_argument("--db", default=str(ROOT / "budget.db"), help="database file (default: budget.db)")
    p.add_argument("--replace", action="store_true",
                   help="delete the previous import from this sheet first (use after editing the sheet)")
    args = p.parse_args(argv)

    if not Path(args.xlsx).exists():
        print(f"Can't find {args.xlsx}. Download the sheet as .xlsx (File > Download > Microsoft Excel) "
              f"and save it there, or pass its path.")
        return 1
    conn = budget_db.connect(args.db)
    try:
        report = import_budget_workbook(args.xlsx, conn, replace=args.replace)
    finally:
        conn.close()
    print_report(report, args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())

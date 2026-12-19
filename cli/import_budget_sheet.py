"""Import the budget spreadsheet (exported from Google Sheets as .xlsx) into budget.db.

Run from the project folder:

    python -m cli.import_budget_sheet                      # data/Budget 2026.xlsx -> budget.db
    python -m cli.import_budget_sheet "data/Budget 2025.xlsx" "data/Budget 2024.xlsx"
    python -m cli.import_budget_sheet path/to/Budget.xlsx --db budget.db
    python -m cli.import_budget_sheet --replace            # re-import after editing the sheet

Each year is imported on its own. The newest year keeps its category order and
settings and its starting balances; older years only add history before it.
"""

import argparse
import sys
from pathlib import Path

from budget import db as budget_db
from budget.sheet_import import import_budget_workbook

ROOT = Path(__file__).resolve().parent.parent


def print_report(report, db_path):
    print(f"Imported {report['file']} (year {report['year']}) into {db_path}")
    if not report["anchor"]:
        print(f"  Older than {report['anchor_year']}: your {report['anchor_year']} setup and balances were kept.")
    if report["replaced"]:
        print(f"  Removed {report['replaced']} transactions from the previous import first.")
    cats = report["categories"]
    print(f"  Setup: {cats['expense']} expense categories, {cats['income']} income categories, "
          f"{report['accounts']} accounts, {report['plan_rows']} monthly plan amounts.")
    for tab, t in report["tabs"].items():
        line = f"  {tab}: {t['read']} rows read, {t['inserted']} added"
        if t["duplicates_skipped"]:
            line += f", {t['duplicates_skipped']} already in the database (skipped)"
        if t.get("later_skipped"):
            line += f", {t['later_skipped']} dated {report['anchor_year']} or later skipped"
        if t["invalid"]:
            line += f", {len(t['invalid'])} skipped because they were incomplete"
        print(line + ".")
        for problem in t["invalid"]:
            print(f"      - {problem}")
    if report["uncategorized"]:
        print(f"  {report['uncategorized']} transactions have no category; you can set one in the app.")
    for fix, count in report["aliases_applied"].items():
        print(f"  Renamed {fix} ({count} times).")
    if report["added_archived"]:
        print("  Only in this year, added as archived: " + ", ".join(report["added_archived"]))
    if report["balance_differences"]:
        print("  Starting balances that don't match the history (sheet vs. worked out from later years):")
        for name, sheet, got in report["balance_differences"]:
            print(f"      - {name}: sheet ${sheet / 100:,.2f}, worked out ${got / 100:,.2f} "
                  f"(off by ${(sheet - got) / 100:,.2f})")
    if report["names_normalized"]:
        print("  Removed extra spaces from: " + ", ".join(report["names_normalized"]))


def main(argv=None):
    p = argparse.ArgumentParser(description="Import the budget spreadsheet into the budget database.")
    p.add_argument("xlsx", nargs="*", default=[str(ROOT / "data" / "Budget 2026.xlsx")],
                   help="one or more .xlsx files (default: data/Budget 2026.xlsx)")
    p.add_argument("--db", default=str(ROOT / "budget.db"), help="database file (default: budget.db)")
    p.add_argument("--replace", action="store_true",
                   help="delete the previous import from this sheet first (use after editing the sheet)")
    args = p.parse_args(argv)

    missing = [x for x in args.xlsx if not Path(x).exists()]
    if missing:
        print(f"Can't find {', '.join(missing)}. Download the sheet as .xlsx "
              f"(File > Download > Microsoft Excel) and save it there, or pass its path.")
        return 1
    conn = budget_db.connect(args.db)
    try:
        for xlsx in args.xlsx:
            print_report(import_budget_workbook(xlsx, conn, replace=args.replace), args.db)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

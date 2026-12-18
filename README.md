# StatementOrganize

A small app that cleans up the CSV files you download from your bank and credit card sites.
It puts every transaction in the same layout (Date, Amount, Description, Category, Account),
fills in categories from keywords you choose, and shows where your money went.

Everything runs on your own computer. Nothing is uploaded anywhere.

## Supported banks and cards

- **Chase** (the card is identified by the last 4 digits in the file name, e.g. `Chase0611_Activity.csv`)
- **Capital One** (the `transaction_download.csv` export)
- **American Express** (the `activity.csv` export)
- **Ally Bank** checking
- Older Capital One and Bilt exports (no category editing)

The app recognizes the bank from the file's columns. If it guesses wrong, pick the right one from the dropdown.

## Getting started

### 1. Install Python (once)

Download the latest version from <https://www.python.org/downloads/> (3.12 or newer; newer
versions start the app faster). On Windows, tick **"Add python.exe to PATH"** during install.
The Start scripts use the newest Python installed.

Already set up on an older Python? Install the new one, delete the `.venv` folder, and start the
app again: it rebuilds itself on the newest version.

### 2. Start the app

- **Windows:** double-click `Start StatementOrganize (Windows).bat`
- **Mac:** double-click `Start StatementOrganize (Mac).command`
  (the first time, right-click it → **Open** to get past the security warning)

The first start takes a minute while it installs what it needs. The app then opens in your browser
on the **Monthly** budget page.
Keep the black window open while you use it, and close it when you're done.

### 3. Use it

1. On your bank's or card's website, download your transactions as **CSV**.
2. Open **Statements → Organize** at the top and drag the files in.
3. Check the categories. Click a cell to change one. Rows marked **CREDIT** are payments or refunds
   and aren't counted as spending.
4. For merchants with no category, open **Teach it new categories**, pick a merchant and a category.
   It remembers the rule for next time.
5. Download each cleaned file, one combined CSV, or a zip of everything.

## Budget

The app keeps a budget in a database file, `budget.db`, in this folder (git-ignored, so each person
has their own). Under **Budget** at the top:

- **Monthly**: spending by category against your plan (with rollover for categories that use it),
  income against plan, how much you saved, and every account's balance at the end of the month.
- **Annual**: income and spending by category for each month of the year.
- **Transactions**: search, fix, add or delete transactions, and export them as CSV.
- **Plan & setup**: planned amounts for each month, plus your categories and accounts
  (starting balances, rollover, and whether a category counts in the monthly "Spent" total).

To add statements to it, use **Add to my budget** at the bottom of the Organize page.
Anything already in the budget is skipped, so re-adding an overlapping statement is safe. Rows that
*nearly* match something already there (same account and amount within 3 days, e.g. the bank changed
the description) are set to Skip with a note saying which transaction they look like; change them back
if they're really different.
Card payments are skipped there because they're recorded once, as a transfer from your bank.
Refunds and statement credits are added as negative expenses.

**Back up** by copying `budget.db` somewhere safe.

### Importing the Budget 2026 spreadsheet

Download the sheet as Excel (File → Download → .xlsx), save it as `data/Budget 2026.xlsx`, then run

```bash
python import_budget_sheet.py
```

Add `--replace` to re-import after editing the sheet: it replaces what was imported from the sheet
before, and leaves transactions added from the app alone.

## Settings

The **Settings** page lets you:

- add, rename, reorder and delete **categories**, and edit each one's **keywords**.
  A transaction gets the first category (top to bottom) with a keyword found in its description.
  Keywords are case-sensitive.
- name your **cards** by their last 4 digits, and set default account names
- adjust how **Ally Bank** transactions are sorted into income, expenses and transfers
- **back up**, restore, or reset your settings. "Start blank" clears all categories if you want to build your own.

Your settings are saved in `settings.json` in this folder (it isn't committed to git).
The starter template is `utils/default_settings.json`.

## Command-line use

The original workflow still works: put CSVs in `input/`, then run

```bash
python Main.py
```

and the cleaned files appear in `output/`, using the same settings as the app.

To run the app from a terminal instead of the Start script:

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Project layout

- `app.py`: the app (Organize and Settings pages, navigation)
- `budget_pages.py`: the Budget pages
- `utils/budget_db.py`: the database tables and shared helpers
- `utils/budget_reports.py`: monthly/annual summaries and account balances
- `utils/budget_load.py`: turns cleaned statements into budget transactions
- `utils/budget_sheet_import.py`, `import_budget_sheet.py`: importing the Budget 2026 sheet
- `Main.py`: command-line version
- `utils/Reader.py`: detects the bank, runs its handler, and lays out the output CSV
- `utils/handlers/`: one parser per bank
- `utils/Categories.py`: keyword → category matching
- `utils/settings.py`, `utils/default_settings.json`: loading and saving settings

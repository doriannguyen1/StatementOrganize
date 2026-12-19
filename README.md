# StatementOrganize

A small app that cleans up the CSV files you download from your bank and credit card sites.
It puts every transaction in the same layout (Date, Amount, Description, Category, Account),
fills in categories from keywords you choose, and shows where your money went.

Everything runs on your own computer. Nothing is uploaded anywhere.

## Supported banks and cards

- **Chase** (the card is identified by the last 4 digits in the file name, e.g. `Chase1234_Activity.csv`)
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
6. To put them in your budget, scroll to **Add to my budget** at the bottom, check the table,
   and click **Add to budget**. Nothing goes into the budget until you click it
   (see [Budget](#budget) below).

## Budget

The app keeps a budget in a database file, `budget.db`, in this folder (git-ignored, so each person
has their own). Under **Budget** at the top:

- **Monthly**: spending by category against your plan (with rollover for categories that use it),
  with a chart of what you spent next to each budget, income against plan, how much you saved,
  and every account's balance at the end of the month.
- **Annual**: income and spending as a line chart month by month, how much you saved each month,
  trend lines for the categories you pick (your three biggest to start), each category's total for
  the year, and the month-by-month tables.
- **Transactions**: search, fix, add or delete transactions, and export them as CSV.
- **Net worth**: everything you have (cash, investments) minus what you owe (cards, loans) at the end
  of each month, as a chart and a table. Investment balances only change when a transaction is
  recorded, so market gains show up only if you add them.
- **Subscriptions**: charges that come from the same place, at about the same price, on about the
  same day every month for at least three months, with what they cost a month and a year. Ones that
  haven't charged in 45 days are listed separately, which is handy for checking a cancellation went
  through. It's a best guess from your transactions, so double-check anything that looks off.
- **Plan & setup**: planned amounts for each month, plus your categories and accounts
  (starting balances, rollover, and whether a category counts in the monthly "Spent" total).

Statements don't go into the budget on their own: uploading them on the Organize page only cleans
them up. To add them, use **Add to my budget** at the bottom of that page, review the table (you can
change a row's category or account, or set it to *Skip*), and click **Add to budget**.
Anything already in the budget is skipped, so re-adding an overlapping statement is safe. Rows that
*nearly* match something already there (same account and amount within 3 days, e.g. the bank changed
the description) are set to Skip with a note saying which transaction they look like; change them back
if they're really different.
Card payments are skipped there because they're recorded once, as a transfer from your bank.
Refunds and statement credits are added as negative expenses.

**Back up** by copying `budget.db` somewhere safe.

### Importing the budget spreadsheets

Download the sheet as Excel (File → Download → .xlsx), save it as `data/Budget 2026.xlsx`, then run

```bash
python -m cli.import_budget_sheet
```

Older years work the same way, several at once if you like:

```bash
python -m cli.import_budget_sheet "data/Budget 2025.xlsx" "data/Budget 2024.xlsx"
```

Each year is its own import. The newest year is in charge: its category order and settings and
its starting balances stay exactly as they are, and older years only add history before it.
Categories and accounts that only older years have are added as archived, rows an older sheet has
from the newest year are skipped, and starting balances that don't line up with the history are
listed so you can check them (investment growth isn't a transaction, so those accounts often differ).

If an account or category meant something else in an older year (a card that was renamed, say),
put the renames in `data/sheet_renames.json`; they apply to older sheets only:

```json
{"account": {"Old card name": "Name in the budget"}, "expense": {}, "income": {}}
```

Add `--replace` to re-import a year after editing its sheet: it replaces only what was imported
from that year's sheet, and leaves other years and transactions added from the app alone.

## Settings

The **Settings** page lets you:

- add, rename, reorder and delete **categories**, and edit each one's **keywords**.
  A transaction gets the first category (top to bottom) with a keyword found in its description.
  Keywords are case-sensitive.
- name your **cards** by their last 4 digits, and set default account names
- adjust how **Ally Bank** transactions are sorted into income, expenses and transfers
- **back up**, restore, or reset your settings. "Start blank" clears all categories if you want to build your own.

Your settings are saved in `settings.json` in this folder (it isn't committed to git).
The starter template is `statements/default_settings.json`.

## Command-line use

The original workflow still works: put CSVs in `input/`, then run

```bash
python -m cli.organize
```

and the cleaned files appear in `output/`, using the same settings as the app.

To run the app from a terminal instead of the Start script:

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Project layout

```
app.py                      starts the app: page setup and the menu
Start StatementOrganize …   double-click starters for Windows and Mac
.streamlit/config.toml      the app's colors, and keeps it on this computer only

ui/                         the screens
  organize.py               Statements → Organize, including "Add to my budget"
  settings_page.py          Statements → Settings
  budget_pages.py           the Budget pages (Monthly, Annual, Net worth, …)
  charts.py                 the charts on the Budget pages
  theme.py                  page styling the config can't do
  common.py                 settings helpers shared by the Statements pages

statements/                 reading and cleaning bank CSVs
  reader.py                 detects the bank, runs its handler, lays out the output CSV
  handlers/                 one parser per bank (ally, amex, capital_one, chase, legacy)
  categories.py             keyword → category matching
  settings.py               loading and saving settings
  default_settings.json     the starter settings

budget/                     the budget database (no Streamlit, so it can run from a script)
  db.py                     tables and shared helpers
  load.py                   turns cleaned statements into budget transactions
  reports.py                monthly/annual summaries, balances, net worth, subscriptions
  sheet_import.py           reads the yearly budget spreadsheets

cli/                        command-line tools (run from the project folder)
  organize.py               python -m cli.organize
  import_budget_sheet.py    python -m cli.import_budget_sheet
```

Your own files stay in the project folder and are never committed: `budget.db`, `settings.json`,
`input/`, `output/` and `data/`.

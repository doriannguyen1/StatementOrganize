# StatementOrganize

Clean up the CSV files you download from your bank and card sites, and keep a budget from them.
Every transaction gets the same layout (Date, Amount, Description, Category, Account), categories
come from keywords you choose, and the Budget pages show where your money went.

Everything runs on your own computer. Nothing is uploaded anywhere.

**Supported:** Chase (the card is identified by the last 4 digits in the file name, e.g.
`Chase1234_Activity.csv`), Capital One (`transaction_download.csv`), American Express
(`activity.csv`) and Ally Bank checking. Older Capital One and Bilt exports can be cleaned but not
added to the budget. The bank is recognized from the file's columns; if it guesses wrong, pick it
from the dropdown.

## Getting started

1. **Install Python 3.12 or newer** from <https://www.python.org/downloads/> (on Windows, tick
   **Add python.exe to PATH**). The Start scripts use the newest Python installed. To move an
   existing setup to a newer Python, delete the `.venv` folder and start the app again.
2. **Start the app:** double-click `Start StatementOrganize (Windows).bat`, or on a Mac
   `Start StatementOrganize (Mac).command` (the first time, right-click it → **Open**).
   The first start takes a minute to install what it needs. Keep the black window open while you
   use the app.

To run it from a terminal instead: `pip install -r requirements.txt`, then `streamlit run app.py`.

## Organizing statements

1. Download your transactions as **CSV** from your bank's or card's website.
2. Open **Statements → Organize** and drag the files in.
3. Check the categories; click a cell to change one. **CREDIT** rows are payments or refunds and
   don't count as spending. For merchants with no category, open **Teach it new categories**: the
   rule is remembered for next time.
4. Download each cleaned file, one combined CSV, or a zip of everything.

## Adding statements to the budget

Nothing goes into the budget until you click **Add to budget** at the bottom of the Organize page.
Before that:

- **Match names.** Accounts or categories your budget doesn't have (an old card, a category named
  differently) are listed so you can map them to a budget name or add them as new. Matches are
  remembered; change them under **Plan & setup → Name matches**.
- **Review the table.** The **Status** column says what happens to each row: **➕ Will add**,
  *In budget*, *Skipped* or **⚠ Needs a fix**. You can change any row's type, category or account,
  or set it to *Skip*.

Re-adding an overlapping statement is safe. The app skips:

- rows already in the budget, and statement rows you deleted from it (they don't come back);
- **near duplicates**: the same amount moving the same way on the same account within 3 days, even
  if the bank changed the description or the row was recorded as another type;
- **splits**: one charge recorded as 2–4 parts (say, your share plus *Fronting The Check*). If the
  parts don't add up to the charge, you get a warning saying by how much;
- **combined charges**: 2–4 charges you recorded as one entry (two tickets as one purchase).

Each skipped row's **Note** says which transaction it matched. Card payments are skipped because
they're recorded once, as a transfer from your bank; refunds and statement credits are added as
negative expenses.

## Budget pages

The budget lives in `budget.db` in this folder. **Back it up** by copying that file.

- **Monthly**: spending by category against your plan (with rollover where used), income, savings,
  and every account's balance at the end of the month. Tick **Checked** once an account matches
  your statement; the tick clears if a transaction dated that month or earlier is added later.
- **Annual**: income, spending and savings by month, category trends and totals. Spending leaves
  out *Fronting The Check* (money paid for others), which still counts in what you saved.
- **Transactions**: search, edit, add or delete transactions, and export them as CSV. Category
  lists show spending categories first, then income ones.
- **Net worth**: what you have minus what you owe, month by month. Investment balances only change
  when a transaction is recorded.
- **Subscriptions**: charges from the same place at about the same price every month for at least
  three months (housing costs aren't counted). Ones that stopped are listed separately.
- **Plan & setup**: monthly plan amounts, categories (spending and income listed separately),
  accounts and starting balances, and name matches. **Show hidden** shows archived items.

### Importing yearly budget spreadsheets

Save the sheet as Excel (File → Download → .xlsx) to `data/Budget 2026.xlsx`, then run:

```bash
python -m cli.import_budget_sheet
python -m cli.import_budget_sheet "data/Budget 2025.xlsx" "data/Budget 2024.xlsx"
```

The newest year is in charge: its categories, order and starting balances stay as they are, and
older years only add history before it (categories and accounts only they have come in archived).
Starting balances that don't line up with the history are listed for you to check. Put renames for
older years in `data/sheet_renames.json`:

```json
{"account": {"Old card name": "Name in the budget"}, "expense": {}, "income": {}}
```

`--replace` re-imports a year after you edit its sheet, replacing only what came from that sheet.

## Settings

The **Settings** page edits categories and their keywords (a transaction gets the first category,
top to bottom, with a keyword in its description; keywords are case-sensitive), card names by last
4 digits, and how Ally transactions are sorted into income, expenses and transfers. You can also
back up, restore or reset your settings.

Settings are saved in `settings.json` (never committed). New setups start from
`statements/default_settings.json`.

**Command line:** put CSVs in `input/` and run `python -m cli.organize`; cleaned files appear in
`output/`, using the same settings.

## Project layout

```
app.py                  page setup and the menu
ui/                     the screens
  organize.py           Statements → Organize, including Add to my budget
  budget_pages.py       the Budget pages
  settings_page.py      Statements → Settings
  charts.py, theme.py, common.py
statements/             reading and cleaning bank CSVs
  reader.py             detects the bank and lays out the output
  handlers/             one parser per bank
  categories.py         keyword → category matching
  settings.py, default_settings.json
budget/                 the budget database (no Streamlit)
  db.py                 tables and shared helpers
  load.py               cleaned statements → proposed budget rows, name matches
  matching.py           finds rows already in the budget (duplicates, splits, combined)
  reports.py            summaries, balances, net worth, subscriptions
  sheet_import.py       reads the yearly budget spreadsheets
cli/                    organize.py, import_budget_sheet.py
```

Your own files stay in this folder and are never committed: `budget.db`, `settings.json`,
`input/`, `output/` and `data/`.

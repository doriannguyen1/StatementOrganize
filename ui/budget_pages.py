"""Budget pages for the StatementOrganize app (Monthly, Annual, Transactions, Plan & setup).

The money math lives in budget/reports.py; this file is only the screens.
Wire them into app.py's st.navigation with st.Page(monthly_page, ...), etc.
"""

import datetime
import os

import pandas as pd
import streamlit as st

from ui import charts as bc
from budget import db as bdb
from budget import load as bload
from budget import reports as br
from ui.common import income_labeler

BUDGET_DB_PATH = os.environ.get("BUDGET_DB", str(bdb.DB_PATH))

MONEY = st.column_config.NumberColumn(format="dollar")
KIND_LABELS = {"expense": "Spending", "income": "Income", "transfer": "Transfer"}
CSV_MIME = "text/csv"


# ----------------------------------------------------------------- helpers --

def _connect():
    return bdb.connect(BUDGET_DB_PATH)


def _flash(message):
    st.session_state.budget_flash = message


def _show_flash():
    message = st.session_state.pop("budget_flash", None)
    if message:
        st.toast(message, icon="✅")


def _money(cents):
    value = (cents or 0) / 100.0
    return f"-${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"


def _md_money(cents):
    """_money for text Streamlit reads as Markdown (two $ signs would start math)."""
    return _money(cents).replace("$", "\\$")


# Money colors: green for money in or left over, red for over budget, owed or lost.
GREEN = "color: #13723a; font-weight: 600"
RED = "color: #b42318; font-weight: 600"
BOLD = "font-weight: 700"


def _whole_dollars(value):
    """A dollar amount rounded to the dollar, for wide tables: $1,235 / -$12 / blank."""
    if value is None or pd.isna(value):
        return ""
    return f"-${abs(value):,.0f}" if value < 0 else f"${value:,.0f}"


def _sign_color(value):
    if not isinstance(value, (int, float)) or pd.isna(value) or abs(value) < 0.005:
        return ""
    return GREEN if value > 0 else RED


def _colored(df, signed=(), green=(), total=True, whole_dollars=()):
    """df styled for st.dataframe: signed columns green when positive and red when
    negative, green columns always green (income), a bold last row when total is
    True, and whole_dollars columns rounded to the dollar (wide tables)."""
    styler = df.style.format(_whole_dollars, subset=list(whole_dollars))
    if signed:
        styler = styler.map(_sign_color, subset=list(signed))
    if green:
        styler = styler.map(lambda v: GREEN if _sign_color(v) else "", subset=list(green))
    if total and len(df):
        last = df.index[-1]
        styler = styler.apply(lambda row: [BOLD if row.name == last else ""] * len(row), axis=1)
    return styler


def _month_label(month):
    return datetime.date(int(month[:4]), int(month[5:7]), 1).strftime("%B %Y")


def _bump(key):
    """Change an editor's key so it reloads fresh from the database after a save."""
    st.session_state[key] = st.session_state.get(key, 0) + 1


def _empty_state(conn):
    if not br.is_empty(conn):
        return False
    st.info(
        "**Your budget is empty. Here's how to start:**\n\n"
        "1. Open **Statements → Organize** at the top, drop in the CSV files from your bank "
        "or card sites, and click **Add to budget** at the bottom.\n"
        "2. Optionally, set your monthly plan, categories and starting balances on "
        "**Budget → Plan & setup**.\n\n"
        "Moving over from the Google Sheet? Run `python -m cli.import_budget_sheet` once "
        "to bring everything in."
    )
    return True


def _with_db(render, allow_empty=False):
    conn = _connect()
    try:
        _show_flash()
        if not allow_empty and _empty_state(conn):
            return
        render(conn)
    finally:
        conn.close()


def _total_row(df, label_col, label="Total", sum_cols=()):
    total = {label_col: label}
    for c in sum_cols:
        total[c] = df[c].sum(min_count=1) if len(df) else 0
    return pd.concat([df, pd.DataFrame([total])], ignore_index=True)


# ----------------------------------------------------------------- monthly --

def monthly_page():
    _with_db(_monthly)


def _month_picker(options, default):
    """Month dropdown with ◀ (earlier) and ▶ (later) buttons. options: newest first."""
    key = "monthly_month"
    if st.session_state.get(key) not in options:
        st.session_state[key] = default

    def step(delta):  # options run newest first, so earlier is further down the list
        i = options.index(st.session_state[key]) + delta
        if 0 <= i < len(options):
            st.session_state[key] = options[i]

    i = options.index(st.session_state[key])
    prev_col, pick_col, next_col = st.columns([1, 10, 1], vertical_alignment="bottom")
    prev_col.button("◀", key="month_prev", on_click=step, args=(1,), disabled=i == len(options) - 1,
                    help="Previous month", use_container_width=True)
    next_col.button("▶", key="month_next", on_click=step, args=(-1,), disabled=i == 0,
                    help="Next month", use_container_width=True)
    return pick_col.selectbox("Month", options, key=key, format_func=_month_label)


def _monthly(conn):
    st.title("Monthly summary")
    months = br.transaction_months(conn)
    plan_months = [r[0] for r in conn.execute("SELECT DISTINCT month FROM budget_plan")]
    options = sorted(set(months) | set(plan_months), reverse=True)
    if not options:
        st.info("No transactions or plans yet.")
        return
    month = _month_picker(options, default=months[0] if months else options[0])

    s = br.monthly_summary(conn, month)
    t = s["totals"]
    # Leave out categories with nothing this month: no spending and no budget.
    ex = s["expenses"]
    s["expenses"] = ex[(ex["spent_cents"] != 0) | (ex["budgeted_cents"] != 0)
                       | (ex["rollover_cents"].fillna(0) != 0)].reset_index(drop=True)
    inc = s["income"]
    s["income"] = inc[(inc["actual_cents"] != 0) | (inc["planned_cents"] != 0)].reset_index(drop=True)

    c1, c2, c3 = st.columns(3)
    # Compare like with like: the headline only counts some categories, so does its plan.
    left = t["planned_counted_cents"] - t["actual_expenses_cents"]
    delta = (f"{'+' if left >= 0 else '-'}{_md_money(abs(left))} {'under' if left >= 0 else 'over'} plan"
             if t["planned_counted_cents"] else None)
    c1.metric("Spent this month", _money(t["actual_expenses_cents"]), delta=delta,
              delta_color="normal", border=True,
              help=f"Planned for these categories: {_md_money(t['planned_counted_cents'])}")
    extra = t["actual_income_cents"] - t["planned_income_cents"]
    c2.metric("Income", _money(t["actual_income_cents"]),
              delta=f"{'+' if extra >= 0 else '-'}{_md_money(abs(extra))} vs plan",
              delta_color="normal", border=True,
              help=f"Planned income: {_md_money(t['planned_income_cents'])}")
    saved = t["saved_cents"]
    income = t["actual_income_cents"]
    c3.metric("Saved this month" if saved >= 0 else "Spent from savings this month",
              _money(abs(saved)), border=True, help="Income minus spent this month",
              delta=f"{saved / income:+.0%} of income" if income > 0 else None, delta_color="normal")
    notes = [f"Planned spending {_md_money(t['planned_expenses_cents'])} · "
             f"planned income {_md_money(t['planned_income_cents'])}."]
    if t["excluded_categories"]:
        notes.append(f"“Spent this month” leaves out {', '.join(t['excluded_categories'])} "
                     f"(all spending including those: {_md_money(t['spent_all_cents'])}).")
    st.caption(" ".join(notes))

    # Expenses
    st.subheader("Spending by category")
    chart = bc.budget_vs_spent(s["expenses"])
    if chart is not None:
        st.altair_chart(chart, use_container_width=True)
        st.caption("Bars are what you spent; the dark mark is the budget (including rollover).")
    e = s["expenses"].copy()
    available = e["budgeted_cents"] + e["rollover_cents"].fillna(0)
    e["Used"] = [min(max(sp / av, 0), 1) if av > 0 else (1.0 if sp > 0 else 0.0)
                 for sp, av in zip(e["spent_cents"], available)]
    e["Status"] = [_status(cid, r, u, sp) for cid, r, u, sp in
                   zip(e["category_id"], e["remaining_cents"], e["Used"], e["spent_cents"])]
    e["Counted"] = e["in_monthly_total"]
    view = pd.DataFrame({
        "Category": e["Category"],
        "Budgeted": e["budgeted_cents"] / 100.0,
        "Spent": e["spent_cents"] / 100.0,
        "Rollover": [_money(c) if not pd.isna(c) else "" for c in e["rollover_cents"]],
        "Remaining": e["remaining_cents"] / 100.0,
        "Used": e["Used"], "Status": e["Status"], "Counted": e["Counted"],
    })
    view = _total_row(view, "Category", sum_cols=["Budgeted", "Spent", "Remaining"])
    view.loc[view.index[-1], ["Rollover", "Status"]] = [_money(int(e["rollover_cents"].fillna(0).sum())), ""]
    st.dataframe(
        _colored(view, signed=["Remaining"]), hide_index=True,
        column_config={
            "Budgeted": MONEY, "Spent": MONEY, "Remaining": MONEY,
            "Rollover": st.column_config.TextColumn(
                "Rollover", help="Unspent budget carried over from earlier months this year "
                                 "(only for categories that roll over)"),
            "Used": st.column_config.ProgressColumn("Used", format="percent", min_value=0, max_value=1,
                                                    help="Spent ÷ (budgeted + rollover)"),
            "Counted": st.column_config.CheckboxColumn(
                "In “Spent”", help="Counted in the “Spent this month” total"),
        },
    )

    # Income
    st.subheader("Income")
    inc = s["income"]
    iview = pd.DataFrame({"Category": inc["Category"], "Planned": inc["planned_cents"] / 100.0,
                          "Actual": inc["actual_cents"] / 100.0, "Difference": inc["diff_cents"] / 100.0})
    iview = _total_row(iview, "Category", sum_cols=["Planned", "Actual", "Difference"])
    st.dataframe(_colored(iview, green=["Actual"], signed=["Difference"]),
                 hide_index=True, column_config={"Planned": MONEY, "Actual": MONEY, "Difference": MONEY})

    # Accounts
    st.subheader("Accounts")
    _accounts_table(conn, month, s["accounts"])


def _accounts_table(conn, month, acc):
    """Account balances with a Checked box per account, saved for this month.
    The Total row's box checks or unchecks every account at once."""
    checked = br.checked_accounts(conn, month)
    aview = pd.DataFrame({
        "Account": acc["Account"],
        "Spent": acc["spent_cents"] / 100.0,
        "Balance": acc["balance_cents"] / 100.0,
        "Type": acc["kind"].str.title(),
        "Checked": acc["account_id"].isin(checked),
    })
    aview = _total_row(aview, "Account", sum_cols=["Spent", "Balance"])
    total = aview.index[-1]
    aview.loc[total, "Type"] = ""
    aview.loc[total, "Checked"] = bool(len(acc)) and bool(aview["Checked"].iloc[:-1].all())
    aview["Checked"] = aview["Checked"].astype(bool)

    edited = st.data_editor(
        _colored(aview, signed=["Balance"]), hide_index=True,
        key=f"acct_checks_{month}_{st.session_state.get('acct_v', 0)}",
        height=35 * (len(aview) + 1) + 3,  # every row, so the Total box is in view
        disabled=["Account", "Spent", "Balance", "Type"],
        column_config={
            "Spent": st.column_config.NumberColumn("Spent this month", format="dollar"),
            "Balance": st.column_config.NumberColumn(
                "Balance at month end", format="dollar",
                help="Includes everything up to the last day of the month"),
            "Checked": st.column_config.CheckboxColumn(
                "Checked", help="Tick an account once its balance matches your bank. "
                                "Saved for this month; the Total box ticks them all."),
        })

    ids = acc["account_id"].tolist()
    if edited.loc[total, "Checked"] != aview.loc[total, "Checked"]:
        br.set_account_checks(conn, month, ids, bool(edited.loc[total, "Checked"]))
    else:
        changed = edited["Checked"].iloc[:-1] != aview["Checked"].iloc[:-1]
        if not changed.any():
            return
        for value in (True, False):
            rows = changed & (edited["Checked"].iloc[:-1] == value)
            br.set_account_checks(conn, month, [ids[i] for i in rows[rows].index], value)
    _bump("acct_v")
    st.rerun()


def _status(category_id, remaining, used, spent):
    if category_id is None or pd.isna(category_id):
        return "⚪ Needs a category"
    if remaining < 0:
        return "🔴 Over"
    if spent > 0 and remaining == 0:
        return "🟡 All used"
    if spent > 0 and used >= 0.9:
        return "🟡 Almost"
    return "🟢 OK"


# ------------------------------------------------------------------ annual --

def annual_page():
    _with_db(_annual)


def _annual(conn):
    st.title("Annual summary")
    years = br.budget_years(conn)
    if not years:
        st.info("No transactions or plans yet.")
        return
    year = st.selectbox("Year", years)
    a = br.annual_summary(conn, year)
    # Leave out categories with nothing all year.
    for k in ("income", "expenses"):
        a[k] = a[k][a[k][br.MONTH_LABELS].ne(0).any(axis=1)].reset_index(drop=True)
    # Amounts are rounded to the dollar by _colored (whole_dollars). Fixed widths make
    # a narrow window scroll sideways instead of cutting numbers off.
    money_cols = {c: st.column_config.Column(c, width=82) for c in br.MONTH_LABELS}
    money_cols["Total"] = st.column_config.Column("Total", width=96)
    money_cols["Average"] = st.column_config.Column("Monthly average", width=120)

    summary = br.grid_dollars(a["summary"]).rename(columns={"Row": ""})
    t = a["summary"].set_index("Row")["Total"]
    c1, c2, c3 = st.columns(3)
    c1.metric(f"Income in {year}", _money(t["Income"]), border=True)
    c2.metric(f"Spending in {year}", _money(t["Expenses"]), border=True)
    c3.metric("Saved" if t["Net savings"] >= 0 else "Spent from savings",
              _money(abs(t["Net savings"])), border=True,
              delta=f"{t['Net savings'] / t['Income']:+.0%} of income" if t["Income"] > 0 else None,
              delta_color="normal")
    cols = br.MONTH_LABELS + ["Total", "Average"]

    def summary_row(row):  # Income green; Net savings green or red, and bold
        label = row.iloc[0]
        return [(GREEN if label == "Income" and _sign_color(v) else
                 _sign_color(v) if label == "Net savings" else "") if c in cols else
                (BOLD if label == "Net savings" else "") for c, v in row.items()]

    st.dataframe(_colored(summary, total=False, whole_dollars=cols).apply(summary_row, axis=1),
                 hide_index=True, column_config=money_cols)
    if a["left_out"]:
        st.caption("Spending leaves out " + ", ".join(f"{name} ({_money(c)})" for name, c in a["left_out"].items())
                   + ": it's money paid for others, so it's still in the table below and in what you saved. "
                   "Every other category counts, also ones left out of the monthly “Spent” total.")
    else:
        st.caption("Spending here includes every category (also ones left out of the monthly “Spent” total).")

    st.subheader("Income and spending by month")
    st.altair_chart(bc.income_vs_spending(a["summary"]), use_container_width=True)

    st.subheader("Saved each month")
    st.altair_chart(bc.monthly_savings(a["summary"]), use_container_width=True)

    st.subheader("Income by category")
    income_grid = _with_grid_total(br.grid_dollars(a["income"]))
    st.dataframe(_colored(income_grid, green=list(money_cols), whole_dollars=list(money_cols)), hide_index=True,
                 column_config=money_cols)
    st.subheader("Spending by category")
    ranked = bc.categories_by_total(a["expenses"])
    if ranked:
        st.markdown("**Month by month**")
        picked = st.multiselect(
            "Categories to compare", ranked, default=ranked[:3], max_selections=len(bc.SERIES),
            key=f"trend_categories_{year}", help="Up to five; starts with your three biggest.")
        trend = bc.category_trends(a["expenses"], a["summary"], picked)
        if trend is not None:
            st.altair_chart(trend, use_container_width=True)
        st.markdown(f"**Total for {year}**")
        st.altair_chart(bc.category_totals(a["expenses"]), use_container_width=True)
    st.dataframe(_colored(_with_grid_total(br.grid_dollars(a["expenses"])), whole_dollars=list(money_cols)),
                 hide_index=True, column_config=money_cols)


def _with_grid_total(df):
    return _total_row(df, "Category", sum_cols=br.MONTH_LABELS + ["Total", "Average"])


# ------------------------------------------------------------ transactions --

def transactions_page():
    _with_db(_transactions)


def _cat_label(cat):
    return cat["name"] + (" (income)" if cat["kind"] == "income" else "")


def _transactions(conn):
    st.title("Transactions")
    categories = bdb.list_categories(conn, include_archived=True)
    accounts = bdb.list_accounts(conn, include_archived=True)
    start, end, filters = _transaction_filters(conn, categories, accounts)
    df = br.query_transactions(conn, start=start, end=end, **filters)
    st.markdown(_transaction_totals(df))
    view = pd.DataFrame({"id": df["id"], "Date": pd.to_datetime(df["date"]).dt.date,
                         **_transaction_columns(df)})
    edited = _transaction_editor(view, categories, accounts)
    st.caption("Click a cell to change it. To delete, tick the boxes on the left and press the 🗑️ icon. "
               "Nothing is saved until you press **Save changes**.")

    updates, deleted = _transaction_diff(df, view, edited)
    b1, b2 = st.columns([1, 3])
    label = "Save changes" + (f" ({len(updates)} edited, {len(deleted)} deleted)"
                              if updates or deleted else "")
    if b1.button(label, type="primary", disabled=not (updates or deleted)):
        try:
            n_upd, n_del = br.save_transaction_changes(conn, updates, deleted)
        except ValueError as exc:
            st.error(f"Nothing was saved. {exc}")
        else:
            _flash(f"Saved: {n_upd} edited, {n_del} deleted.")
            _bump("txn_v")
            st.rerun()

    export = pd.DataFrame({"Date": df["date"], **_transaction_columns(df)})
    b2.download_button("⬇️ Download these as CSV", export.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"transactions_{start or 'all'}_to_{end or 'all'}.csv",
                       mime=CSV_MIME, disabled=df.empty)

    _add_transaction_form(conn, categories, accounts)


def _transaction_filters(conn, categories, accounts):
    """The filter box. Returns (start, end, keyword arguments for query_transactions)."""
    cat_by_id = {c["id"]: c for c in categories}
    bounds = conn.execute("SELECT MIN(date), MAX(date) FROM transactions").fetchone()
    today = datetime.date.today()
    latest = datetime.date.fromisoformat(bounds[1]) if bounds[1] else today
    earliest = datetime.date.fromisoformat(bounds[0]) if bounds[0] else today
    with st.container(border=True):
        f1, f2, f3 = st.columns([2, 2, 3])
        dates = f1.date_input("Dates", value=(latest.replace(day=1), latest), format="MM/DD/YYYY",
                              min_value=min(earliest, today.replace(year=today.year - 20)))
        kinds = f2.multiselect("Type", list(KIND_LABELS), format_func=KIND_LABELS.get,
                               placeholder="All types")
        text = f3.text_input("Search description or notes", placeholder="e.g. Costco")
        f4, f5 = st.columns(2)
        cat_choice = f4.multiselect("Category", [None] + [c["id"] for c in categories],
                                    format_func=lambda i: br.UNCATEGORIZED if i is None else _cat_label(cat_by_id[i]),
                                    placeholder="All categories")
        acct_choice = f5.multiselect("Account", [a["id"] for a in accounts],
                                     format_func=lambda i: next(a["name"] for a in accounts if a["id"] == i),
                                     placeholder="All accounts")
    start = dates[0].isoformat() if len(dates) > 0 else None
    end = dates[1].isoformat() if len(dates) > 1 else start
    return start, end, {
        "kinds": kinds or None,
        "category_ids": [i for i in cat_choice if i is not None] if cat_choice else None,
        "include_uncategorized": None in cat_choice,
        "account_ids": acct_choice or None,
        "text": text,
    }


def _transaction_totals(df):
    """'**N** transactions · spending $… · income $… · transfer $…'"""
    parts = [f"**{len(df)}** transactions"]
    for kind in ("expense", "income", "transfer"):
        sub = df[df["kind"] == kind]
        if len(sub):
            parts.append(f"{KIND_LABELS[kind].lower()} {_md_money(int(sub['amount_cents'].sum()))}")
    return " · ".join(parts)


def _transaction_columns(df):
    """The columns shown and exported for transactions, after Date."""
    return {
        "Type": df["kind"].map(KIND_LABELS),
        "Amount": df["amount_cents"] / 100.0,
        "Description": df["description"],
        "Category": df["category"].fillna(""),
        "Account": df["account"].fillna(""),
        "To account": df["to_account"].fillna(""),
        "Notes": df["notes"].fillna(""),
    }


def _amount_colors(row):
    """Styles for (Type, Amount): money out red, money in green (a refund on
    spending is money back, so green), transfers plain."""
    sign = {KIND_LABELS["expense"]: -1, KIND_LABELS["income"]: 1}.get(row["Type"], 0)
    return ["", _sign_color(sign * row["Amount"]) if sign and pd.notna(row["Amount"]) else ""]


def _transaction_editor(view, categories, accounts):
    """The editable transactions table. Category choices: spending categories in
    their order, then income ones (marked "(income)"), then any other names used."""
    spend = [c["name"] for c in categories if c["kind"] == "expense" and not c["archived"]]
    earn = [c["name"] for c in categories if c["kind"] == "income" and not c["archived"]]
    used = set(view["Category"]) - {""}
    cat_names = list(dict.fromkeys(spend + earn + sorted(used - set(spend) - set(earn), key=str.lower)))
    acct_names = [a["name"] for a in accounts]
    version = st.session_state.get("txn_v", 0)
    key = f"txn_editor_{version}_{int(pd.util.hash_pandas_object(view, index=False).sum())}"
    # Streamlit only colors cells that can't be edited, so amounts are colored and
    # locked unless the user switches on editing them.
    edit_amounts = st.toggle("✏️ Edit amounts", key="txn_edit_amounts",
                             help="Amounts are colored by which way the money moved. Switch this on to "
                                  "change one; the colors come back when you switch it off.")
    shown = view if edit_amounts else view.style.apply(_amount_colors, axis=1, subset=["Type", "Amount"])
    return st.data_editor(
        shown, key=key, hide_index=True, num_rows="delete",
        disabled=["Type"] if edit_amounts else ["Type", "Amount"],
        column_config={
            "id": None,
            "Date": st.column_config.DateColumn("Date", format="MM/DD/YYYY", required=True),
            "Amount": st.column_config.NumberColumn(
                "Amount", format="dollar", required=True,
                help="Spending: positive = spent, negative = refund"),
            "Description": st.column_config.TextColumn("Description", width="medium"),
            "Category": st.column_config.SelectboxColumn(
                "Category", options=[""] + cat_names, format_func=income_labeler(set(earn) - set(spend))),
            "Account": st.column_config.SelectboxColumn(
                "Account", options=[""] + acct_names, help="Paid from / deposited to / transfer from"),
            "To account": st.column_config.SelectboxColumn(
                "To account", options=[""] + acct_names, help="Transfers only"),
            "Notes": st.column_config.TextColumn("Notes"),
        },
    )


def _transaction_diff(df, view, edited):
    """Compare the editor with what was loaded -> (update dicts, deleted ids)."""
    kept = set(edited["id"].dropna().astype(int))
    deleted = [int(i) for i in view["id"] if int(i) not in kept]
    original = view.set_index("id")
    kinds = df.set_index("id")["kind"]
    fields = ["Date", "Amount", "Description", "Category", "Account", "To account", "Notes"]
    updates = []
    for row in edited.to_dict("records"):
        if pd.isna(row["id"]):
            continue
        tid = int(row["id"])
        before = original.loc[tid]
        changed = any(_differs(row[f], before[f]) for f in fields)
        if not changed:
            continue
        updates.append({
            "id": tid, "kind": kinds.loc[tid],
            "date": row["Date"] if row["Date"] is not None and not pd.isna(row["Date"]) else "",
            "amount": row["Amount"], "description": row["Description"] or "",
            "category": row["Category"] or "", "account": row["Account"] or "",
            "to_account": row["To account"] or "", "notes": row["Notes"] or "",
        })
    return updates, deleted


def _differs(a, b):
    a_na = a is None or (not isinstance(a, str) and pd.isna(a))
    b_na = b is None or (not isinstance(b, str) and pd.isna(b))
    if a_na or b_na:
        return a_na != b_na and not ((a_na and b == "") or (b_na and a == ""))
    if isinstance(a, float) or isinstance(b, float):
        return round(float(a) * 100) != round(float(b) * 100)
    return a != b


def _add_transaction_form(conn, categories, accounts):
    with st.expander("➕ Add a transaction"):
        kind = st.radio("Type", list(KIND_LABELS), format_func=KIND_LABELS.get, horizontal=True,
                        key="add_kind")
        active_accounts = [a["name"] for a in accounts if not a["archived"]]
        cats = [c["name"] for c in categories if c["kind"] == kind and not c["archived"]]
        with st.form("add_txn", clear_on_submit=True):
            c1, c2 = st.columns(2)
            date = c1.date_input("Date", value=datetime.date.today(), format="MM/DD/YYYY")
            amount = c2.number_input("Amount ($)", step=1.0, format="%.2f",
                                     help="For spending, a negative amount is a refund.")
            description = st.text_input("Description")
            c3, c4 = st.columns(2)
            if kind == "transfer":
                category = ""
                account = c3.selectbox("From account", active_accounts, index=None,
                                       placeholder="Choose an account")
                to_account = c4.selectbox("To account", active_accounts, index=None,
                                          placeholder="Choose an account")
            else:
                category = c3.selectbox("Category", cats, index=None, placeholder="Choose a category")
                account = c4.selectbox("Paid from" if kind == "expense" else "Deposited to",
                                       active_accounts, index=None, placeholder="Choose an account")
                to_account = ""
            notes = st.text_input("Notes (optional)")
            if st.form_submit_button("Add transaction", type="primary"):
                if not amount:
                    st.error("Enter an amount.")
                    return
                try:
                    br.add_transaction(conn, {
                        "kind": kind, "date": date, "amount": amount, "description": description,
                        "category": category or "", "account": account or "",
                        "to_account": to_account or "", "notes": notes,
                    })
                except ValueError as exc:
                    st.error(str(exc))
                    return
                _flash(f"Added {KIND_LABELS[kind].lower()} of {_md_money(round(amount * 100))}.")
                _bump("txn_v")
                st.rerun()


# -------------------------------------------------------------------- plan --

def plan_page():
    _with_db(_plan, allow_empty=True)


def _plan(conn):
    st.title("Plan & setup")
    tabs = st.tabs(["Monthly plan", "Categories", "Accounts", "Name matches"])
    with tabs[0]:
        _plan_tab(conn)
    with tabs[1]:
        _categories_tab(conn)
    with tabs[2]:
        _accounts_tab(conn)
    with tabs[3]:
        _name_matches_tab(conn)


MATCH_KIND_LABELS = {"account": "Account", "expense": "Spending category", "income": "Income category"}


def _name_matches_tab(conn):
    st.caption("When you add statements, names your budget doesn't have (an old card, a category "
               "named differently) are matched to budget names, and the matches are remembered "
               "here. Change where one goes, or delete a row to forget it.")
    rows = bload.list_name_matches(conn)
    if not rows:
        st.info("No saved matches yet. They're made in **Match names** when you add statements "
                "on **Statements → Organize**.")
        return
    names = {"account": [a["name"] for a in bdb.list_accounts(conn)],
             "expense": [c["name"] for c in bdb.list_categories(conn, "expense")],
             "income": [c["name"] for c in bdb.list_categories(conn, "income")]}
    view = pd.DataFrame({
        "kind": [r["kind"] for r in rows],
        "Type": [MATCH_KIND_LABELS[r["kind"]] for r in rows],
        "From": [r["from_name"] for r in rows],
        "To": [r["to_name"] for r in rows],
    })
    options = sorted({n for group in names.values() for n in group} | set(view["To"]), key=str.upper)
    edited = st.data_editor(
        view, key=f"name_matches_{st.session_state.get('match_v', 0)}", hide_index=True,
        num_rows="delete", disabled=["Type", "From"], column_order=["Type", "From", "To"],
        column_config={
            "From": st.column_config.TextColumn("Name in statements"),
            "To": st.column_config.SelectboxColumn("Added to the budget as", options=options,
                                                   required=True),
        })
    gone = [(k, f) for k, f in zip(view["kind"], view["From"])
            if not ((edited["kind"] == k) & (edited["From"] == f)).any()]
    changed = [(k, f, t) for k, f, t in zip(edited["kind"], edited["From"], edited["To"])
               if not ((view["kind"] == k) & (view["From"] == f) & (view["To"] == t)).any()]
    wrong = [f"{f} → {t}" for k, f, t in changed if t not in names[k]]
    if wrong:
        st.warning("Pick a name of the same type (an account for an account, and so on): "
                   + ", ".join(wrong))
    if st.button("Save matches", type="primary", key="matches_save",
                 disabled=not (gone or changed) or bool(wrong)):
        bload.delete_name_matches(conn, gone)
        bload.save_name_matches(conn, changed)
        _flash("Name matches saved.")
        _bump("match_v")
        st.rerun()


def _plan_tab(conn):
    this_year = datetime.date.today().year
    years = sorted(set(br.budget_years(conn)) | {this_year, this_year + 1}, reverse=True)
    year = st.selectbox("Year", years, index=years.index(this_year), key="plan_year")
    grid = br.plan_grid(conn, year)
    if grid.empty:
        st.info("Add some categories on the **Categories** tab first.")
        return
    st.caption("How much you plan to spend (and expect to earn) in each category, each month.")

    version = st.session_state.get("plan_v", 0)
    edited = {}
    config = {"category_id": None, "kind": None,
              "Category": st.column_config.TextColumn("Category", disabled=True)}
    config.update({m: st.column_config.NumberColumn(m, format="dollar", min_value=0)
                   for m in br.MONTH_LABELS})
    for kind, title in (("expense", "Spending"), ("income", "Income")):
        part = grid[grid["kind"] == kind]
        if part.empty:
            continue
        st.subheader(title)
        shown = part.copy()
        for m in br.MONTH_LABELS:
            shown[m] = shown[m] / 100.0
        edited[kind] = st.data_editor(shown, key=f"plan_{kind}_{year}_{version}", hide_index=True,
                                      column_config=config)
        totals = edited[kind][br.MONTH_LABELS].fillna(0).sum()
        st.caption(f"Total for the year: {_md_money(round(totals.sum() * 100))} · "
                   f"January: {_md_money(round(totals['Jan'] * 100))}")

    combined = pd.concat(edited.values(), ignore_index=True)
    cents = combined[["category_id"]].copy()
    for m in br.MONTH_LABELS:
        cents[m] = (combined[m].fillna(0) * 100).round().astype("int64")

    c1, c2 = st.columns(2)
    if c1.button("Save plan", type="primary", key="plan_save", width="stretch"):
        changed = br.save_plan_grid(conn, year, cents)
        _flash(f"Plan for {year} saved ({changed} amounts changed).")
        _bump("plan_v")
        st.rerun()
    if c2.button("Copy January to every month and save", key="plan_fill", width="stretch",
                 help="Sets February–December to the January amount in every row"):
        for m in br.MONTH_LABELS[1:]:
            cents[m] = cents["Jan"]
        changed = br.save_plan_grid(conn, year, cents)
        _flash(f"Copied January across {year} ({changed} amounts changed).")
        _bump("plan_v")
        st.rerun()


def _hidden_filter(view, key, noun):
    """A Show hidden toggle above a Plan & setup table: hidden rows are left out
    unless it's on. Saving only updates or adds rows, so leaving rows out is safe."""
    hidden = int(view["Hidden"].sum())
    if not hidden:
        return view
    show = st.toggle(f"Show hidden {noun} ({hidden})", key=f"{key}_show_hidden",
                     help=f"Hidden {noun} stay in your history; turn this on to see or unhide them.")
    return view if show else view[~view["Hidden"]]


def _categories_tab(conn):
    st.caption("Rename a category by editing its name: its history comes along. Add one in the "
               "empty row at the bottom of a table. Instead of deleting, tick **Hidden**.")
    cats = bdb.list_categories(conn, include_archived=True)
    df = pd.DataFrame(cats, columns=["id", "name", "kind", "sort_order", "use_rollover",
                                     "initial_rollover_cents", "in_monthly_total", "archived"])
    for kind, title in (("expense", "Spending categories"), ("income", "Income categories")):
        st.subheader(title)
        _category_table(conn, df[df["kind"] == kind].sort_values(["sort_order", "name"]), kind)


def _category_table(conn, df, kind):
    """One Plan & setup table of categories of one kind (expense or income)."""
    spending = kind == "expense"
    view = pd.DataFrame({
        "id": df["id"], "Name": df["name"], "Order": df["sort_order"],
        "Rolls over": df["use_rollover"].astype(bool),
        "Starting rollover": df["initial_rollover_cents"] / 100.0,
        "Count in monthly total": df["in_monthly_total"].astype(bool),
        "Hidden": df["archived"].astype(bool),
    })
    view = _hidden_filter(view, f"cats_{kind}", "categories")
    version = st.session_state.get("cat_v", 0)
    edited = st.data_editor(
        view, key=f"budget_cats_{kind}_{version}_{len(view)}", hide_index=True, num_rows="add",
        column_config={
            "id": None,
            "Name": st.column_config.TextColumn("Name", required=True),
            "Order": st.column_config.NumberColumn("Order", step=1, help="Lower numbers are listed first"),
            # Rollover and the monthly total only apply to spending.
            "Rolls over": st.column_config.CheckboxColumn(
                "Rolls over", help="Unspent budget carries into the next months (resets each January)")
            if spending else None,
            "Starting rollover": st.column_config.NumberColumn(
                "Starting rollover", format="dollar", help="Amount carried in at the start of the year")
            if spending else None,
            "Count in monthly total": st.column_config.CheckboxColumn(
                "Count in monthly total",
                help="Untick for things like rent that you don't want in “Spent this month”")
            if spending else None,
            "Hidden": st.column_config.CheckboxColumn("Hidden", help="Hide from lists and the plan"),
        },
    )
    label = "Save spending categories" if spending else "Save income categories"
    if st.button(label, type="primary", key=f"cats_save_{kind}"):
        rows = [{
            "id": r["id"], "name": r["Name"], "kind": kind,
            "sort_order": r["Order"] if not pd.isna(r["Order"]) else 999,
            "use_rollover": False if pd.isna(r["Rolls over"]) else r["Rolls over"],
            "initial_rollover_cents": None if pd.isna(r["Starting rollover"])
            else round(r["Starting rollover"] * 100),
            "in_monthly_total": True if pd.isna(r["Count in monthly total"]) else r["Count in monthly total"],
            "archived": False if pd.isna(r["Hidden"]) else r["Hidden"],
        } for r in edited.to_dict("records")]
        try:
            updated, added = br.save_categories(conn, rows)
        except ValueError as exc:
            st.error(str(exc))
        else:
            _flash(f"Categories saved ({added} added)." if added else "Categories saved.")
            _bump("cat_v")
            _bump("plan_v")
            st.rerun()


def _accounts_tab(conn):
    st.caption("Starting balance is what the account had before your first transaction here. "
               "Credit cards you owe money on have a negative balance.")
    accts = bdb.list_accounts(conn, include_archived=True)
    df = pd.DataFrame(accts, columns=["id", "name", "kind", "initial_balance_cents", "sort_order", "archived"])
    view = pd.DataFrame({
        "id": df["id"], "Name": df["name"], "Type": df["kind"],
        "Starting balance": df["initial_balance_cents"] / 100.0, "Order": df["sort_order"],
        "Hidden": df["archived"].astype(bool),
    })
    view = _hidden_filter(view, "accts", "accounts")
    version = st.session_state.get("acct_v", 0)
    edited = st.data_editor(
        view, key=f"budget_accts_{version}_{len(view)}", hide_index=True, num_rows="add",
        column_config={
            "id": None,
            "Name": st.column_config.TextColumn("Name", required=True),
            "Type": st.column_config.SelectboxColumn("Type", options=bdb.ACCOUNT_KINDS, default="other"),
            "Starting balance": st.column_config.NumberColumn("Starting balance", format="dollar"),
            "Order": st.column_config.NumberColumn("Order", step=1),
            "Hidden": st.column_config.CheckboxColumn("Hidden", help="Closed accounts"),
        },
    )
    if st.button("Save accounts", type="primary", key="accts_save"):
        rows = [{
            "id": r["id"], "name": r["Name"], "kind": r["Type"] or "other",
            "initial_balance_cents": None if pd.isna(r["Starting balance"])
            else round(r["Starting balance"] * 100),
            "sort_order": r["Order"] if not pd.isna(r["Order"]) else 999,
            "archived": r["Hidden"],
        } for r in edited.to_dict("records")]
        try:
            updated, added = br.save_accounts(conn, rows)
        except ValueError as exc:
            st.error(str(exc))
        else:
            _flash(f"Accounts saved ({added} added)." if added else "Accounts saved.")
            _bump("acct_v")
            st.rerun()


# --------------------------------------------------------------- net worth --

def net_worth_page():
    _with_db(_net_worth)


def _net_worth(conn):
    st.title("Net worth")
    df = br.net_worth_by_month(conn)
    if df.empty:
        st.info("No transactions yet.")
        return
    now, first = df.iloc[-1], df.iloc[0]
    c1, c2, c3 = st.columns(3)
    c1.metric(f"Net worth, end of {_month_label(now['month'])}", _money(now["net_worth_cents"]),
              border=True)
    if len(df) > 1:
        prev = df.iloc[-2]
        month_change = now["net_worth_cents"] - prev["net_worth_cents"]
        total_change = now["net_worth_cents"] - first["net_worth_cents"]
        for col, start, change in ((c2, prev, month_change), (c3, first, total_change)):
            col.metric(f"Change since {_month_label(start['month'])}",
                       f"{'+' if change >= 0 else '-'}{_money(abs(change))}", border=True,
                       delta=(f"{change / abs(start['net_worth_cents']):+.1%}"
                              if start["net_worth_cents"] else ("up" if change >= 0 else "down")),
                       delta_color="normal")
    st.altair_chart(bc.net_worth(df), use_container_width=True)
    st.caption("Balances at the end of each month from your accounts on Plan & setup: cash is "
               "checking and savings, debts are credit cards and loans. Investment balances only "
               "change when a transaction is recorded, so market gains show up only if you add them.")

    table = pd.DataFrame({"Month": [_month_label(m) for m in df["month"]]})
    for col, label in bc.NET_WORTH_SERIES:
        table[label] = df[col] / 100.0
    labels = [label for _, label in bc.NET_WORTH_SERIES]
    st.dataframe(_colored(table.iloc[::-1], signed=labels, total=False), hide_index=True,
                 column_config={label: MONEY for label in labels})


# ----------------------------------------------------------- subscriptions --

def subscriptions_page():
    _with_db(_subscriptions)


def _sub_table(df):
    return pd.DataFrame({
        "Name": df["Name"], "Category": df["Category"],
        "How often": [br.SUB_FREQUENCIES.get(int(e), "") for e in df["every_months"]],
        "Each month": df["usual_cents"] / 100.0, "Per year": df["yearly_cents"] / 100.0,
        "Charges": df["charges"],
        "First charge": pd.to_datetime(df["first_date"]).dt.date,
        "Last charge": pd.to_datetime(df["last_date"]).dt.date,
        "Added by": df["source"].map({"yours": "You", "found": "Found"}),
    })


SUB_COLUMNS = {
    "Each month": st.column_config.NumberColumn(
        "Each month", format="dollar", help="For ones that charge less often, the cost spread over each month"),
    "Per year": MONEY,
    "First charge": st.column_config.DateColumn(format="MMM D, YYYY"),
    "Last charge": st.column_config.DateColumn(format="MMM D, YYYY"),
    "Added by": st.column_config.TextColumn(
        "Added by", help="Found: spotted in your transactions. You: added below."),
}


def _subscriptions(conn):
    st.title("Subscriptions")
    st.caption("Charges from the same place, at about the same price, on about the same day "
               "each month for at least three months, plus any you add yourself. Found from your "
               "transactions, so double-check anything that looks off.")
    subs = br.all_subscriptions(conn)
    active, stopped = subs[subs["active"]], subs[~subs["active"]]
    if subs.empty:
        st.info("No monthly charges found yet. They show up after three months of statements, "
                "or add your own below.")
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric("Active subscriptions", len(active), border=True)
        c2.metric("Each month", _money(int(active["usual_cents"].sum())), border=True)
        c3.metric("Per year", _money(int(active["yearly_cents"].sum())), border=True)

    if not active.empty:
        st.subheader("What they cost a year")
        st.altair_chart(bc.subscription_costs(active), use_container_width=True)
        st.dataframe(_sub_table(active), hide_index=True, column_config=SUB_COLUMNS)
    if not stopped.empty:
        st.subheader("No longer charging")
        st.caption("No charge in the last 45 days: canceled, paused, or billed some other way now.")
        st.dataframe(_sub_table(stopped), hide_index=True, column_config=SUB_COLUMNS)

    _add_subscription_form(conn)
    _remove_subscriptions(conn, subs)


def _add_subscription_form(conn):
    with st.expander("➕ Add a subscription"):
        st.caption("For ones the app can't spot by itself, like yearly plans or ones that just started.")
        with st.form("add_sub", clear_on_submit=True):
            c1, c2, c3 = st.columns([3, 2, 2])
            name = c1.text_input("Name", placeholder="e.g. Costco membership")
            amount = c2.number_input("Cost each time ($)", min_value=0.0, step=1.0, format="%.2f")
            every = c3.selectbox("How often", list(br.SUB_FREQUENCIES), format_func=br.SUB_FREQUENCIES.get)
            match = st.text_input(
                "On your statement as (optional)", placeholder="e.g. COSTCO MEMBERSHIP",
                help="Part of the description its charges have. Used to show when it last charged; "
                     "a found subscription with this text is replaced by this one.")
            if st.form_submit_button("Add subscription", type="primary"):
                try:
                    br.add_my_subscription(conn, name, round(amount * 100), every, match)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    _flash(f"Added {name.strip()}.")
                    st.rerun()


def _remove_subscriptions(conn, subs):
    hidden = br.hidden_subscriptions(conn)
    if subs.empty and not hidden:
        return
    with st.expander("✖️ Remove or restore a subscription"):
        if not subs.empty:
            labels = {k: f"{n} ({'yours' if src == 'yours' else 'found'})"
                      for k, n, src in zip(subs["key"], subs["Name"], subs["source"])}
            pick = st.selectbox("Remove", list(labels), format_func=labels.get, index=None,
                                placeholder="Pick a subscription",
                                help="Found ones that aren't really subscriptions are hidden (you can "
                                     "restore them below). Ones you added are deleted.")
            if st.button("Remove", disabled=pick is None, key="sub_remove"):
                row = subs[subs["key"] == pick].iloc[0]
                if row["source"] == "yours":
                    br.delete_my_subscription(conn, row["id"])
                else:
                    br.hide_subscription(conn, pick, row["Name"])
                _flash(f"Removed {row['Name']}.")
                st.rerun()
        if hidden:
            back = st.selectbox("Restore a removed one", list(hidden), format_func=hidden.get,
                                index=None, placeholder="Pick one to bring back")
            if st.button("Restore", disabled=back is None, key="sub_restore"):
                br.unhide_subscription(conn, back)
                _flash(f"Restored {hidden[back]}.")
                st.rerun()

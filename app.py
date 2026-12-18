"""StatementOrganize: a local app for cleaning up bank and credit card CSVs.

Run with:  streamlit run app.py   (or double-click the Start script)
Everything runs on this computer; no data is uploaded anywhere.
"""

import datetime
import hashlib
import io
import json
import zipfile

import altair as alt
import pandas as pd
import streamlit as st

import budget_pages
from utils import budget_db, budget_load
from utils.Categories import category_names, match_category
from utils.Reader import (FORMATS, LEGACY_FORMATS, decode_csv, detect_format, output_rows,
                          parse, rows_to_csv)
from utils.settings import (SETTINGS_PATH, default_settings, load_settings, parse_settings_json,
                            save_settings, settings_hash)

st.set_page_config(page_title="StatementOrganize", page_icon="💳", layout="wide")

# The theme colors live in .streamlit/config.toml; this adds what the config
# can't: lighter cards on the grey page and a dark header bar.
THEME_CSS = """
<style>
header[data-testid="stHeader"] { background: #2b333f; }
header[data-testid="stHeader"] * { color: #e6eaf0 !important; }
[data-testid="stMetric"] {
    background: #eef0f3;
    box-shadow: 0 1px 3px rgba(28, 34, 43, 0.12);
}
</style>
"""
st.markdown(THEME_CSS, unsafe_allow_html=True)

COLS = ["Date", "Amount", "Description", "Category", "Account", "Section"]
NEW_CATEGORY = "➕ New category…"
CSV_MIME = "text/csv"


# ---------------------------------------------------------------- settings --

def get_settings():
    if "settings" not in st.session_state:
        st.session_state.settings = load_settings()
    return st.session_state.settings


def commit_settings(settings, message="Saved."):
    save_settings(settings)
    st.session_state.settings = settings
    st.session_state.flash = message


def show_flash():
    message = st.session_state.pop("flash", None)
    if message:
        st.toast(message, icon="✅")


def to_number(value):
    try:
        return float(str(value).replace(",", "").replace("$", ""))
    except (TypeError, ValueError):
        return 0.0


def csv_bytes(rows):
    # utf-8 with BOM so Excel shows non-English merchant names correctly
    return rows_to_csv(rows).encode("utf-8-sig")


def is_spending(df):
    """Card purchases and Ally expenses (not payments, refunds, income or transfers)."""
    return df["Section"].isin(["", "EXPENSES"])


# ---------------------------------------------------------------- organize --

def organize_page():
    settings = get_settings()
    show_flash()
    st.title("Organize statements")
    st.caption("Drop in the CSV files you downloaded from your bank or card sites. "
               "Everything stays on this computer.")

    files = st.file_uploader("Statement CSV files", type=["csv"], accept_multiple_files=True,
                             label_visibility="collapsed")
    if not files:
        st.info(
            "**How it works**\n\n"
            "1. On your bank's or card's website, download your transactions as a **CSV** file.\n"
            "2. Drag the file(s) into the box above.\n"
            "3. Check the categories, fix any that are wrong or blank, then download the cleaned files.\n\n"
            f"Works with: {', '.join(label for label, _ in FORMATS.values())}. "
            "Set up your own categories and cards on the **Settings** page."
        )
        return

    processed = []  # (filename, fmt, edited_df, txns)
    for upload in files:
        result = render_file(upload, settings)
        if result:
            processed.append(result)

    if processed:
        render_summary(processed, settings)
        render_budget(processed, settings)


def render_file(upload, settings):
    file_id = getattr(upload, "file_id", upload.name)
    rows = decode_csv(upload.getvalue())
    detected = detect_format(upload.name, rows)
    keys = list(FORMATS)

    with st.container(border=True):
        title_col, fmt_col = st.columns([3, 2])
        title_col.subheader(upload.name)
        fmt = fmt_col.selectbox(
            "Bank / card", keys, format_func=lambda k: FORMATS[k][0],
            index=keys.index(detected) if detected else None,
            placeholder="Choose which bank this is from", key=f"fmt_{file_id}",
        )
        if fmt is None:
            st.warning("I couldn't tell which bank this file is from. Pick it above.")
            return None

        try:
            txns = parse(fmt, rows, upload.name, settings)
        except Exception as exc:  # a file from a different bank than selected, usually
            st.error(f"Couldn't read this file as {FORMATS[fmt][0]}: {exc}")
            return None
        if not txns:
            st.warning(f"No transactions found. Is this really a {FORMATS[fmt][0]} file?")
            return None

        legacy = fmt in LEGACY_FORMATS
        df = pd.DataFrame(txns)[COLS]
        shown = [c for c in COLS if c != "Section"] if legacy else COLS

        cats = category_names(settings)
        options = [""] + cats + sorted(set(df["Category"]) - set(cats) - {""})

        # Key ignores category settings, so hand edits survive when a new rule is saved.
        key = f"editor_{file_id}_{fmt}"
        if fmt == "ally":
            key += "_" + settings_hash(settings["ally"])
        elif legacy:
            key += "_legacy"

        edited = st.data_editor(
            df[shown], key=key, hide_index=True, use_container_width=True,
            column_order=[c for c in ["Date", "Description", "Category", "Amount", "Section", "Account"]
                          if c in shown],
            num_rows="fixed" if legacy else "dynamic",
            disabled=True if legacy else ["Date", "Amount", "Description", "Section"],
            column_config={
                "Category": st.column_config.SelectboxColumn("Category", options=options,
                                                             help="Click a cell to change it"),
                "Account": st.column_config.TextColumn("Account"),
                "Description": st.column_config.TextColumn("Description", width="medium"),
                "Section": st.column_config.TextColumn(
                    "Type", help="CREDIT = payment or refund (not counted as spending)"),
            },
        )
        edited = edited.fillna("")
        if "Section" not in edited:
            edited["Section"] = ""
        edited = edited[(edited["Date"] != "") | (edited["Description"] != "")]

        spending = edited[is_spending(edited)]
        uncategorized = int((spending["Category"] == "").sum()) if not legacy else 0
        m1, m2, m3 = st.columns(3)
        m1.metric("Transactions", len(edited))
        m2.metric("Total spent", f"${spending['Amount'].map(to_number).sum():,.2f}")
        m3.metric("Uncategorized", uncategorized)

        out_txns = txns if legacy else edited.to_dict("records")
        st.download_button(
            "⬇️ Download cleaned CSV", csv_bytes(output_rows(fmt, out_txns)),
            file_name=upload.name, mime=CSV_MIME, key=f"dl_{file_id}",
        )
        if legacy:
            st.caption("This is an older format: categories can't be edited here.")

    return upload.name, fmt, edited, out_txns


def render_summary(processed, settings):
    st.divider()
    st.header("All files together")

    frames = []
    for name, fmt, edited, _ in processed:
        if fmt not in LEGACY_FORMATS:
            frames.append(edited.assign(File=name))
    combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLS + ["File"])

    if not combined.empty:
        spending = combined[is_spending(combined)].copy()
        spending["Amount"] = spending["Amount"].map(to_number)
        spending["Category"] = spending["Category"].replace("", "Uncategorized")
        by_cat = (spending.groupby("Category", as_index=False)["Amount"].sum()
                  .sort_values("Amount", ascending=False))

        st.subheader("Spending by category")
        chart_col, table_col = st.columns([3, 2])
        chart = alt.Chart(by_cat).mark_bar(color="#00869b", cornerRadiusEnd=4).encode(
            x=alt.X("Amount:Q", title="Amount ($)", scale=alt.Scale(zero=True)),
            y=alt.Y("Category:N", title=None, sort="-x"),
            tooltip=["Category", alt.Tooltip("Amount:Q", format="$,.2f")],
        ).properties(height=max(220, 34 * len(by_cat)))
        chart_col.altair_chart(chart, use_container_width=True)
        table_col.dataframe(by_cat, hide_index=True, use_container_width=True,
                            column_config={"Amount": st.column_config.NumberColumn(format="dollar")})

        render_teach(combined, settings)

    # Downloads
    stamp = datetime.date.today().isoformat()
    combined_rows = [["Date", "Amount", "Description", "Category", "Account", "Type", "File"]] + [
        [r["Date"], r["Amount"], r["Description"], r["Category"], r["Account"],
         r["Section"].title() if r["Section"] else "Purchase", r["File"]]
        for r in combined.to_dict("records")
    ]
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, fmt, _, txns in processed:
            zf.writestr(name, csv_bytes(output_rows(fmt, txns)))
        zf.writestr(f"all_transactions_{stamp}.csv", csv_bytes(combined_rows))

    st.subheader("Download")
    c1, c2 = st.columns(2)
    c1.download_button("⬇️ One combined CSV", csv_bytes(combined_rows),
                       file_name=f"all_transactions_{stamp}.csv", mime=CSV_MIME,
                       use_container_width=True, type="primary")
    c2.download_button("⬇️ All cleaned files (.zip)", zip_buf.getvalue(),
                       file_name=f"statements_{stamp}.zip", mime="application/zip",
                       use_container_width=True)


def render_teach(combined, settings):
    """Turn an uncategorized transaction into a keyword rule."""
    card_rows = combined[(combined["Section"] == "") & (combined["Category"] == "")]
    descriptions = sorted(set(card_rows["Description"]))
    if not descriptions:
        st.success("Every card transaction has a category. 🎉")
        return

    with st.expander(f"🧠 Teach it new categories — {len(descriptions)} uncategorized merchants",
                     expanded=False):
        st.caption("Pick a merchant, shorten the text to the part that's always the same "
                   "(e.g. `TRADER JOE`), and choose a category. It will be remembered for next time.")
        desc = st.selectbox("Uncategorized transaction", descriptions, key="teach_desc")
        keyword = st.text_input("Match transactions containing (case-sensitive)",
                                value=desc.strip(), key=f"teach_kw_{desc}")
        cats = category_names(settings)
        choice = st.selectbox("Category", cats + [NEW_CATEGORY], index=None,
                              placeholder="Choose a category", key="teach_cat")
        new_name = st.text_input("New category name", key="teach_new") if choice == NEW_CATEGORY else ""

        if keyword:
            matches = card_rows["Description"].str.contains(keyword, regex=False).sum()
            st.caption(f"This would categorize {matches} uncategorized transaction(s) in these files.")

        if st.button("Save rule", type="primary", key="teach_save"):
            target = new_name.strip() if choice == NEW_CATEGORY else choice
            if not keyword.strip() or not target:
                st.error("Enter a keyword and pick a category.")
                return
            new = json.loads(json.dumps(settings))
            existing = next((c for c in new["categories"] if c["name"] == target), None)
            if existing is None:
                new["categories"].append({"name": target, "keywords": [keyword.strip()]})
            elif keyword.strip() not in existing["keywords"]:
                existing["keywords"].append(keyword.strip())
            commit_settings(new, f"Saved: “{keyword.strip()}” → {target}")
            st.rerun()


# ---------------------------------------------------------- add to budget --

BUDGET_COLUMNS = {
    "import_as": "Add as", "reason": "Note", "date": "Date", "amount": "Amount",
    "description": "Description", "category": "Category", "account": "Account",
    "to_account": "To account", "file": "File",
}


def budget_proposals(processed, settings, conn=None):
    """Proposed budget rows for every processed file, the names of files left out,
    and how many rows were set to Skip as possible duplicates."""
    proposals, left_out = [], []
    for name, fmt, _, txns in processed:
        if fmt in budget_load.UNSUPPORTED_FORMATS:
            left_out.append(name)
            continue
        proposals += budget_load.to_budget_rows(fmt, txns, settings, file=name)
    budget_load.match_card_payments(proposals)
    near = budget_load.flag_possible_duplicates(conn, proposals)
    df = pd.DataFrame(proposals, columns=budget_load.PROPOSAL_COLS)
    df = df.sort_values(["file", "date"], kind="stable").reset_index(drop=True)
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
    return df, left_out, near


def budget_names(conn):
    """Existing (expense categories, income categories, accounts) in the budget."""
    if conn is None:
        return [], [], []
    return ([c["name"] for c in budget_db.list_categories(conn, "expense")],
            [c["name"] for c in budget_db.list_categories(conn, "income")],
            [a["name"] for a in budget_db.list_accounts(conn)])


def budget_options(names, df):
    """Category and account choices: what's in the budget plus whatever these files use."""
    expense_cats, income_cats, accounts = names

    def merged(known, *columns):
        extra = {v for col in columns for v in df[col].fillna("") if v} - set(known)
        return [""] + list(dict.fromkeys(known)) + sorted(extra)

    return merged(expense_cats + income_cats, "category"), merged(accounts, "account", "to_account")


def new_names(names, rows):
    """Accounts and categories that saving these rows would create."""
    expense_cats, income_cats, accounts = (
        {budget_db.clean_name(n).upper() for n in group} for group in names)
    new_accounts, new_cats = set(), set()
    for r in rows:
        for n in (r["account"], r["to_account"]):
            if n and budget_db.clean_name(n).upper() not in accounts:
                new_accounts.add(budget_db.clean_name(n))
        known = income_cats if r["kind"] == "income" else expense_cats
        if r["category"] and budget_db.clean_name(r["category"]).upper() not in known:
            new_cats.add(f"{budget_db.clean_name(r['category'])} ({r['kind']})")
    return sorted(new_accounts), sorted(new_cats)


def budget_plan(conn, edited):
    """Per file: (rows ready to save, already-in-budget flags), plus rows needing attention."""
    edited = edited.copy()
    edited["date"] = edited["date"].map(lambda d: d.isoformat() if pd.notna(d) and d else "")
    plan, incomplete = {}, []
    for name, group in edited.groupby("file", sort=False):
        ready = []
        for p in group.to_dict("records"):
            problem = budget_load.row_problems(p)
            if problem:
                incomplete.append(f"{p['description'] or 'A row'} ({p['date']}, {name}): {problem}")
            elif p["import_as"] != "Skip":
                ready.append(p)
        rows = budget_load.proposals_to_db_rows(ready)
        exists = budget_load.existing_keys(conn, rows) if conn is not None else [False] * len(rows)
        plan[name] = (rows, exists)
    skipped = int((edited["import_as"].fillna("Skip") == "Skip").sum())
    return plan, incomplete, skipped


def plural(n, word, many=None):
    return f"{n} {word if n == 1 else (many or word + 's')}"


def render_budget(processed, settings):
    st.divider()
    st.header("Add to my budget")
    st.caption("Send these transactions straight into your budget instead of copying them into "
               "a spreadsheet. Check the table, fix anything that looks off, then click "
               "**Add to budget**. Anything already in your budget is skipped automatically.")

    path = budget_load.db_path()
    conn = budget_db.connect(path) if path.exists() else None
    try:
        df, left_out, near = budget_proposals(processed, settings, conn)
        if left_out:
            st.caption(f"Not included (older file format, can't be added automatically): {', '.join(left_out)}")
        if df.empty:
            st.info("There's nothing from these files to add to the budget.")
            return
        if near:
            st.info(
                f"**{plural(near, 'row looks', 'rows look')} like {'a transaction' if near == 1 else 'transactions'} "
                "already in your budget** (same account and amount, within "
                f"{budget_load.NEAR_MATCH_DAYS} days), so {'it is' if near == 1 else 'they are'} set to *Skip*. "
                "The **Note** column says which one. If it's really a different transaction, "
                "change **Add as** back."
            )
        render_budget_table(conn, path, df)
    finally:
        if conn is not None:
            conn.close()


def render_budget_table(conn, path, df):
    result = st.session_state.pop("budget_result", None)
    if result:
        st.success(result)

    names = budget_names(conn)
    categories, accounts = budget_options(names, df)
    digest = hashlib.sha1(df.to_json().encode("utf-8")).hexdigest()[:12]
    edited = st.data_editor(
        df, key=f"budget_editor_{digest}", hide_index=True, use_container_width=True,
        num_rows="fixed", disabled=["reason", "file"],
        column_order=list(BUDGET_COLUMNS),
        column_config={
            "import_as": st.column_config.SelectboxColumn(
                BUDGET_COLUMNS["import_as"], options=budget_load.IMPORT_KINDS, required=True,
                help="Expense, Income, Transfer between your accounts, or Skip (don't add)"),
            "date": st.column_config.DateColumn(BUDGET_COLUMNS["date"], format="YYYY-MM-DD"),
            "amount": st.column_config.NumberColumn(
                BUDGET_COLUMNS["amount"], format="dollar",
                help="For expenses, a negative amount is a refund or credit"),
            "description": st.column_config.TextColumn(BUDGET_COLUMNS["description"], width="medium"),
            "category": st.column_config.SelectboxColumn(BUDGET_COLUMNS["category"], options=categories,
                                                         help="Not used for transfers"),
            "account": st.column_config.SelectboxColumn(
                BUDGET_COLUMNS["account"], options=accounts,
                help="Card or account it was paid from / deposited into. For transfers: where the money came from"),
            "to_account": st.column_config.SelectboxColumn(
                BUDGET_COLUMNS["to_account"], options=accounts,
                help="Transfers only: where the money went (e.g. the card you paid off)"),
            "reason": st.column_config.TextColumn(BUDGET_COLUMNS["reason"], width="medium"),
            "file": st.column_config.TextColumn(BUDGET_COLUMNS["file"]),
        },
    )

    plan, incomplete, skipped = budget_plan(conn, edited)
    new_rows = [r for rows, exists in plan.values() for r, e in zip(rows, exists) if not e]
    already = sum(sum(exists) for _, exists in plan.values())
    kinds = pd.Series([r["kind"] for r in new_rows], dtype=object).value_counts()

    if not new_rows and already:
        st.markdown(f"Everything here is already in your budget ({already} transactions); "
                    f"{skipped} skipped.")
    else:
        st.markdown(
            f"**{plural(int(kinds.get('expense', 0)), 'expense')}, {int(kinds.get('income', 0))} income, "
            f"{plural(int(kinds.get('transfer', 0)), 'transfer')}** will be added; "
            f"{skipped} skipped."
            + (f" **{already}** {'is' if already == 1 else 'are'} already in your budget and won't be added again."
               if already else "")
        )

    new_accounts, new_cats = new_names(names, new_rows)
    if conn is None:
        st.caption("Your budget is empty, so this will start it.")
    else:
        if new_accounts:
            st.caption(f"New accounts will be created: {', '.join(new_accounts)}. "
                       "If one is a typo, pick the right account in the table instead.")
        if new_cats:
            st.caption(f"New categories will be created: {', '.join(new_cats)}.")

    if incomplete:
        st.warning(
            f"**{plural(len(incomplete), 'row needs', 'rows need')} a fix before it can be added.** "
            "Pick the missing account in the table, or set **Add as** to *Skip*. "
            "Until then they're left out:\n\n" + "\n".join(f"- {line}" for line in incomplete[:15])
            + (f"\n- …and {len(incomplete) - 15} more" if len(incomplete) > 15 else "")
        )

    if st.button("➕ Add to budget", type="primary", disabled=not any(rows for rows, _ in plan.values()),
                 key="budget_add"):
        write = conn if conn is not None else budget_db.connect(path)
        added = dupes = 0
        try:
            for name, (rows, _) in plan.items():
                if rows:
                    a, d = budget_db.insert_transactions(write, rows, source=f"csv:{name}")
                    added += a
                    dupes += d
        except Exception as exc:
            st.error(f"Couldn't save to your budget: {exc}")
            return
        finally:
            if write is not conn:
                write.close()
        message = f"Added {plural(added, 'transaction')}, skipped {dupes} already in your budget."
        if added:
            message += " Open the **Budget** pages at the top to see them."
        st.session_state.budget_result = message
        st.rerun()


# ---------------------------------------------------------------- settings --

def settings_page():
    settings = get_settings()
    show_flash()
    st.title("Settings")
    st.caption(f"Saved on this computer in `{SETTINGS_PATH.name}`.")

    tabs = st.tabs(["Categories", "Cards & accounts", "Ally Bank rules", "Backup & reset"])
    with tabs[0]:
        categories_tab(settings)
    with tabs[1]:
        cards_tab(settings)
    with tabs[2]:
        ally_tab(settings)
    with tabs[3]:
        backup_tab(settings)


def categories_tab(settings):
    st.markdown("A transaction gets the **first** category (top to bottom) that has a keyword "
                "found in its description. Keywords are case-sensitive.")

    test = st.text_input("🔎 Try a description", placeholder="e.g. SQ *BLUE BOTTLE COFFEE")
    if test:
        cat, kw = match_category(test, settings)
        if cat:
            st.success(f"→ **{cat}** (matched keyword `{kw}`)")
        else:
            st.warning("→ No category matches.")

    left, right = st.columns([2, 3])

    with left:
        st.subheader("Categories")
        cat_df = pd.DataFrame({
            "Order": range(1, len(settings["categories"]) + 1),
            "Category": [c["name"] for c in settings["categories"]],
            "Keywords": [len(c["keywords"]) for c in settings["categories"]],
            "_id": [c["name"] for c in settings["categories"]],
        })
        edited = st.data_editor(
            cat_df, key=f"cat_editor_{settings_hash(settings)}", hide_index=True,
            num_rows="dynamic", use_container_width=True, disabled=["Keywords"],
            column_config={
                "_id": None,
                "Order": st.column_config.NumberColumn("Order", help="Lower numbers are checked first",
                                                       step=1, width="small"),
                "Keywords": st.column_config.NumberColumn("Keywords", width="small"),
            },
        )
        st.caption("Add a row at the bottom, delete by selecting rows, change **Order** to reprioritize.")
        if st.button("Save categories", type="primary"):
            save_category_list(settings, edited)

    with right:
        st.subheader("Keywords")
        names = category_names(settings)
        if not names:
            st.info("Add a category first.")
            return
        name = st.selectbox("Category", names, key="kw_category")
        category = next(c for c in settings["categories"] if c["name"] == name)
        kw_df = pd.DataFrame({"Keyword": category["keywords"]})
        kw_edited = st.data_editor(
            kw_df, key=f"kw_editor_{name}_{settings_hash(settings)}", hide_index=True,
            num_rows="dynamic", use_container_width=True, height=420,
        )
        if st.button(f"Save keywords for {name}", type="primary"):
            keywords = [k for k in kw_edited["Keyword"].fillna("").tolist() if k.strip()]
            new = json.loads(json.dumps(settings))
            next(c for c in new["categories"] if c["name"] == name)["keywords"] = keywords
            commit_settings(new, f"Saved {len(keywords)} keywords for {name}.")
            st.rerun()


def save_category_list(settings, edited):
    edited = edited.copy()
    edited["Category"] = edited["Category"].fillna("").astype(str).str.strip()
    edited = edited[edited["Category"] != ""]
    if edited["Category"].duplicated().any():
        st.error("Two categories have the same name.")
        return
    edited["Order"] = pd.to_numeric(edited["Order"], errors="coerce").fillna(10_000)
    edited = edited.reset_index(drop=True)
    edited["_pos"] = edited.index
    edited = edited.sort_values(["Order", "_pos"])

    old = {c["name"]: c["keywords"] for c in settings["categories"]}
    new = json.loads(json.dumps(settings))
    new["categories"] = [
        {"name": row["Category"], "keywords": list(old.get(row["_id"], []) if isinstance(row["_id"], str) else [])}
        for _, row in edited.iterrows()
    ]
    commit_settings(new, "Categories saved.")
    st.rerun()


def cards_tab(settings):
    st.subheader("Card names by last 4 digits")
    st.caption("For Chase, the last 4 digits come from the file name (e.g. `Chase1234_Activity.csv`). "
               "For Capital One, from the Card No. column.")
    cards = pd.DataFrame({"Last 4 digits": list(settings["cards_by_last4"].keys()),
                          "Card name": list(settings["cards_by_last4"].values())})
    cards_edited = st.data_editor(
        cards, key=f"cards_{settings_hash(settings)}", hide_index=True, num_rows="dynamic",
        use_container_width=True,
        column_config={"Last 4 digits": st.column_config.TextColumn(max_chars=4)},
    )

    st.subheader("Default account names")
    st.caption("Used when no card number above matches.")
    names = settings["account_names"]
    c1, c2 = st.columns(2)
    new_names = {
        "chase": c1.text_input("Chase", names["chase"]),
        "c1_venture": c2.text_input("Capital One", names["c1_venture"]),
        "amex": c1.text_input("American Express", names["amex"]),
        "ally": c2.text_input("Ally Bank", names["ally"]),
    }

    if st.button("Save cards & accounts", type="primary"):
        new = json.loads(json.dumps(settings))
        new["cards_by_last4"] = {
            str(r["Last 4 digits"]).strip(): str(r["Card name"]).strip()
            for r in cards_edited.fillna("").to_dict("records")
            if str(r["Last 4 digits"]).strip() and str(r["Card name"]).strip()
        }
        new["account_names"].update({k: v.strip() for k, v in new_names.items()})
        commit_settings(new, "Cards & accounts saved.")
        st.rerun()


def lines(text):
    return [line.rstrip("\r") for line in text.split("\n") if line.strip()]


def rules_editor(label, rules, key):
    df = pd.DataFrame(rules or [], columns=["keyword", "also_requires", "category"])
    edited = st.data_editor(
        df, key=key, hide_index=True, num_rows="dynamic", use_container_width=True,
        column_config={
            "keyword": st.column_config.TextColumn("Description contains"),
            "also_requires": st.column_config.TextColumn("…and also contains (optional)"),
            "category": st.column_config.TextColumn("Category"),
        },
    )
    return [
        {"keyword": r["keyword"], "also_requires": r["also_requires"], "category": r["category"]}
        for r in edited.fillna("").to_dict("records") if str(r["keyword"]).strip()
    ]


def ally_tab(settings):
    ally = settings["ally"]
    h = settings_hash(settings)
    st.markdown("Ally checking transactions are sorted into **Income, Expenses, Transfer in, "
                "Transfer out** and **Other**. A transaction goes in a group when its description "
                "contains one of the phrases below (not case-sensitive). One phrase per line.")
    c1, c2 = st.columns(2)
    income = c1.text_area("Income (deposits)", "\n".join(ally["income_sources"]), height=200, key=f"a1{h}")
    transfer_in = c2.text_area("Transfer in (deposits)", "\n".join(ally["transfer_in_sources"]), height=200, key=f"a2{h}")
    expenses = c1.text_area("Expenses (withdrawals)", "\n".join(ally["expense_sources"]), height=200, key=f"a3{h}")
    transfer_out = c2.text_area("Transfer out (withdrawals)", "\n".join(ally["transfer_out_sources"]), height=200, key=f"a4{h}")

    st.subheader("Income categories")
    st.caption("First matching rule wins (case-sensitive).")
    income_rules = rules_editor("Income", ally["income_rules"], f"ir{h}")
    income_default = st.text_input("Income category when nothing matches", ally["income_default"], key=f"id{h}")

    st.subheader("Expense categories")
    expense_rules = rules_editor("Expense", ally["expense_rules"], f"er{h}")
    expense_default = st.text_input("Expense category when nothing matches", ally["expense_default"], key=f"ed{h}")

    if st.button("Save Ally rules", type="primary"):
        new = json.loads(json.dumps(settings))
        new["ally"].update({
            "income_sources": lines(income), "transfer_in_sources": lines(transfer_in),
            "expense_sources": lines(expenses), "transfer_out_sources": lines(transfer_out),
            "income_rules": income_rules, "income_default": income_default,
            "expense_rules": expense_rules, "expense_default": expense_default,
        })
        commit_settings(new, "Ally rules saved.")
        st.rerun()


def backup_tab(settings):
    st.subheader("Back up")
    st.download_button("⬇️ Download my settings", json.dumps(settings, indent=2, ensure_ascii=False),
                       file_name="statementorganize_settings.json", mime="application/json")

    st.subheader("Restore")
    upload = st.file_uploader("Settings file (.json)", type=["json"], key="restore")
    if upload is not None and st.button("Replace my settings with this file"):
        try:
            new = parse_settings_json(upload.getvalue().decode("utf-8-sig"))
        except ValueError as exc:
            st.error(str(exc))
        else:
            commit_settings(new, "Settings restored.")
            st.rerun()

    st.subheader("Reset")
    sure = st.checkbox("I want to erase my categories, cards and rules and start over")
    c1, c2 = st.columns(2)
    if c1.button("Reset to the starter template", disabled=not sure):
        commit_settings(default_settings(), "Settings reset to the starter template.")
        st.rerun()
    if c2.button("Start blank (no categories)", disabled=not sure):
        blank = default_settings()
        blank["categories"] = []
        blank["cards_by_last4"] = {}
        blank["ally"]["income_rules"] = []
        blank["ally"]["expense_rules"] = []
        commit_settings(blank, "Settings cleared.")
        st.rerun()


# --------------------------------------------------------------------- nav --

pages = st.navigation({
    "Budget": [
        st.Page(budget_pages.monthly_page, title="Monthly", icon="📊", url_path="monthly", default=True),
        st.Page(budget_pages.annual_page, title="Annual", icon="📅", url_path="annual"),
        st.Page(budget_pages.transactions_page, title="Transactions", icon="🧾", url_path="transactions"),
        st.Page(budget_pages.plan_page, title="Plan & setup", icon="🎯", url_path="plan"),
    ],
    "Statements": [
        st.Page(organize_page, title="Organize", icon="📥", url_path="organize"),
        st.Page(settings_page, title="Settings", icon="⚙️", url_path="settings"),
    ],
}, position="top")
pages.run()

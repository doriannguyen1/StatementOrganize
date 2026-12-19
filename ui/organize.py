"""Statements → Organize: clean up uploaded bank and card CSVs, teach new
categories, download the results, and add them to the budget."""

import datetime
import hashlib
import io
import json
import zipfile

import altair as alt
import pandas as pd
import streamlit as st

from budget import db as budget_db
from budget import load as budget_load
from budget import matching
from statements.categories import category_names
from statements.reader import (FORMATS, LEGACY_FORMATS, decode_csv, detect_format, output_rows,
                               parse, rows_to_csv)
from statements.settings import settings_hash
from ui.common import commit_settings, get_settings, income_labeler, show_flash

COLS = ["Date", "Amount", "Description", "Category", "Account", "Section"]
NEW_CATEGORY = "➕ New category…"
CSV_MIME = "text/csv"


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


def raw_proposals(processed, settings):
    """Proposed budget rows (dicts) for every processed file, and the files left out."""
    proposals, left_out = [], []
    for name, fmt, _, txns in processed:
        if fmt in budget_load.UNSUPPORTED_FORMATS:
            left_out.append(name)
            continue
        proposals += budget_load.to_budget_rows(fmt, txns, settings, file=name)
    budget_load.match_card_payments(proposals)
    return proposals, left_out


def proposals_frame(proposals, conn):
    """Run the duplicate checks (budget.matching), then turn the proposals into
    the table's DataFrame. Returns (df, near-duplicate count, (splits that add
    up, splits that are off), combined charges). Run after names are matched:
    the checks compare account names."""
    near = matching.flag_possible_duplicates(conn, proposals)
    splits = matching.flag_splits(conn, proposals)
    combined = matching.flag_combined(conn, proposals)
    df = pd.DataFrame(proposals, columns=budget_load.PROPOSAL_COLS)
    df = df.sort_values(["file", "date"], kind="stable").reset_index(drop=True)
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
    return df, near, splits, combined


NEW_NAME = "➕ Add as new"
NAME_KIND_LABELS = {"account": "Accounts", "expense": "Spending categories",
                    "income": "Income categories"}


def render_match_names(conn, proposals):
    """Apply saved name matches, then let the user match any name the budget
    doesn't have. Changes proposals in place; returns the matches to remember
    once the rows are added: [(kind, from_name, to_name)]."""
    saved = budget_load.load_name_matches(conn)
    used, used_rows = budget_load.apply_name_matches(proposals, saved)
    expense_cats, income_cats, accounts = budget_names(conn)
    known = {"account": accounts, "expense": expense_cats, "income": income_cats}
    unknown = budget_load.unknown_names(proposals, known)

    if used:
        st.caption(f"Used {plural(used, 'saved name match', 'saved name matches')} "
                   f"on {plural(used_rows, 'row')}. "
                   "Change or remove them on **Budget → Plan & setup → Name matches**.")
    if not unknown:
        return []

    st.subheader("Match names")
    st.caption(
        "These names from your files aren't in your budget, which happens with old cards or "
        "categories named differently. Pick the budget name each one should be, or keep "
        f"**{NEW_NAME}** to create it. Your picks are remembered for next time once you click "
        "**Add to budget**. Do this before editing rows in the table below: changing a match "
        "reloads the table.")
    picks = {}
    for kind, label in NAME_KIND_LABELS.items():
        rows = [u for u in unknown if u["kind"] == kind]
        if not rows:
            continue
        table = pd.DataFrame({
            "name": [u["name"] for u in rows],
            "rows": [u["rows"] for u in rows],
            "use": [u["guess"] or NEW_NAME for u in rows],
        })
        digest = hashlib.sha1("|".join(table["name"]).encode("utf-8")).hexdigest()[:10]
        edited = st.data_editor(
            table, key=f"match_{kind}_{digest}", hide_index=True, use_container_width=True,
            disabled=["name", "rows"],
            column_config={
                "name": st.column_config.TextColumn(f"{label} in your files"),
                "rows": st.column_config.NumberColumn("Rows", help="Transactions using this name"),
                "use": st.column_config.SelectboxColumn(
                    "Use in budget", options=[NEW_NAME] + known[kind], required=True,
                    help="A name already in your budget, or add this one as new"),
            })
        for name, use in zip(edited["name"], edited["use"]):
            if use and use != NEW_NAME:
                picks[(kind, budget_db.clean_name(name).upper())] = use
    budget_load.apply_name_matches(proposals, picks)
    originals = {(u["kind"], budget_db.clean_name(u["name"]).upper()): u["name"] for u in unknown}
    return [(kind, originals[(kind, key)], to) for (kind, key), to in picks.items()]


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

    # Spending categories first, then income ones (the table marks them "(income)").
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
    """Per file: (rows ready to save, already-in-budget flags), plus rows needing attention.

    Also returns each row's status, indexed like edited: "new" (will be added),
    "already" (in the budget), "fix" (needs a fix first) or "skip".
    """
    edited = edited.copy()
    edited["date"] = edited["date"].map(lambda d: d.isoformat() if pd.notna(d) and d else "")
    plan, incomplete = {}, []
    status = pd.Series("skip", index=edited.index, dtype=object)
    for name, group in edited.groupby("file", sort=False):
        ready, ready_idx = [], []
        for idx, p in zip(group.index, group.to_dict("records")):
            problem = budget_load.row_problems(p)
            if problem:
                incomplete.append(f"{p['description'] or 'A row'} ({p['date']}, {name}): {problem}")
                status[idx] = "fix"
            elif p["import_as"] != "Skip":
                ready.append(p)
                ready_idx.append(idx)
        rows = budget_load.proposals_to_db_rows(ready)
        exists = matching.existing_keys(conn, rows) if conn is not None else [False] * len(rows)
        for idx, e in zip(ready_idx, exists):
            status[idx] = "already" if e else "new"
        plan[name] = (rows, exists)
    skipped = int((edited["import_as"].fillna("Skip") == "Skip").sum())
    return plan, incomplete, skipped, status


# The Status column of the Add to budget table: label and color per status.
# (Streamlit only colors columns that can't be edited, so the color goes on
# Status and Note rather than the whole row.)
STATUS_LABELS = {"new": "➕ Will add", "already": "In budget", "skip": "Skipped", "fix": "⚠ Needs a fix"}
STATUS_STYLES = {
    "new": "background-color: #0f7c86; color: white; font-weight: 600",
    "fix": "background-color: #f0a35e; color: #1c222b; font-weight: 600",
    "already": "color: #6b7480",
    "skip": "color: #8a929c; font-style: italic",
}
STATUS_KEYS = {label: key for key, label in STATUS_LABELS.items()}


def with_edits(df, state):
    """df with the table's pending edits applied (from the data_editor's session state)."""
    current = df.copy()
    for row, changes in (state or {}).get("edited_rows", {}).items():
        for col, value in changes.items():
            if col == "date" and value:
                value = pd.to_datetime(value, errors="coerce").date()
            current.at[int(row), col] = value
    return current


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
        proposals, left_out = raw_proposals(processed, settings)
        remember = render_match_names(conn, proposals) if conn is not None else []
        df, near, (split_ok, split_off), combined = proposals_frame(proposals, conn)
        if left_out:
            st.caption(f"Not included (older file format, can't be added automatically): {', '.join(left_out)}")
        if df.empty:
            st.info("There's nothing from these files to add to the budget.")
            return
        render_check_results(near, split_ok, split_off, combined)
        render_budget_table(conn, path, df, remember)
    finally:
        if conn is not None:
            conn.close()


def bullets(lines):
    return "\n".join(f"- {line}" for line in lines)


def render_check_results(near, split_ok, split_off, combined):
    """What the duplicate checks (budget.matching) set to Skip, and splits that are off."""
    if near:
        st.info(
            f"**{plural(near, 'row looks', 'rows look')} like {'a transaction' if near == 1 else 'transactions'} "
            "already in your budget** (same account and amount, within "
            f"{matching.NEAR_MATCH_DAYS} days), so {'it is' if near == 1 else 'they are'} set to *Skip*. "
            "The **Note** column says which one. If it's really a different transaction, "
            "change **Add as** back."
        )
    if split_ok:
        with st.expander(f"✅ {plural(len(split_ok), 'split charge adds', 'split charges add')} up "
                         "(already in your budget as parts, so set to Skip)"):
            st.markdown(bullets(f"{p['date']} {p['description'][:40]}: {note}" for p, note in split_ok))
    if combined:
        with st.expander(f"✅ {plural(len(combined), 'set of charges is', 'sets of charges are')} one entry "
                         "in your budget (set to Skip)"):
            st.markdown(bullets(note for _, note in combined))
    if split_off:
        st.warning(
            f"**{plural(len(split_off), 'split charge doesn’t', 'split charges don’t')} add up.** "
            "Set to *Skip* so the charge isn't counted twice; fix the parts on **Transactions**:\n\n"
            + bullets(f"{p['date']} {p['description'][:40]}: {note}" for p, note in split_off))


def render_budget_table(conn, path, df, remember=()):
    result = st.session_state.pop("budget_result", None)
    if result:
        st.success(result)
    names = budget_names(conn)
    edited = budget_editor(conn, df, names)
    plan, incomplete, skipped, _ = budget_plan(conn, edited)
    render_plan_summary(conn, plan, incomplete, skipped, names)
    if st.button("➕ Add to budget", type="primary", disabled=not any(rows for rows, _ in plan.values()),
                 key="budget_add"):
        save_to_budget(conn, path, plan, remember)


def budget_editor(conn, df, names):
    """The editable Add to budget table, with a colored Status column computed
    from the edits made so far. Returns the edited DataFrame."""
    categories, accounts = budget_options(names, df)
    income_only = set(names[1]) - set(names[0])
    digest = hashlib.sha1(df.to_json().encode("utf-8")).hexdigest()[:12]
    key = f"budget_editor_{digest}"
    *_, status = budget_plan(conn, with_edits(df, st.session_state.get(key)))
    shown = df.assign(status=status.map(STATUS_LABELS))
    styled = shown.style.map(lambda label: STATUS_STYLES[STATUS_KEYS[label]], subset=["status"])
    styled = styled.apply(lambda col: [STATUS_STYLES[status[i]] for i in col.index], subset=["reason"])
    st.caption("**Status** shows what happens to each row: **➕ Will add** rows are new, "
               "*In budget* rows are already there, and **⚠ Needs a fix** rows are left out until fixed.")
    return st.data_editor(
        styled, key=key, hide_index=True, use_container_width=True,
        num_rows="fixed", disabled=["status", "reason", "file"],
        column_order=["status", *BUDGET_COLUMNS],
        column_config={
            "status": st.column_config.TextColumn(
                "Status", help="What Add to budget will do with this row", pinned=True, width=125),
            "import_as": st.column_config.SelectboxColumn(
                BUDGET_COLUMNS["import_as"], options=budget_load.IMPORT_KINDS, required=True,
                help="Expense, Income, Transfer between your accounts, or Skip (don't add)"),
            "date": st.column_config.DateColumn(BUDGET_COLUMNS["date"], format="YYYY-MM-DD"),
            "amount": st.column_config.NumberColumn(
                BUDGET_COLUMNS["amount"], format="dollar",
                help="For expenses, a negative amount is a refund or credit"),
            "description": st.column_config.TextColumn(BUDGET_COLUMNS["description"], width="medium"),
            "category": st.column_config.SelectboxColumn(
                BUDGET_COLUMNS["category"], options=categories, help="Not used for transfers",
                format_func=income_labeler(income_only)),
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


def render_plan_summary(conn, plan, incomplete, skipped, names):
    """The counts under the table, names that saving would create, and rows to fix."""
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
            "Until then they're left out:\n\n" + bullets(incomplete[:15])
            + (f"\n- …and {len(incomplete) - 15} more" if len(incomplete) > 15 else "")
        )


def save_to_budget(conn, path, plan, remember):
    """Insert the planned rows (one source per file) and remember the name matches."""
    write = conn if conn is not None else budget_db.connect(path)
    added = dupes = 0
    try:
        for name, (rows, _) in plan.items():
            if rows:
                a, d = budget_db.insert_transactions(write, rows, source=f"csv:{name}")
                added += a
                dupes += d
        budget_load.save_name_matches(write, remember)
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

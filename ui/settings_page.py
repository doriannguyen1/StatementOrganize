"""Statements → Settings: categories and keywords, card names, Ally rules, backups."""

import json

import pandas as pd
import streamlit as st

from statements.categories import category_names, match_category
from statements.settings import (SETTINGS_PATH, default_settings, parse_settings_json,
                                 settings_hash)
from ui.common import commit_settings, get_settings, show_flash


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
    st.caption("For Chase, the last 4 digits come from the file name (e.g. `Chase0611_Activity.csv`). "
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

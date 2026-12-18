"""StatementOrganize: a local app for cleaning up bank and credit card CSVs
and keeping a budget.

Run with:  streamlit run app.py   (or double-click the Start script)
Everything runs on this computer; no data is uploaded anywhere.
"""

import streamlit as st

from ui import budget_pages, theme
from ui.organize import organize_page
from ui.settings_page import settings_page

st.set_page_config(page_title="StatementOrganize", page_icon="💳", layout="wide")
theme.apply()

pages = st.navigation({
    "Budget": [
        st.Page(budget_pages.monthly_page, title="Monthly", icon="📊", url_path="monthly", default=True),
        st.Page(budget_pages.annual_page, title="Annual", icon="📅", url_path="annual"),
        st.Page(budget_pages.transactions_page, title="Transactions", icon="🧾", url_path="transactions"),
        st.Page(budget_pages.net_worth_page, title="Net worth", icon="📈", url_path="net-worth"),
        st.Page(budget_pages.subscriptions_page, title="Subscriptions", icon="🔁", url_path="subscriptions"),
        st.Page(budget_pages.plan_page, title="Plan & setup", icon="🎯", url_path="plan"),
    ],
    "Statements": [
        st.Page(organize_page, title="Organize", icon="📥", url_path="organize"),
        st.Page(settings_page, title="Settings", icon="⚙️", url_path="settings"),
    ],
}, position="top")
pages.run()

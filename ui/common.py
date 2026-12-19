"""Helpers shared by the pages: the settings kept in the session, and how
category dropdowns label income categories."""

import streamlit as st

from statements.settings import load_settings, save_settings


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


def income_labeler(income_only):
    """format_func for a category dropdown: names only used for income get
    "(income)" after them, unless the name already says so."""
    return lambda n: f"{n} (income)" if n in income_only and "income" not in n.lower() else n

"""Helpers shared by the Statements pages: the settings kept in the session."""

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

"""Page styling. The theme colors live in .streamlit/config.toml; this adds
what the config can't: lighter cards on the grey page and a dark header bar."""

import streamlit as st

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


def apply():
    st.markdown(THEME_CSS, unsafe_allow_html=True)

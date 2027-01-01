"""Login gate and router."""
import runpy
import time
from pathlib import Path

import streamlit as st

import admin_console
from db import registry

st.set_page_config(page_title="Procurement Platform", layout="wide")

# Set the blue theme from code so it applies even if the .streamlit folder is not uploaded
THEME = {"theme.primaryColor": "#2457FF",
         "theme.light.primaryColor": "#2457FF", "theme.light.backgroundColor": "#F3F6FD",
         "theme.light.secondaryBackgroundColor": "#EAF0FE", "theme.light.textColor": "#10224A",
         "theme.dark.primaryColor": "#2457FF", "theme.dark.backgroundColor": "#0D1324",
         "theme.dark.secondaryBackgroundColor": "#1C2742", "theme.dark.textColor": "#EEF2FF"}
if st.get_option("theme.primaryColor") != "#2457FF" and "themed" not in st.session_state:
    for option, value in THEME.items():
        st._config.set_option(option, value)
    st.session_state.themed = True
    st.rerun()


@st.cache_resource
def bootstrap():
    try:
        password = st.secrets.get("MASTER_PASSWORD")
    except FileNotFoundError:
        password = None
    registry.ensure_owner(password)


try:
    bootstrap()
except ValueError:
    st.error("MASTER_PASSWORD in Secrets must be at least 8 characters.")
    st.stop()
except Exception as error:
    st.error(f"Could not connect to the database. Check DATABASE_URL in Secrets. ({type(error).__name__})")
    st.stop()
username = st.session_state.get("username")
account = registry.account(username) if username else None

if not account:
    st.title("Sign in")
    with st.form("login"):
        name = st.text_input("Username")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            if registry.verify(name, password):
                st.session_state.clear()
                st.session_state.username = name.strip().lower()
                st.rerun()
            time.sleep(2)
            st.error("Sign in failed.")
    st.stop()

with st.sidebar:
    st.markdown(f"**{account[1] or 'Platform owner'}**  \n{username}")
    if st.button("Sign out"):
        st.session_state.clear()
        st.rerun()

if account[0] is None:
    admin_console.render()
else:
    runpy.run_path(str(Path(__file__).with_name("workspace.py")), init_globals={"TENANT_ID": account[0], "USERNAME": username,
                                 "ROLE": account[4]})

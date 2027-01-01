"""Owner-only console for businesses and users."""
import streamlit as st

from db import registry


def attempt(action, *args):
    try:
        action(*args)
        st.rerun()
    except Exception as error:
        st.error(str(error))


def render():
    st.title("Platform administration")
    with st.form("tenant", clear_on_submit=True):
        st.markdown("**Create a business account**")
        a, b, c = st.columns(3)
        name = a.text_input("Business name")
        user = b.text_input("First username")
        password = c.text_input("Temporary password", type="password")
        if st.form_submit_button("Create business"):
            attempt(registry.add_tenant, name, user, password)
    tenants, users = registry.listing()
    for tenant_id, name, active in tenants:
        with st.expander(f"{name}: {'active' if active else 'blocked'}"):
            if st.button("Block business" if active else "Activate business", key=f"t{tenant_id}"):
                attempt(registry.set_active, "tenants", tenant_id, not active)
            for username, owner_id, enabled, role in users:
                if owner_id == tenant_id:
                    a, b, c = st.columns([3, 1, 1])
                    a.write(f"{username}: {role}, {'enabled' if enabled else 'disabled'}")
                    other = "staff" if role == "manager" else "manager"
                    if c.button(f"Make {other}", key=f"r{username}"):
                        attempt(registry.set_role, username, other)
                    if b.button("Disable" if enabled else "Enable", key=f"u{username}"):
                        attempt(registry.set_active, "users", username, not enabled)
            with st.form(f"user{tenant_id}", clear_on_submit=True):
                username = st.text_input("Username (new user or password reset)")
                password = st.text_input("Password", type="password")
                role = st.selectbox("Role", ["staff", "manager"], index=None,
                                    placeholder="Keep current, or staff if new")
                if st.form_submit_button("Save user"):
                    attempt(registry.set_user, username, password, tenant_id, role)

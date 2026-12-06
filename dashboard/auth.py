"""Login gate for the dashboard (scrypt-hashed password, shared brute-force lockout)."""
from __future__ import annotations

import hmac
import os
import time

import streamlit as st

from src import config  # noqa: F401  (loads .env)
from src.security import verify_password

MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 60


@st.cache_resource
def _attempts() -> dict:
    """Process-wide state, shared by all browser sessions."""
    return {"failures": 0, "locked_until": 0.0}


def require_login() -> None:
    """Block the page until the user is authenticated. Secure by default."""
    if os.getenv("DASHBOARD_AUTH_DISABLED", "").strip().lower() in {"1", "true", "yes"}:
        st.sidebar.warning("Dashboard authentication is DISABLED (development only).")
        return

    stored_hash = (os.getenv("DASHBOARD_PASSWORD_HASH") or "").strip()
    expected_user = os.getenv("DASHBOARD_USER", "admin")

    if not stored_hash:
        st.error("Dashboard locked: no credentials configured. Run "
                 "`python scripts/security_setup.py init-env` (see SECURITY.md).")
        st.stop()

    if st.session_state.get("authenticated"):
        if st.sidebar.button("Log out"):
            st.session_state.clear()
            st.rerun()
        return

    state = _attempts()
    st.markdown("### Sign in")
    with st.form("login"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in")

    if submitted:
        remaining = state["locked_until"] - time.time()
        if remaining > 0:
            st.error(f"Too many failed attempts. Try again in {int(remaining) + 1} s.")
        else:
            password_ok = verify_password(password, stored_hash)  # always run: constant work
            user_ok = hmac.compare_digest(username.encode(), expected_user.encode())
            if password_ok and user_ok:
                state["failures"] = 0
                st.session_state["authenticated"] = True
                st.rerun()
            state["failures"] += 1
            if state["failures"] >= MAX_ATTEMPTS:
                state["failures"], state["locked_until"] = 0, time.time() + LOCKOUT_SECONDS
            st.error("Invalid credentials.")
    st.stop()

"""Dashboard login gate (Streamlit AppTest)."""
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from src.security import hash_password  # noqa: E402

from pathlib import Path  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "dashboard" / "app.py")
PASSWORD = "a-long-test-password"


@pytest.fixture(autouse=True)
def reset_lockout():
    from dashboard import auth

    auth._attempts.clear()
    yield
    auth._attempts.clear()


def run_app(monkeypatch, **env):
    for key in ("DASHBOARD_PASSWORD_HASH", "DASHBOARD_AUTH_DISABLED", "DASHBOARD_USER"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return AppTest.from_file(APP, default_timeout=60).run()


def texts(at):
    return " ".join([e.value for e in at.error] + [e.value for e in at.markdown])


def test_locked_when_no_credentials_configured(monkeypatch):
    at = run_app(monkeypatch)
    assert any("Dashboard locked" in e.value for e in at.error)
    assert not at.exception


def test_login_form_shown_and_wrong_password_rejected(monkeypatch):
    at = run_app(monkeypatch, DASHBOARD_PASSWORD_HASH=hash_password(PASSWORD))
    assert "Sign in" in texts(at)
    at.text_input[0].set_value("admin")
    at.text_input[1].set_value("wrong-password")
    at.button[0].click().run()
    assert any("Invalid credentials" in e.value for e in at.error)
    assert "authenticated" not in at.session_state


def test_correct_login_authenticates(monkeypatch):
    at = run_app(monkeypatch, DASHBOARD_PASSWORD_HASH=hash_password(PASSWORD))
    at.text_input[0].set_value("admin")
    at.text_input[1].set_value(PASSWORD)
    at.button[0].click().run()
    assert at.session_state["authenticated"] is True


def test_lockout_after_repeated_failures(monkeypatch):
    at = run_app(monkeypatch, DASHBOARD_PASSWORD_HASH=hash_password(PASSWORD))
    for _ in range(6):
        at.text_input[0].set_value("admin")
        at.text_input[1].set_value("nope-nope-nope")
        at.button[0].click().run()
    assert any("Too many failed attempts" in e.value for e in at.error)

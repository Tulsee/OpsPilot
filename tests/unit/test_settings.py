import pytest
from pydantic import ValidationError

from opspilot.settings import Settings


def test_defaults_bind_to_localhost_and_forbid_mutation():
    s = Settings(_env_file=None)
    assert s.app_host == "127.0.0.1"
    assert s.max_tool_calls == 12
    assert s.max_agent_rounds == 2


def test_mutating_tools_can_never_be_enabled():
    with pytest.raises(ValidationError, match="read-only"):
        Settings(_env_file=None, allow_mutating_tools=True)


def test_non_local_bind_is_refused_without_token():
    with pytest.raises(ValidationError, match="API_TOKEN"):
        Settings(_env_file=None, app_host="0.0.0.0")  # noqa: S104


def test_environment_overrides(monkeypatch):
    monkeypatch.setenv("MAX_TOOL_CALLS", "7")
    assert Settings(_env_file=None).max_tool_calls == 7

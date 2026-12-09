import pytest
from job.main import check_session, required_scopes
from job.config import Settings
from job.sync import SyncError


def test_refuse_broad_or_incomplete_credentials():
    settings = Settings()

    class Session:
        def __init__(self, scopes):
            self.scopes = scopes

        def session(self):
            return {
                "scopes": self.scopes,
                "capabilities": {"conditional_patch": "revision-v1", "files": "opaque-key-v1"},
            }

    for scopes in [
        ["full"],
        ["admin"],
        list(required_scopes(settings)) + ["tables:read:people"],
        [],
    ]:
        with pytest.raises(SyncError):
            check_session(Session(scopes), settings)
    check_session(Session(list(required_scopes(settings))), settings)


@pytest.mark.parametrize("command", ["run", "inspect"])
def test_only_run_starts_flighty_before_reading(monkeypatch, tmp_path, command):
    import subprocess
    import job.main as cli

    calls = []
    monkeypatch.setattr(cli, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "load_settings", Settings)
    monkeypatch.setattr(subprocess, "run", lambda args, **kwargs: calls.append((args, kwargs)))

    def read(_):
        calls.append("read")
        raise SyncError("synthetic source stop")

    monkeypatch.setattr(cli, "read_flights", read)
    assert cli.main([command]) == 1
    expected = ["read"]
    if command == "run":
        expected.insert(
            0,
            (
                ["/usr/bin/open", "-g", "-a", "Flighty"],
                {
                    "check": True,
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL,
                },
            ),
        )
    assert calls == expected


def test_move_hub_carries_the_credential_and_baseline_to_the_new_url(monkeypatch, tmp_path):
    import json
    import job.main as cli
    from job.credentials import account

    old, new = "https://old.test", "https://new.test"
    (tmp_path / "config.json").write_text(json.dumps({"hub_url": old}))
    (tmp_path / "verification.json").write_text(
        json.dumps({"hub_url": old, "source": "x", "source_rows": 3})
    )
    tokens = {account(old): "device-token"}
    sessions = []

    class Hub:
        def __init__(self, url, token):
            sessions.append((url, token))

        def close(self):
            pass

    monkeypatch.setattr(cli, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(
        cli,
        "load_settings",
        lambda: Settings.model_validate_json((tmp_path / "config.json").read_text()),
    )
    monkeypatch.setattr(cli, "Hub", Hub)
    monkeypatch.setattr(cli, "check_session", lambda hub, settings: None)
    monkeypatch.setattr(cli, "read_token", lambda key: tokens[key])
    monkeypatch.setattr(cli, "store_token", lambda key, token: tokens.__setitem__(key, token))
    monkeypatch.setattr(cli, "delete_token", lambda key: tokens.pop(key))
    assert cli.main(["move-hub", "--hub-url", new]) == 0
    assert sessions == [(new, "device-token")]
    assert tokens == {account(new): "device-token"}
    assert json.loads((tmp_path / "config.json").read_text())["hub_url"] == new
    assert json.loads((tmp_path / "verification.json").read_text())["hub_url"] == new


@pytest.mark.parametrize(
    ("case", "exit_code", "pinged"),
    [
        ("complete", 0, True),
        ("manual", 0, False),
        ("partial", 0, False),
        ("readback-failed", 1, False),
        ("supplier-failed", 0, False),
        ("monitoring-failed", 0, True),
    ],
)
def test_heartbeat_reports_only_a_complete_verified_scheduled_mirror(
    monkeypatch, tmp_path, capsys, case, exit_code, pinged
):
    import json
    import subprocess
    from types import SimpleNamespace

    import httpx
    import job.main as cli
    from job.source import Snapshot

    settings = Settings(hub_url="https://mirror.test", source=tmp_path / "flights.db")
    proof = {"source": str(settings.source), "source_rows": 1, "hub_url": settings.hub_url}
    (tmp_path / "verification.json").write_text(json.dumps(proof))
    complete = case != "partial"
    pings = []
    supplier = ["/fixture/read-monitor"]
    endpoint = "https://monitor.test/private-fixture-key"
    monkeypatch.setattr(cli, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "read_flights", lambda _: Snapshot([{"id": "flight"}], complete))
    monkeypatch.setattr(cli, "Hub", lambda *_: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(cli, "check_session", lambda *args: None)
    monkeypatch.setenv("FLIGHTY_SYNC_TOKEN", "fixture-consumer-token")
    if case == "manual":
        monkeypatch.delenv("FLIGHTY_SYNC_HEALTHCHECK_URL_COMMAND", raising=False)
    else:
        monkeypatch.setenv("FLIGHTY_SYNC_HEALTHCHECK_URL_COMMAND", json.dumps(supplier))

    def sync(hub, rows, **opts):
        assert opts["complete"] == complete
        if case == "readback-failed":
            raise SyncError("Destination readback mismatch")
        return {"unchanged": 1}

    def command(args, **opts):
        if args[0] == "/usr/bin/open":
            return None
        assert args == supplier and opts["timeout"] == 5
        assert opts["capture_output"] and opts["check"]
        if case == "supplier-failed":
            raise subprocess.CalledProcessError(1, args, stderr=endpoint)
        return SimpleNamespace(stdout=endpoint + "\n")

    def post(url, **opts):
        status = json.loads((tmp_path / "status.json").read_text())
        assert status["state"] == "success"
        assert status["source_complete"] is True
        assert status["freshness"] == "local_cache_only"
        assert status["unchanged"] == 1
        assert str(url) == endpoint
        assert opts == {"timeout": 5, "follow_redirects": False}
        pings.append(str(url))
        if case == "monitoring-failed":
            raise httpx.ConnectError(endpoint)
        return httpx.Response(200, request=httpx.Request("POST", endpoint))

    monkeypatch.setattr(cli, "sync_flights", sync)
    monkeypatch.setattr(subprocess, "run", command)
    monkeypatch.setattr(httpx, "post", post)
    assert cli.main(["run"]) == exit_code
    assert pings == ([endpoint] if pinged else [])
    status = json.loads((tmp_path / "status.json").read_text())
    if exit_code == 0:
        assert status["source_complete"] == complete
        assert status["state"] == "success"
    out, err = capsys.readouterr()
    assert endpoint not in out + err and "fixture-consumer-token" not in out + err
    if "failed" in case and exit_code == 0:
        assert "Heartbeat ping failed:" in err

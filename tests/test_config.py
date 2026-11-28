"""--doctor --json, --check-endpoint --json, --key-stdin and --setup --url --json."""

import io
import json
import stat
import tomllib
import urllib.error
import urllib.request

import pytest

from prosefix import tools
from prosefix.cli import main

URL = "http://models.test/v1"


class Server:
    """A fake OpenAI-compatible server behind urllib.request.urlopen.
    Each model is an id or a whole /models entry."""

    def __init__(self, monkeypatch, models=("m1", "m2"), chat_ok=True):
        self.models, self.chat_ok, self.requests = list(models), chat_ok, []
        monkeypatch.setattr(urllib.request, "urlopen", self.urlopen)

    def urlopen(self, req, timeout=None):
        self.requests.append(req)
        if req.full_url.endswith("/models"):
            data = [m if isinstance(m, dict) else {"id": m} for m in self.models]
            return io.BytesIO(json.dumps({"data": data}).encode())
        if not self.chat_ok:
            raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(
                b"bad key " + (req.get_header("Authorization") or "").encode()))
        reply = {"choices": [{"message": {"content": '{"ok": true}'}}]}
        return io.BytesIO(json.dumps(reply).encode())

    def auth(self):
        return {r.get_header("Authorization") for r in self.requests}


def run(capsys, monkeypatch, argv, stdin=""):
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def write_config(home, text):
    path = home / "prosefix" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_doctor_json_shape(capsys, monkeypatch):
    code, out, _ = run(capsys, monkeypatch, ["--doctor", "--json", "--llm", "none"])
    doc = json.loads(out)
    assert code == 0 and doc["schema"] == 1
    assert [t["name"] for t in doc["tools"]] == ["vale", "languagetool", "typos"]
    for t in doc["tools"]:
        assert set(t) == {"name", "found", "version", "path", "adds", "fix"}
    assert doc["endpoint"]["found"] is False
    assert doc["config_file"] is None


def test_doctor_json_without_tools(capsys, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setattr(tools, "BREW_PATHS", ())
    _, out, _ = run(capsys, monkeypatch, ["--doctor", "--json", "--llm", "none"])
    by_name = {t["name"]: t for t in json.loads(out)["tools"]}
    assert all(not t["found"] and t["version"] is None and t["path"] is None for t in by_name.values())
    assert by_name["vale"]["fix"] == "brew install vale"
    assert by_name["typos"]["fix"] == "brew install typos-cli"


def _fake_brew(directory):
    path = directory / "brew"
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_doctor_json_fix_uses_brews_full_path(capsys, monkeypatch, tmp_path):
    brew = _fake_brew(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    _, out, _ = run(capsys, monkeypatch, ["--doctor", "--json", "--llm", "none"])
    by_name = {t["name"]: t for t in json.loads(out)["tools"]}
    assert by_name["vale"]["fix"] == f"{brew} install vale"
    assert by_name["typos"]["fix"] == f"{brew} install typos-cli"
    _, out, _ = run(capsys, monkeypatch, ["--doctor", "--llm", "none"])
    assert "missing  brew install vale" in out and str(brew) not in out


def test_doctor_json_fix_finds_brew_off_path(capsys, monkeypatch, tmp_path):
    brew = _fake_brew(tmp_path)
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setattr(tools, "BREW_PATHS", (str(tmp_path / "missing"), str(brew)))
    _, out, _ = run(capsys, monkeypatch, ["--doctor", "--json", "--llm", "none"])
    assert {t["name"]: t for t in json.loads(out)["tools"]}["vale"]["fix"] == f"{brew} install vale"


def test_doctor_json_endpoint_and_files(capsys, monkeypatch, isolated_llm_config, tmp_path):
    Server(monkeypatch)
    path = write_config(isolated_llm_config, f'[llm]\nurl = "{URL}"\nmodel = "m1"\n')
    (tmp_path / "prosefix.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    _, out, _ = run(capsys, monkeypatch, ["--doctor", "--json"])
    doc = json.loads(out)
    assert doc["endpoint"] == {"found": True, "url": URL, "model": "m1", "source": str(path),
                               "error": None}
    assert doc["config_file"] == str(path)
    assert doc["settings_file"] == str(tmp_path / "prosefix.toml")


def test_doctor_json_unset_key_variable(capsys, monkeypatch, isolated_llm_config):
    monkeypatch.delenv("PROSEFIX_TEST_KEY", raising=False)
    write_config(isolated_llm_config,
                 f'[llm]\nurl = "{URL}"\nmodel = "m1"\napi_key_env = "PROSEFIX_TEST_KEY"\n')
    code, out, _ = run(capsys, monkeypatch, ["--doctor", "--json"])
    endpoint = json.loads(out)["endpoint"]
    assert code == 0 and endpoint["found"] is False
    assert "PROSEFIX_TEST_KEY" in endpoint["error"]


def test_check_endpoint_json_ok(capsys, monkeypatch):
    Server(monkeypatch)
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL])
    doc = json.loads(out)
    assert code == 0 and doc["ok"] is True and doc["error"] is None
    assert doc["url"] == URL and doc["model"] == "m1" and doc["models"] == ["m1", "m2"]
    assert isinstance(doc["latency_ms"], int)
    assert doc["model_info"] == [{"id": "m1", "created": None}, {"id": "m2", "created": None}]


def test_check_endpoint_json_model_info(capsys, monkeypatch):
    server = Server(monkeypatch, models=[
        {"id": "unix", "created": 1700000000},
        {"id": "iso", "created_at": "2023-11-14T22:13:20Z"},
        {"id": "offset", "created_at": "2023-11-14T23:13:20+01:00"},
        {"id": "garbled", "created_at": "last Tuesday"},
        {"id": "openai/*", "created": 1},
        {"id": "bare"}])
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL,
                                             "--model", "unix"])
    doc = json.loads(out)
    assert code == 0 and doc["models"] == ["unix", "iso", "offset", "garbled", "bare"]
    assert doc["model_info"] == [{"id": "unix", "created": 1700000000},
                                 {"id": "iso", "created": 1700000000},
                                 {"id": "offset", "created": 1700000000},
                                 {"id": "garbled", "created": None},
                                 {"id": "bare", "created": None}]
    assert sum(r.full_url.endswith("/models") for r in server.requests) == 1


def test_check_endpoint_json_chat_fails(capsys, monkeypatch):
    Server(monkeypatch, chat_ok=False)
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL])
    doc = json.loads(out)
    assert code == 1 and doc["ok"] is False and "500" in doc["error"]


def test_check_endpoint_json_no_endpoint(capsys, monkeypatch):
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json"])
    doc = json.loads(out)
    assert code == 1 and doc["ok"] is False and doc["error"]
    assert doc["models"] == [] and doc["model_info"] == []


def test_check_endpoint_json_configuration_error(capsys, monkeypatch, isolated_llm_config):
    write_config(isolated_llm_config, "[llm]\nbogus = 1\n")
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json"])
    doc = json.loads(out)
    assert code == 1 and doc["ok"] is False and "bogus" in doc["error"]


def test_url_flag_ignores_a_broken_config(capsys, monkeypatch, isolated_llm_config):
    Server(monkeypatch)
    write_config(isolated_llm_config, "[llm]\nbogus = 1\n")
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL])
    assert code == 0 and json.loads(out)["ok"] is True


def test_no_model_listed(capsys, monkeypatch):
    Server(monkeypatch, models=())
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL])
    assert code == 1 and "no model" in json.loads(out)["error"]


def test_key_stdin_reaches_the_header_and_nothing_prints_it(capsys, monkeypatch):
    server = Server(monkeypatch, chat_ok=False)
    code, out, err = run(capsys, monkeypatch,
                         ["--check-endpoint", "--json", "--url", URL, "--key-stdin"],
                         stdin="sk-secret-123\nignored\n")
    assert server.auth() == {"Bearer sk-secret-123"}
    assert "sk-secret-123" not in out + err


def test_saved_key_is_kept_for_the_same_url_only(capsys, monkeypatch, isolated_llm_config):
    server = Server(monkeypatch)
    write_config(isolated_llm_config, f'[llm]\nurl = "{URL}"\nmodel = "m1"\napi_key = "saved-key"\n')
    run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL + "/"])
    assert server.auth() == {"Bearer saved-key"}
    server.requests.clear()
    run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", "http://other.test/v1"])
    assert server.auth() == {"Bearer none"}


@pytest.mark.parametrize("argv", [["--doctor", "--key-stdin"],
                                  ["--check-endpoint", "--key-stdin"],
                                  ["--setup", "--key-stdin"],
                                  ["--setup", "--url", URL, "--key-stdin"],
                                  ["--thinking-switch"],
                                  ["--check-endpoint", "--json", "--thinking-switch"],
                                  ["--setup", "--thinking-switch"]])
def test_key_stdin_and_thinking_switch_usage_errors(capsys, monkeypatch, argv):
    with pytest.raises(SystemExit) as e:
        run(capsys, monkeypatch, argv)
    assert e.value.code == 2


def test_an_error_body_that_echoes_the_key_is_hidden(capsys, monkeypatch):
    Server(monkeypatch, chat_ok=False)
    code, out, err = run(capsys, monkeypatch,
                         ["--check-endpoint", "--json", "--url", URL, "--key-stdin"],
                         stdin="sk-secret-123\n")
    doc = json.loads(out)
    assert code == 1 and "bad key Bearer (hidden)" in doc["error"]
    assert "sk-secret-123" not in out + err


SETUP = ["--setup", "--json", "--url", URL, "--key-stdin"]


def test_setup_writes_the_config(capsys, monkeypatch, isolated_llm_config):
    Server(monkeypatch)
    code, out, err = run(capsys, monkeypatch, SETUP, stdin="sk-secret-123\n")
    path = isolated_llm_config / "prosefix" / "config.toml"
    doc = json.loads(out)
    assert code == 0 and doc == {"ok": True, "written": str(path), "url": URL, "model": "m1",
                                 "error": None}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    table = tomllib.loads(path.read_text())["llm"]
    assert table == {"url": URL, "model": "m1", "api_key": "sk-secret-123"}
    assert "sk-secret-123" not in out + err


def test_setup_keeps_the_saved_key_for_the_same_url(capsys, monkeypatch, isolated_llm_config):
    Server(monkeypatch)
    path = write_config(isolated_llm_config, f'[llm]\nurl = "{URL}"\nmodel = "m1"\napi_key = "saved"\n')
    code, _, _ = run(capsys, monkeypatch, ["--setup", "--json", "--url", URL, "--model", "m2"])
    assert code == 0
    assert tomllib.loads(path.read_text())["llm"] == {"url": URL, "model": "m2", "api_key": "saved"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_setup_writes_nothing_when_the_test_fails(capsys, monkeypatch, isolated_llm_config):
    Server(monkeypatch, chat_ok=False)
    code, out, _ = run(capsys, monkeypatch, SETUP, stdin="k\n")
    doc = json.loads(out)
    assert code == 1 and doc["ok"] is False and doc["written"] is None and doc["error"]
    assert not (isolated_llm_config / "prosefix").exists()


def test_setup_replaces_a_config_with_an_unset_key_variable(capsys, monkeypatch, isolated_llm_config):
    Server(monkeypatch)
    monkeypatch.delenv("PROSEFIX_TEST_KEY", raising=False)
    path = write_config(isolated_llm_config,
                        '[llm]\nurl = "http://old.test/v1"\nmodel = "x"\napi_key_env = "PROSEFIX_TEST_KEY"\n'
                        '\n[other]\nkeep = 1\n')
    code, _, _ = run(capsys, monkeypatch, ["--setup", "--json", "--url", URL])
    data = tomllib.loads(path.read_text())
    assert code == 0 and data["llm"] == {"url": URL, "model": "m1"} and data["other"] == {"keep": 1}
    assert (path.parent / "config.toml.bak").exists()


def test_setup_trims_the_url_and_writes_thinking_switch_only_on_request(
        capsys, monkeypatch, isolated_llm_config):
    Server(monkeypatch)
    path = isolated_llm_config / "prosefix" / "config.toml"
    run(capsys, monkeypatch, ["--setup", "--json", "--url", URL + "/chat/completions"])
    assert tomllib.loads(path.read_text())["llm"] == {"url": URL, "model": "m1"}
    run(capsys, monkeypatch, ["--setup", "--json", "--url", URL, "--thinking-switch"])
    assert tomllib.loads(path.read_text())["llm"]["thinking_switch"] is True


@pytest.mark.parametrize("argv", [["--setup", "--json"], ["--setup", "--url", URL]])
def test_setup_usage_errors(capsys, monkeypatch, argv):
    with pytest.raises(SystemExit) as e:
        run(capsys, monkeypatch, argv)
    assert e.value.code == 2


def test_setup_for_a_different_url_writes_no_key(capsys, monkeypatch, isolated_llm_config):
    Server(monkeypatch)
    path = write_config(isolated_llm_config, f'[llm]\nurl = "{URL}"\nmodel = "m1"\napi_key = "saved"\n'
                                             'timeout = 5\nthinking_switch = true\n')
    code, _, _ = run(capsys, monkeypatch, ["--setup", "--json", "--url", "http://other.test/v1"])
    assert code == 0
    assert tomllib.loads(path.read_text())["llm"] == {"url": "http://other.test/v1", "model": "m1"}


def test_setup_for_the_same_url_keeps_timeout_and_thinking_switch(
        capsys, monkeypatch, isolated_llm_config):
    server = Server(monkeypatch)
    path = write_config(isolated_llm_config, f'[llm]\nurl = "{URL}"\nmodel = "m1"\napi_key = "saved"\n'
                                             'timeout = 5\nthinking_switch = true\n')
    code, _, _ = run(capsys, monkeypatch,
                     ["--setup", "--json", "--url", URL, "--model", "m2", "--timeout", "9"])
    assert code == 0
    assert tomllib.loads(path.read_text())["llm"] == {
        "url": URL, "model": "m2", "api_key": "saved", "timeout": 5, "thinking_switch": True}
    body = json.loads(server.requests[-1].data)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


def test_same_url_keeps_a_saved_key_variable(capsys, monkeypatch, isolated_llm_config):
    server = Server(monkeypatch)
    path = write_config(isolated_llm_config, f'[llm]\nurl = "{URL}/chat/completions"\nmodel = "m1"\n'
                                             'api_key_env = "PROSEFIX_TEST_KEY"\n')
    monkeypatch.setenv("PROSEFIX_TEST_KEY", "env-key")
    run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL])
    assert server.auth() == {"Bearer env-key"}
    code, out, _ = run(capsys, monkeypatch, ["--setup", "--json", "--url", URL, "--model", "m2"])
    assert code == 0 and "env-key" not in path.read_text()
    assert tomllib.loads(path.read_text())["llm"] == {
        "url": URL, "model": "m2", "api_key_env": "PROSEFIX_TEST_KEY"}
    monkeypatch.delenv("PROSEFIX_TEST_KEY")
    code, _, _ = run(capsys, monkeypatch, ["--setup", "--json", "--url", URL, "--model", "m1"])
    assert code == 0 and tomllib.loads(path.read_text())["llm"]["api_key_env"] == "PROSEFIX_TEST_KEY"
    code, _, _ = run(capsys, monkeypatch, SETUP, stdin="typed\n")
    assert tomllib.loads(path.read_text())["llm"] == {"url": URL, "model": "m1", "api_key": "typed"}


def test_saved_key_comes_from_adjudicates_config_too(capsys, monkeypatch, isolated_llm_config):
    # set up through adjudicate's shared config: prosefix's own file does not exist
    server = Server(monkeypatch)
    shared = isolated_llm_config / "adjudicate" / "config.toml"
    shared.parent.mkdir(parents=True)
    shared.write_text(f'[llm]\nurl = "{URL}"\nmodel = "m1"\napi_key = "shared-key"\n')
    run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL, "--model", "m2"])
    assert server.auth() == {"Bearer shared-key"}
    code, _, _ = run(capsys, monkeypatch, ["--setup", "--json", "--url", URL, "--model", "m2"])
    path = isolated_llm_config / "prosefix" / "config.toml"
    assert code == 0 and tomllib.loads(path.read_text())["llm"] == {
        "url": URL, "model": "m2", "api_key": "shared-key"}


def test_a_key_from_a_variable_is_saved_as_its_name(capsys, monkeypatch, isolated_llm_config):
    server = Server(monkeypatch)
    monkeypatch.setenv("ADJUDICATE_LLM_URL", URL)
    monkeypatch.setenv("ADJUDICATE_LLM_KEY", "env-key")
    run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL, "--model", "m2"])
    assert server.auth() == {"Bearer env-key"}
    code, _, _ = run(capsys, monkeypatch, ["--setup", "--json", "--url", URL, "--model", "m2"])
    path = isolated_llm_config / "prosefix" / "config.toml"
    assert code == 0 and "env-key" not in path.read_text()
    assert tomllib.loads(path.read_text())["llm"]["api_key_env"] == "ADJUDICATE_LLM_KEY"

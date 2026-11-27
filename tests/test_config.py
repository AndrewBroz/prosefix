"""--doctor --json, --check-endpoint --json, --key-stdin and --setup --url --json."""

import io
import json
import urllib.error
import urllib.request

import pytest

from prosefix.cli import main

URL = "http://models.test/v1"


class Server:
    """A fake OpenAI-compatible server behind urllib.request.urlopen."""

    def __init__(self, monkeypatch, models=("m1", "m2"), chat_ok=True):
        self.models, self.chat_ok, self.requests = list(models), chat_ok, []
        monkeypatch.setattr(urllib.request, "urlopen", self.urlopen)

    def urlopen(self, req, timeout=None):
        self.requests.append(req)
        if req.full_url.endswith("/models"):
            return io.BytesIO(json.dumps({"data": [{"id": m} for m in self.models]}).encode())
        if not self.chat_ok:
            raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b"it broke"))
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
    _, out, _ = run(capsys, monkeypatch, ["--doctor", "--json", "--llm", "none"])
    tools = {t["name"]: t for t in json.loads(out)["tools"]}
    assert all(not t["found"] and t["version"] is None and t["path"] is None for t in tools.values())
    assert tools["vale"]["fix"] == "brew install vale"
    assert tools["typos"]["fix"] == "brew install typos-cli"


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


def test_check_endpoint_json_chat_fails(capsys, monkeypatch):
    Server(monkeypatch, chat_ok=False)
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json", "--url", URL])
    doc = json.loads(out)
    assert code == 1 and doc["ok"] is False and "500" in doc["error"]


def test_check_endpoint_json_no_endpoint(capsys, monkeypatch):
    code, out, _ = run(capsys, monkeypatch, ["--check-endpoint", "--json"])
    doc = json.loads(out)
    assert code == 1 and doc["ok"] is False and doc["error"]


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


def test_key_stdin_needs_check_endpoint_or_setup(capsys, monkeypatch):
    with pytest.raises(SystemExit) as e:
        run(capsys, monkeypatch, ["--doctor", "--key-stdin"])
    assert e.value.code == 2

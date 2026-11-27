"""Endpoint configuration for machine callers: --doctor, --check-endpoint and --setup as JSON."""

from __future__ import annotations

import io
import platform
import time
from pathlib import Path
from typing import TextIO

from adjudicate import ConfigError, resolve_endpoint
from adjudicate.llm import DEFAULT_TIMEOUT, Endpoint, LLMError, config_home, list_models, read_config
from adjudicate.setup import PING, Prompter, save_config

from . import __version__, tools
from .settings import SettingsError, find_project


def config_path() -> Path:
    return config_home() / "prosefix" / "config.toml"


def read_key(stdin: TextIO) -> str:
    """The first line of stdin, stripped."""
    return stdin.readline().strip()


def _preset(llm: str) -> str:
    return "none" if llm in ("none", "cached") else llm


def _saved_key(url: str) -> str:
    """The api_key in prosefix's config file when that file's url is `url`, else ""."""
    try:
        saved = read_config(config_path())
    except ConfigError:
        return ""
    if "url" not in saved or saved["url"][0].rstrip("/") != url.rstrip("/"):
        return ""
    return saved.get("api_key", ("",))[0]


def endpoint_from_flags(llm: str, url, model, key, timeout, thinking_switch=False) -> Endpoint | None:
    """With `url`, an endpoint built from the flags alone, so a broken config file cannot
    block testing it. Without, the endpoint prosefix would use (None for no model)."""
    if not url:
        return resolve_endpoint("prosefix", _preset(llm), model=model, key=key or None,
                                timeout=timeout)
    if timeout is not None and timeout <= 0:
        raise ConfigError(f"--timeout must be a positive number of seconds, not {timeout!r}")
    url = url.rstrip("/").removesuffix("/chat/completions").rstrip("/")
    ep = Endpoint(url, model or "", key or _saved_key(url), timeout=timeout or DEFAULT_TIMEOUT,
                  thinking_switch=thinking_switch)
    if not ep.model:
        models = list_models(ep) or []
        if not models:
            raise ConfigError(f"no model set for {url} and the server lists none; pass --model")
        ep.model = models[0]
    return ep


def test_endpoint(ep: Endpoint) -> dict:
    """List the models, then send one chat request."""
    models = list_models(ep) or []
    t0 = time.monotonic()
    try:
        ep.chat(PING, "ping", timeout=min(ep.timeout, 30))
        ok, error = True, None
    except LLMError as e:
        ok, error = False, str(e)
        if ep.key:
            error = error.replace(ep.key, "(hidden)")
    return {"ok": ok, "url": ep.url, "model": ep.model, "models": models,
            "latency_ms": round((time.monotonic() - t0) * 1000), "error": error}


def failure(error: str) -> dict:
    return {"ok": False, "url": None, "model": None, "models": [], "latency_ms": None,
            "error": error}


def doctor(llm: str, url, model, timeout) -> dict:
    found = []
    detected = tools.detect()
    for name in ("vale", "languagetool", "typos"):
        path = getattr(detected, name)
        found.append({"name": name, "found": bool(path), "version": tools.version(path) if path else None,
                      "path": path, "adds": tools.ADDS[name], "fix": tools.install_hint(name)})
    endpoint = {"found": False, "url": None, "model": None, "source": None, "error": None}
    try:
        ep = resolve_endpoint("prosefix", _preset(llm), url=url, model=model, timeout=timeout)
    except ConfigError as e:
        endpoint["error"] = str(e)
    else:
        if ep is None:
            endpoint["error"] = ("--llm none: no model is used" if _preset(llm) == "none" else
                                 "nothing is configured and no local Ollama with a model is running")
        else:
            endpoint.update(found=True, url=ep.url, model=ep.model, source=ep.sources.get("url"))
    try:
        settings = find_project(Path.cwd()).source
    except SettingsError:
        settings = None
    path = config_path()
    return {"schema": 1, "prosefix": __version__, "python": platform.python_version(),
            "tools": found, "endpoint": endpoint,
            "config_file": str(path) if path.exists() else None,
            "settings_file": str(settings) if settings else None}


def setup(url, model, key, thinking_switch, timeout) -> dict:
    """Test the endpoint and, only if the test passes, save it as prosefix's [llm] table."""
    result = {"ok": False, "written": None, "url": None, "model": None, "error": None}
    try:
        ep = endpoint_from_flags("auto", url, model, key, timeout, thinking_switch)
    except ConfigError as e:
        return {**result, "error": str(e)}
    tested = test_endpoint(ep)
    result.update(url=ep.url, model=ep.model, error=tested["error"])
    if not tested["ok"]:
        return result
    values = {"url": ep.url, "model": ep.model}
    if ep.key:
        values["api_key"] = ep.key
    if thinking_switch:
        values["thinking_switch"] = True
    path, out = config_path(), io.StringIO()
    # The input answers save_config's "Replace?" question about an existing [llm] table.
    if not save_config(path, values, Prompter(io.StringIO("y\n"), out), secret=True):
        return {**result, "error": out.getvalue().strip()}
    return {**result, "ok": True, "written": str(path)}

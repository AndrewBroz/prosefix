# prosefix CLI and JSON for the Obsidian plugin: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build section 2 of the plugin contract, "CLI and JSON", in prosefix, as release 0.3.0.

**Architecture:** `engine.process` settles its output by running again on it until nothing changes, and composes every stage's changes against the input. `jsonout` gains `input_sha256`, question fields and a JSON-lines entry. `cli` gains `--json-lines`, `--decide`, `--key-stdin`, and JSON forms of `--doctor`, `--check-endpoint` and non-interactive `--setup`; the code for those three lives in a new `prosefix/config.py`.

**Tech Stack:** Python 3.11+, pytest, uv, adjudicate / stylefix / proofix as editable path sources.

**Spec:** `docs/superpowers/specs/2026-11-27-plugin-contract.md` (section 2 is the contract), with `docs/superpowers/specs/2026-11-27-obsidian-plugin-design.md` ("`output` is settled", "What prosefix and its libraries must add").

## Global Constraints

- The release is **0.3.0** (`pyproject.toml`, `prosefix/__init__.py`, man page `.TH`).
- All JSON offsets are UTF-16 code units. Change offsets are into the input; question offsets are into `output`.
- `status` is one of `changed`, `unchanged`, `skipped`, `error`. For `error`, only `path`, `status`, `reason` and `settings` are present.
- Exit codes: 0 success, 1 `--check` finding changes or `--check-endpoint` failing, 2 usage or configuration error. With `--json-lines`, a failure on one file is reported in its line and doesn't change the exit code.
- The config file is `$XDG_CONFIG_HOME/prosefix/config.toml` (default `~/.config/prosefix/config.toml`), written with mode 0600.
- An API key from `--key-stdin` is never echoed and never written anywhere except the config file by `--setup`.
- Tests never reach a real model: `tests/conftest.py` isolates config; fake endpoints subclass `adjudicate.llm.Endpoint` (see `test_model_removed_double_is_labelled_by_the_model`) or monkeypatch `urllib`.
- Writing: plain short sentences in docs, commits and comments (Andrew's CLAUDE.md).

## Review Focus

1. **Settling never converges** (two passes flip a span back and forth): the run must end, and `output` must be the input of the last run so review offsets stay exact. Test in Task 1.
2. **Text outside the BMP and front matter** before a question: UTF-16 offsets must point at the span in `output`. Test in Task 7.
3. **CRLF or non-UTF-8 locale on stdin** for `--json-lines -`: `input_sha256` must hash the exact bytes the plugin sent. Test in Task 2.
4. **An existing config with an unset `api_key_env`** when the user runs `--setup --url … --json`: setup must still test and write, not fail with a configuration error. Test in Task 5.
5. **A missing path in `--json-lines`**: one error line, exit 0, the other files still reported. Test in Task 3.

---

### Task 1: Settled output

**Files:**
- Modify: `prosefix/engine.py` (`process`)
- Test: `tests/test_engine.py`

**Interfaces:**
- Produces: `engine.process(...)` unchanged in signature. Its `FileResult.output` is settled; `FileResult.review` comes from the run whose input is `output`; `FileResult.changes` compose every stage from input to `output`. Review items are rebuilt with `dataclasses.replace` so new `ReviewItem` fields survive. Module constant `MAX_RUNS = 3`.
- Produces: `engine.compose_stages(original: str, stages: list[tuple[str, list[Change]]]) -> list[Change]`. Each stage is `(text_before, changes)`; consecutive stages chain. Ids are set before the call.

- [ ] **Step 1: Write the failing tests**

```python
def test_output_is_settled(monkeypatch):
    # an endpoint whose answer depends on the text: run 1 changes a word,
    # and the change exposes a second confident change that only a second run finds
    ...
    r = engine.process("t.md", text, s, ep, caches, replay=False)
    again = engine.process("t.md", r.output, s, ep, caches, replay=False)
    assert again.status == "unchanged" and again.output == r.output
    assert [(i.line, i.message) for i in again.review] == [(i.line, i.message) for i in r.review]
    assert apply_changes(text, r.changes) == r.output
    assert len({c.id for c in r.changes}) == len(r.changes)

def test_settling_stops_when_runs_never_converge(monkeypatch):
    # monkeypatch the single-run helper to flip "a" <-> "b" forever
    r = engine.process(...)
    assert calls == engine.MAX_RUNS
    assert apply_changes(text, r.changes) == r.output      # output = input of the last run
```

Use a real case for the first test: a `Settings(target="uk")` note where stylefix's change makes proofix's input differ, found by trying; if no natural case, monkeypatch the one-run helper to return a scripted sequence of texts.

- [ ] **Step 2: Run them; they fail.** `uv run pytest tests/test_engine.py -k settl -v`
- [ ] **Step 3: Implement.** Split today's body of `process` after front matter into `_run_once(body, settings, endpoint, caches, replay, parallel, lt, opts) -> _Run` with `text_in, middle, first, final, second, review, skipped`. `process` calls it until `final == text_in` or `MAX_RUNS` runs; on hitting the cap it drops the last run's stages and uses its input as output. Stage ids: stylefix stages `s1, s2, …`, second-pass stages `p1, p2, …`, numbered across runs. `compose_stages` folds: `effective = [c for c in R if c.id not in superseded(R)]`; `R = superseded_part + compose(original, text_k, effective, S)`; then close `depends_on` transitively.
- [ ] **Step 4: Run the full engine and CLI tests.** `uv run pytest tests/test_engine.py tests/test_cli.py -q` — all pass.
- [ ] **Step 5: Commit** `Settled output: prosefix runs again on its output until nothing changes; review items come from that run`

### Task 2: `input_sha256` and exact stdin

**Files:** Modify `prosefix/jsonout.py`, `prosefix/cli.py` (stdin read). Test `tests/test_cli.py`.

**Interfaces:** `jsonout.file_entry(r)` adds `"input_sha256": hashlib.sha256(r.original.encode("utf-8")).hexdigest()` for every status except `error`.

- [ ] **Step 1: Tests.** `test_json_input_sha256` (file: hash equals `sha256(path.read_bytes())`); `test_json_stdin_keeps_crlf_and_hashes_bytes` (monkeypatch `sys.stdin` with `io.TextIOWrapper(io.BytesIO(b"a\r\nb\r\n"), encoding="ascii")`; hash equals `sha256(b"a\r\nb\r\n")`); error entries have no `input_sha256`.
- [ ] **Step 2: Run; they fail.**
- [ ] **Step 3: Implement.** stdin is read as `sys.stdin.buffer.read().decode("utf-8")` when `buffer` exists (keeps `\r\n`, ignores the locale), else `sys.stdin.read()`. A decode error becomes the file's `error` result ("not UTF-8 text").
- [ ] **Step 4: Run; pass.**
- [ ] **Step 5: Commit** `JSON: input_sha256 on each file entry; stdin read as UTF-8 bytes, line endings kept`

### Task 3: `--json-lines`

**Files:** Modify `prosefix/cli.py`, `prosefix/jsonout.py`. Test `tests/test_cli.py`.

**Interfaces:**
- `jsonout.summary(endpoint, skipped) -> dict` = `{"schema":1,"prosefix":…,"endpoint":…,"skipped":[…]}`; `document()` uses it.
- `jsonout.line(entry_or_summary: dict, type_: str) -> str`: one compact JSON line, `"type"` first.

- [ ] **Step 1: Tests.**
  - `test_json_lines_one_line_per_file_then_summary`: two notes → three lines; the first two have `type == "file"`, the last `type == "summary"` with `schema == 1` and `prosefix == __version__`; notes untouched.
  - `test_json_lines_missing_path_is_an_error_line`: one real note and one missing path → an error line with only `type, path, status, reason, settings`, and exit 0.
  - `test_json_lines_stdin`: `- --stdin-filename x.md` → one file line with `path == "x.md"`, then the summary.
  - `test_json_lines_excludes_other_output_modes`: `--json-lines --diff` is a usage error.
- [ ] **Step 2: Run; they fail.**
- [ ] **Step 3: Implement.** `--json-lines` joins the `--diff/--check/--json` group. Jobs are submitted to the pool and printed with `as_completed`, `flush=True`, from the main thread. Missing paths become error results instead of exit 2. Errors and warnings never print to stdout. Exit 0 unless a usage or configuration error stops the run.
- [ ] **Step 4: Run; pass.**
- [ ] **Step 5: Commit** `--json-lines: one flushed line per file as it finishes, then a summary line`

### Task 4: `--doctor --json` and `--check-endpoint --json` with `--key-stdin`

**Files:** Create `prosefix/config.py`; modify `prosefix/cli.py`, `prosefix/tools.py`. Test `tests/test_config.py`.

**Interfaces:**
- `tools.ADDS = {"vale": "variety, guide, ambiguous, numbers", "languagetool": "mechanical, adjudicated", "typos": "typos"}` (strings from the contract).
- `tools.version(path: str) -> str | None`: runs `path --version` (10 s timeout) and returns the first `\d+(\.\d+)+`.
- `config.doctor(llm: str, url, model, timeout) -> dict` (contract shape; `config_file` and `settings_file` are null when there is none).
- `config.endpoint_from_flags(llm, url, model, key, timeout, thinking_switch=False) -> Endpoint | None`: with `url`, an `Endpoint` built from the flags alone (model discovered from `/models` when missing; `ConfigError` when none); otherwise `resolve_endpoint`.
- Saved key (contract, commit adfa213): with `url` and no `key`, `endpoint_from_flags` uses the `api_key` from prosefix's own config file (`config_home()/"prosefix"/"config.toml"`, read with `adjudicate.llm.read_config`) when that file's `url` equals `url` (both with a trailing `/` removed). A different URL, or a config that cannot be read (`ConfigError`), means no key. `--setup` writes the kept key back. Tests: the same URL keeps the key (it reaches the `Authorization` header, and `--setup` writes it again with mode 0600); a different URL sends no key.
- `config.test_endpoint(ep: Endpoint) -> dict` = `{"ok","url","model","models","latency_ms","error"}`, pinging with `adjudicate.setup.PING`.
- `config.read_key(stdin) -> str`: the first line, stripped.

- [ ] **Step 1: Tests** (fake `/models` and `/chat/completions` by monkeypatching `urllib.request.urlopen`):
  - doctor JSON has `schema 1`, three tools in order vale, languagetool, typos, each with the six keys; with `PATH=/nonexistent` every tool has `found false, version null, path null` and its `fix`.
  - doctor with a config naming an unset `api_key_env` → `endpoint.found false`, `error` names the variable.
  - check-endpoint JSON ok → exit 0, `models` listed, `latency_ms` an int; chat failing → `ok false`, `error` set, exit 1; no endpoint → `ok false`, exit 1.
  - `--key-stdin`: the key reaches the `Authorization` header and appears nowhere in stdout or stderr.
- [ ] **Step 2: Run; they fail.**
- [ ] **Step 3: Implement**, then wire `--doctor --json`, `--check-endpoint --json` and `--key-stdin` (valid only with `--check-endpoint` or `--setup`) in `cli._main`.
- [ ] **Step 4: Run; pass.**
- [ ] **Step 5: Commit** `--doctor --json and --check-endpoint --json; --key-stdin reads the API key from stdin`

### Task 5: Non-interactive `--setup --url … --json`

**Files:** Modify `prosefix/config.py`, `prosefix/cli.py`. Test `tests/test_config.py`.

**Interfaces:** `config.setup(url, model, key, thinking_switch, timeout) -> dict` = `{"ok","written","url","model","error"}`. It writes through `adjudicate.setup.save_config(path, values, Prompter(StringIO("y\n"), out), secret=True)`, which keeps other tables, backs up the old file and writes mode 0600.

- [ ] **Step 1: Tests.**
  - passing test → file written, `stat.S_IMODE == 0o600`, `[llm]` has `url`, `model`, `api_key` from stdin; `written` is the path; exit 0.
  - failing test → nothing written, `ok false`, exit 1.
  - existing config with an unset `api_key_env` → setup succeeds and the new table has no `api_key_env`.
  - `--setup --json` without `--url`, and `--setup --url` without `--json`, are usage errors (exit 2).
- [ ] **Step 2: Run; they fail.**
- [ ] **Step 3: Implement.** The URL is trimmed of a trailing `/` and `/chat/completions`. `thinking_switch = true` is written only with `--thinking-switch`.
- [ ] **Step 4: Run; pass.**
- [ ] **Step 5: Commit** `--setup --url … --json: tests the endpoint, then writes the config with mode 0600`

### Task 6: stylefix 0.9

- [ ] Pin `stylefix>=0.9,<0.10`; `uv lock`; full suite passes; commit `Require stylefix 0.9 (logical punctuation at closing quotes)`.

### Task 7: Questions in JSON (after stream 1 merges `answerable-review-items`)

**Files:** Modify `prosefix/engine.py`, `prosefix/jsonout.py`. Test `tests/test_cli.py`.

**Interfaces:** In `process`, a review item with `start is not None` gets `start/end += len(head)`, so `FileResult.review` offsets are code points into `output`. `file_entry` emits `start`, `end` (UTF-16 into `output`), `options`, `suggestion`, `confidence`, `reason`, `key` for items with `options`, and none of them for other items.

- [ ] **Test** `test_json_question_offsets_point_into_output`: a note with front matter and an emoji before an ambiguous word; `output` encoded UTF-16 sliced at `start:end` equals the word; `key` is 24 hex characters; a second `--json` run on `output` gives `unchanged` and the same keys.
- [ ] Stream 1 added no new proofix option: `Options.replay_cache` already asks without an endpoint, in stylefix and proofix alike. `--json` and `--json-lines` pass `replay=True` to `engine.process` whatever `--llm` is, so the plain run and the `--llm cached` run ask the same questions. Test: with no model, `--json` and `--json --llm cached` report the same question keys.
- [ ] A change made from a user's answer comes back from the libraries as `decided_by: "cache"` with `reason == "your answer"`. `engine.process` relabels it `decided_by: "user"` after composing, so `--json`, `--changes` and `--report` all say so. Test through a user entry put with `Cache.put_user`.
- [ ] Pins: `adjudicate>=0.3.4,<0.4`, `stylefix>=0.10,<0.11`, `proofix>=0.8,<0.9`; `uv lock`.
- [ ] Commit.

### Task 8: `--decide`

**Files:** Modify `prosefix/settings.py` (extract `cache_path(project: Project) -> Path`, used by `resolve`), `prosefix/cli.py`. Test `tests/test_cli.py`.

- [ ] **Tests:** three decisions (an option, `"KEEP"`, `{"text": …}`) across a project and a loose note → `{"written": 3, "caches": [project cache, user cache]}`, exit 0; entries have `decided_by == "user"`. Malformed input (not JSON, no `decisions`, a decision without `key`, a bad `choice`) → `{"error": …}`, exit 2, nothing written. Round trip: `--json` → `--decide` the question's key → `--json --llm cached` applies the answer and no longer asks.
- [ ] **Implement:** validate everything first, then `Cache.put_user(key, choice, word)` per decision and save each cache once. A decision may carry optional `word` (string) and `options` (list of strings); the entry also gets `options`, `path` (the resolved note path) and `pending: true`.
- [ ] **Carry-over** (contract: "an answer in one batch can change the sentence of another question"). `engine.process` gains `path: Path | None = None` (the note's resolved lookup path; the CLI passes it). `SharedCache.get` records every key it is asked for. After a full result, a pending user entry for this path is cleared (`pending` removed) when its key was looked up. One whose key was not looked up is carried over to the single open question in the result with the same `word` and `options` and no user entry: `put_user(new_key, choice, word)` with the same `options` and `path`, and the old entry's `pending` removed. If anything was carried over, `process` runs again on the same text; it stops when nothing is carried over. No match, or more than one, leaves the answer pending and the question open. An answer without `word` and `options` is never carried over.
- [ ] **Carry-over test:** two questions in one sentence (one from stylefix, one from proofix, so that answering the first changes the second's key), both answered in one `--decide` batch with `word` and `options`; the `--json --llm cached` run applies both and reports neither. A second test: an answered question whose word appears in another open question elsewhere in the note is not carried over to it.
- [ ] Commit.

### Task 9: `explain`, pins, docs, version

- [ ] Pins: `adjudicate>=0.3.5,<0.4`, `stylefix>=0.10.1,<0.11`, `proofix>=0.8.2,<0.9`; `uv lock`; commit `uv.lock` with them.
- [ ] `explain` (contract 387a832): `ReviewItem.explain` passes through on question objects, right after `reason`, when it is non-empty. Test: a real question carries a non-empty `explain` (skip without the tools), and a unit test in `jsonout` with an item whose `explain` is empty leaves the field out.
- [ ] `--check-endpoint --json` gains `model_info`: a list of `{"id", "created"}` from the same `/models` response that gives `models` (one request; `models` unchanged). `created` is unix seconds: the entry's `created` number, or its `created_at` ISO timestamp converted, else null. Ids containing `*` are left out, as in `models`. Tests with a fake `/models` body for each shape.
- [ ] `--doctor --json` `fix` strings use Homebrew's full path when it is found (`shutil.which("brew")`, else `/opt/homebrew/bin/brew` or `/usr/local/bin/brew` if executable), for example `/opt/homebrew/bin/brew install vale`; bare `brew` otherwise. The text `--doctor` and the run's stderr hints keep bare `brew`. Tests for both cases.
- [ ] README's JSON section and the man page describe: `--json-lines` (file lines, summary line, error lines, exit code); `input_sha256`; question fields (`start`, `end` as UTF-16 offsets into `output`, `options`, `suggestion`, `confidence`, `reason`, `explain`, `key`) and that other review items have none of them; change offsets into the input; settled `output` (prosefix runs again on its output, in every mode, and review items come from that run); `decided_by: "user"`; `--decide` input and output, `word`/`options` and the carry-over; `--doctor --json`, `--check-endpoint --json`, `--setup --url … --json`, `--key-stdin`, `--thinking-switch`, the saved key, timeout and thinking switch for the same URL, mode 0600.
- [ ] Behaviour changes to state: without a model, a run with a cache asks instead of applying a rule's default (capitalised swaps, serial commas, numerals, abbreviations, quote punctuation); `--llm none` and `--no-cache` apply the defaults. Known limits: a proofix compound answer applies to every occurrence of that form; an answer whose edit loses to an overlapping stylefix edit is dropped without notice; an answer without `word` and `options` is not carried over.
- [ ] Version 0.3.0 in `pyproject.toml`, `prosefix/__init__.py` and the man page `.TH`; full suite; commit.

### Task 10: Concurrent cache writers keep each other's answers (requested by the plugin session)

`Cache.save` (adjudicate) and `CommaCache.save` (proofix) rewrite the whole file, so two processes saving at once (a `--decide` and a re-run sharing a cache) lose the first writer's entries, user answers included. Within one prosefix run, `-j` workers already share one cache object (`engine.caches_for`), so the risk is between processes.

**adjudicate** (branch `cache-merge-save`, after `answerable-review-items`; patch bump to 0.3.4):
- `Cache.save`: take `fcntl.flock(LOCK_EX)` on `<path>.lock`; re-read the file; merge: entries on disk updated with this object's entries, except that a disk entry with `decided_by: "user"` is never replaced by a non-user entry; write a temp file beside it and `os.replace`; set `self.data` to the merged result.
- Test: two processes (`multiprocessing`, spawn) each load the same empty cache, add a different key, and save at the same moment (a barrier); both keys survive. A model entry saved over a user entry on disk leaves the user entry.

**proofix** `CommaCache.save`: the same, after proofix's `answerable-review-items` merge. Comma entries have no user answers, so only the lock, re-read, merge and replace apply.

**prosefix:** pin `adjudicate>=0.3.4`; `SharedCache.flush` still writes once per run through `Cache.save`.

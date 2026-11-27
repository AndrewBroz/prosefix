# prosefix plugin contract

Date: 2026-11-27. This contract supports [the plugin design](2026-11-27-obsidian-plugin-design.md).

Three streams of work build against this file at the same time:

- adjudicate, stylefix and proofix (stream 1);
- prosefix (stream 2);
- the Obsidian plugin (stream 3).

A change to anything here must be agreed in this file first.

The prosefix release that ships all of this is **0.3.0**. The plugin requires `prosefix >= 0.3.0` and reads the version from `prosefix --version`.

## 1. Library interface (stream 1 produces, stream 2 consumes)

`adjudicate.changes.ReviewItem` gains optional fields. Their defaults keep every existing caller working.

```python
@dataclass(frozen=True)
class ReviewItem:
    line: int
    kind: str                          # undecided | rejected | alert | note
    message: str
    check: str = ""
    pass_: str = ""
    start: int | None = None           # 0-based code-point offset into the text the pass was given
    end: int | None = None             # exclusive
    options: tuple[str, ...] = ()      # candidate replacements; KEEP is implied, never listed
    suggestion: str | None = None      # the model's pick, even when too unsure to apply; "KEEP" allowed; None = no pick
    confidence: float | None = None
    reason: str = ""
    key: str = ""                      # Cache.key(scope, item), exactly
    explain: str = ""                  # plain-prose rule for a person: the distinction in the target variety
```

- stylefix and proofix fill these fields for every `undecided` item.
- `start` and `end` are offsets into the text the pass was given:
  - for stylefix, the body it received;
  - for proofix, its input text.
  When a pass made no changes, as in prosefix's settling run, its intermediate texts equal its input, so these offsets are exact.

**`explain`** (added 2026-11-27, Andrew). The question card shows `explain`. The people answering are mostly not editors, and they are often writing in a variety that isn't their own. So `explain` must:

- be one or two short sentences of plain prose about the distinction in the target variety, naming the variety: "In British English, …". A style rule names the style instead: "Chicago style …".
- include a tiny example where that helps.
- contain no KEEP, no section numbers and no instructions to a model.

`adjudicate.Item` gains `explain: str = ""`. Each detector writes the human sentence once. The model's `rule` is `explain` followed by any guidance meant only for the model, so the rule exists in one place. A LanguageTool question uses LanguageTool's own message, cleaned up where needed. Every question kind gets an `explain`: sense-split words, variety spellings, serial comma, numerals, logical punctuation, abbreviations, doubled words, held typos, compounds and LanguageTool matches.

`adjudicate.core.Cache` additions:

- `Cache.put_user(key: str, choice: str, word: str = "", context: str = "") -> None`. It stores `{"choice": choice, "decided_by": "user", "confidence": 1.0, "reason": "your answer", ...}`.
- In `adjudicate()`, a cache hit with `decided_by == "user"` is accepted even when `choice` is not among the item's options. That covers free text and `"KEEP"`. Such a hit gives `Decision(confidence=1.0, cached=True)`.
- A model decision never overwrites a user entry.
- A model decision is cached even when its confidence is too low to apply, so that a cached re-run can report it as `suggestion`. Today this already happens whenever `choice` is not None.

proofix gains an option that sends LanguageTool matches with several suggestions through `adjudicate()` even when there is no endpoint, as `--llm cached` does today. Without an endpoint and with no cache hit, such a match becomes an `undecided` item with `suggestion=None`. stream 1 names the option in its report, and prosefix sets it for `--json` and `--json-lines`.

## 2. CLI and JSON (stream 2 produces, stream 3 consumes)

All offsets are UTF-16 code units. Paths are absolute when the plugin passes absolute paths.

### `prosefix --json-lines [options] PATH...`

It writes nothing to the notes. It prints one JSON object per line, flushed as each file finishes, in any order. After all files, it prints one summary line.

```json
{"type":"file","path":"/v/Drafts/essay.md","status":"changed","reason":"","input_sha256":"9f2c…",
 "settings":{"target":"uk","style":"oxford","only":["style","proof"],"skip":[],"target_source":"detected","detected":{"uk":6,"us":0}},
 "changes":[{"id":"s1","pass":"stylefix","check":"Spelling.Variant","start":10,"end":16,"line":3,"before":"color","after":"colour","reason":"…","decided_by":"rule","confidence":1.0,"depends_on":[]}],
 "review":[
   {"pass":"stylefix","line":12,"kind":"undecided","check":"ambiguous","message":"licence or license?",
    "start":118,"end":125,"options":["licence","license"],"suggestion":"licence","confidence":0.62,
    "reason":"noun sense","key":"3b9e0c1d2a4f5e6a7b8c9d0e",
    "explain":"In British English, \u2018licence\u2019 is the noun (a driving licence) and \u2018license\u2019 is the verb (licensed to sell)."},
   {"pass":"proofix","line":20,"kind":"alert","check":"PASSIVE_VOICE","message":"…"}],
 "output":"…full settled text…"}
{"type":"summary","schema":1,"prosefix":"0.3.0","endpoint":{"url":"…","model":"…","source":"…"},
 "skipped":[{"what":"vale","why":"not installed","fix":"brew install vale"}]}
```

- `status` is one of `changed`, `unchanged`, `skipped` or `error`. For `error`, only `path`, `status`, `reason` and `settings` are present.
- `changes` have offsets into the input, as in schema 1. They are the composed changes from input to `output`.
- `review` items with `options` are questions. Their `start` and `end` are offsets into **`output`**, and `key` is what `--decide` takes. Other review items have no `start`, `end`, `options` or `key`.
- **`output` is settled.** A second run on `output`, with the same settings and cache, reports `status: "unchanged"` and the same questions with the same keys.
- `--json` (schema 1) gains the same additions: `input_sha256` per file, the question fields, and settled `output`.
- `-` with `--stdin-filename PATH` works as today: one file line, then the summary.

### `prosefix --decide`

It reads stdin:

```json
{"decisions":[
  {"path":"/v/Drafts/essay.md","key":"3b9e0c1d2a4f5e6a7b8c9d0e","choice":"licence",
   "word":"licence","options":["licence","license"]},
  {"path":"/v/Drafts/essay.md","key":"…","choice":"KEEP"},
  {"path":"/v/notes.md","key":"…","choice":{"text":"licensed"}}]}
```

`word` (the text at the question's `start`:`end` in `output`) and `options` are optional. The plugin always copies them from the question. prosefix stores them with the answer and the note's path. An answer in one batch can change the sentence of another question in the same note, and so that question's key. After the cached re-run, prosefix carries an unused answer over to an open question in the same note with the same `word` and `options`, and runs again until nothing changes.

It writes each decision into the cache that `path` resolves to: the project cache from the settings file, or the user cache. On success it prints `{"written":3,"caches":["/v/.prosefix/cache.json"]}` and exits 0. Malformed input prints `{"error":"…"}` and exits 2.

After `--decide`, the plugin runs `prosefix --json-lines --llm cached PATH`. That run applies the answers and reports the remaining questions.

### `prosefix --doctor --json`

```json
{"schema":1,"prosefix":"0.3.0","python":"3.12.7",
 "tools":[
   {"name":"vale","found":true,"version":"3.9.1","path":"/opt/homebrew/bin/vale","adds":"variety, guide, ambiguous, numbers","fix":"brew install vale"},
   {"name":"languagetool","found":false,"version":null,"path":null,"adds":"mechanical, adjudicated","fix":"brew install languagetool"},
   {"name":"typos","found":true,"version":"1.26.0","path":"/opt/homebrew/bin/typos","adds":"typos","fix":"brew install typos-cli"}],
 "endpoint":{"found":true,"url":"…","model":"…","source":"~/.config/prosefix/config.toml","error":null},
 "config_file":"/Users/x/.config/prosefix/config.toml",
 "settings_file":null}
```

`endpoint.error` is a message such as an `api_key_env` naming an unset variable. In that case `found` is false. The `fix` strings are Homebrew commands, because v1 supports macOS only. When Homebrew is found, they use its full path (`/opt/homebrew/bin/brew install vale`), because a fresh install on Apple silicon isn't on Terminal's PATH yet.

### `prosefix --check-endpoint --json [--url URL] [--model NAME] [--key-stdin]`

```json
{"ok":true,"url":"…","model":"…","models":["a","b"],
 "model_info":[{"id":"a","created":1795000000},{"id":"b","created":null}],"latency_ms":412,"error":null}
```

`model_info.created` is in Unix seconds, from the endpoint's `/models` (`created`, `created_at`, or Ollama's `modified_at`), or null. The plugin lists models newest first.

With `--key-stdin`, the first line of stdin is the API key. It is never echoed and never written. The command exits 0 when `ok` is true and 1 otherwise.

### `prosefix --setup --url URL [--model NAME] [--key-stdin] [--thinking-switch] --json`

It is non-interactive. It tests the endpoint, then, only if the test passes, writes prosefix's config file (`$XDG_CONFIG_HOME/prosefix/config.toml`, default `~/.config/prosefix/config.toml`) with mode 0600. A key from stdin goes into the file as `api_key`.

Without `--key-stdin`, if `--url` equals the `url` already in prosefix's config file, the existing `api_key` is kept. The same holds for `--check-endpoint --url U` without a key, which uses the saved key for that URL. This exception to the rule that a layer naming a `url` drops the key of the layers below it lets the plugin change model in one click. A different `--url` without `--key-stdin` means no key.

```json
{"ok":true,"written":"/Users/x/.config/prosefix/config.toml","url":"…","model":"…","error":null}
```

## 3. Exit codes

These are unchanged from today: 0 is success, 1 is `--check` finding changes (and `--check-endpoint` failing), and 2 is a usage or configuration error. With `--json-lines`, a failure on one file is reported in that file's line and doesn't change the exit code.

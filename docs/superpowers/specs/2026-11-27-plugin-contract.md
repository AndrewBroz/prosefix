# prosefix plugin contract

Date: 2026-11-27. This contract supports [the plugin design](2026-11-27-obsidian-plugin-design.md).

Three streams of work build against this file at the same time:

- adjudicate, stylefix and proofix (stream 1);
- prosefix (stream 2);
- the Obsidian plugin (stream 3).

A change to anything here must be agreed in this file first.

The prosefix release that ships all of this is **0.3.0**. The plugin requires `prosefix >= 0.3.0` and reads the version from `prosefix --version`.

**0.3.1** (2026-11-27) fixes what the plugin's pass with the real CLI found. It changes the following, each marked "0.3.1" below:

- `--llm none` applies the user's answers and asks the same questions as `--llm cached`.
- A note whose variety is unclear keeps its outer quote marks and the order of its dates, as it already kept its variety spellings. An answer that tips a British note to unclear no longer turns its single quotes double.
- A question's `message` is a plain question for a person.
- A model failure is reported once, in the summary's `endpoint.error`.
- The saved-key rule covers whichever config file gave the endpoint, adjudicate's included.
- `--decide` decisions may carry the question's `start` and `end`.

**0.3.3** (2026-11-28) stops reporting changes that edit nothing, marked "0.3.3" below. Before, a comma put in by one run and taken out by the next was listed as an insertion and an empty change superseding it.

**0.4.0** (2026-11-28) lets `--decide` keep a change the user undid and forget earlier decisions, marked "0.4.0" below. It supports [revision sessions](../../../../obsidian-prosefix/docs/superpowers/specs/2026-11-28-revision-sessions.md): a change the user undid stays undone, and undoing a run forgets the decisions made in it.

**0.5.0** (2026-11-28) adds `prosefix --settings --json` and the `guide` and `style_source` settings. It also adds voice and named conventions, and it changes how settings files combine. Each is marked "0.5.0" below.

**0.6.0** (2026-11-29) adds the `quote_marks` convention and its `--quote-marks` flag. The plugin's Straight quotes setting passes `--quote-marks straight`.

**0.7.0** (2026-11-29) renames `quote_marks` to `characters` (`typographic`, `keyboard`), and `keyboard` writes dashes as typed too. The old name and flag still work. The plugin's Keyboard characters setting passes `--characters keyboard`. It also adds the `uk_spelling` convention (`ise`, `oxford`).

**0.8.0** (2026-11-29) lets the style guide pick UK spelling when `uk_spelling` is unset: Oxford spelling for the Oxford guide, -ise for the rest. The plugin's UK spelling override gains "The style guide's rule". Alerts that cover particular words get `start` and `end`.

**0.8.1** (2026-12-02) treats SIGTERM, which the plugin sends to cancel a run, as Ctrl-C: the LanguageTool server is stopped, decisions are saved, and prosefix exits 130. The server also stops by itself if prosefix is killed outright.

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
 "settings":{"target":"uk","style":null,"only":["style","proof"],"skip":[],"target_source":"detected","guide":"oxford","style_source":"default","voice":"own","voice_source":"front matter","conventions":{"serial_comma":"always"},"detected":{"uk":6,"us":0}},
 "changes":[{"id":"s1","pass":"stylefix","check":"Spelling.Variant","start":10,"end":16,"line":3,"before":"color","after":"colour","reason":"…","decided_by":"rule","confidence":1.0,"depends_on":[]}],
 "review":[
   {"pass":"stylefix","line":12,"kind":"undecided","check":"ambiguous","message":"Keep 'license', or change it to 'licence'?",
    "start":118,"end":125,"options":["licence","license"],"suggestion":"licence","confidence":0.62,
    "reason":"noun sense","key":"3b9e0c1d2a4f5e6a7b8c9d0e",
    "explain":"In British English, \u2018licence\u2019 is the noun (a driving licence) and \u2018license\u2019 is the verb (licensed to sell)."},
   {"pass":"proofix","line":20,"kind":"alert","check":"PASSIVE_VOICE","message":"…"}],
 "output":"…full settled text…"}
{"type":"summary","schema":1,"prosefix":"0.3.0","endpoint":{"url":"…","model":"…","source":"…","error":null},
 "skipped":[{"what":"vale","why":"not installed","fix":"brew install vale"}]}
```

- `settings.skip` lists the tiers skipped, from flags, the project file and front matter. The tier `capitals` (prosefix 0.4.0, proofix 0.9.0) fixes capital letters and is on by default. The plugin's "Fix capital letters" setting, when off, passes `--skip capitals`. Its changes and questions carry `check: "capitals"`.
- `settings.voice` and `settings.voice_source` (0.5.0) are always present. `voice` is `plain` or `own`. `voice_source` is `flag`, `front matter`, `project` or `default`. `settings.conventions` (0.5.0) is present only when a named convention is set. It maps each convention that is set to its value: `serial_comma` (`always` or `never`), `quote_punctuation` (`inside` or `logical`), `numbers` (`words` or `numerals`) and, from 0.7.0, `characters` (`typographic` or `keyboard`) and `uk_spelling` (`ise` or `oxford`). The 0.6.0 name `quote_marks` is reported as `characters`. See "Voice and conventions" below.
- `status` is one of `changed`, `unchanged`, `skipped` or `error`. For `error`, only `path`, `status`, `reason` and `settings` are present.
- `changes` have offsets into the input, as in schema 1. They are the composed changes from input to `output`.
- A change that lists `depends_on` supersedes the changes it names; those are listed but not applied. The changes no other change supersedes, applied to the input, give `output`.
- **No empty changes** (0.3.3). No change has `before` equal to `after`. When later runs undo a change (a comma put in, then taken out), the empty change that would supersede it isn't listed, and neither is the change it undid.
- `review` items with `options` are questions, and `key` is what `--decide` takes. Other review items have no `options` or `key`. A review item's `start` and `end` are offsets into **`output`**. Questions have them when they can be placed. From 0.8.0 an alert has them too when it covers particular words, such as a misspelt word: the plugin marks those words and offers Add to dictionary.
- **`output` is settled.** A second run on `output`, with the same settings and cache, reports `status: "unchanged"` and the same questions with the same keys.
- `--json` (schema 1) gains the same additions: `input_sha256` per file, the question fields, and settled `output`.
- `-` with `--stdin-filename PATH` works as today: one file line, then the summary.
- **Question `message`** (0.3.1). A question's `message` is a plain question for a person, built from the word and the options: `Keep 'monday', or change it to 'Monday', 'Mondays', 'money' or 'today'?`. An option equal to the word isn't repeated, so options `licence` and `license` on "license" read `Keep 'license', or change it to 'licence'?`.
- **Question `reason`** (0.3.1). It is the model's reason when the model answered. Otherwise it says in a few words why no model did: `no model configured` (also under `--llm cached` and `--llm none`) or `model error`. It never holds an error's details.
- **`endpoint.error` in the summary** (0.3.1). `endpoint` is `{"url":…,"model":…,"source":…,"error":…}`, or null when no model is used. `error` is null, or the first model failure of the run, once, such as `custom returned HTTP 500: Cannot connect to host dgx-vllm:8000`. Questions the model could not answer then have `reason: "model error"`.
- **`--llm none`** (0.3.1). It applies the user's answers from the cache and asks the same questions as `--llm cached`, so the two give the same `output` and questions. It never contacts a model and ignores the model's cached answers. `--no-cache` is the run that reads no answers: it applies the rules' defaults and lists the rest as plain review items.

### `prosefix --decide`

It reads stdin:

```json
{"decisions":[
  {"path":"/v/Drafts/essay.md","key":"3b9e0c1d2a4f5e6a7b8c9d0e","choice":"licence",
   "word":"license","options":["licence","license"],"start":118,"end":125},
  {"path":"/v/Drafts/essay.md","key":"…","choice":"KEEP"},
  {"path":"/v/notes.md","key":"…","choice":{"text":"licensed"}}]}
```

`word` (the text at the question's `start`:`end` in `output`), `options`, `start` and `end` are optional. The plugin always copies them from the question. `start` and `end` (0.3.1) are the question's UTF-16 offsets into the `output` it came from, which is the note's text when the answer is recorded.

An answer settles any other question on the same place in the note (0.3.1). After answering "license" over "licence", the user isn't asked whether "license" should be "licence". prosefix finds that place from `start` and `end`. Without them, it only settles a question on the word an answer put in, with the same options. prosefix stores them with the answer and the note's path. An answer in one batch can change the sentence of another question in the same note, and so that question's key. In the cached re-run right after `--decide`, prosefix carries an unused answer over to the one open question in the same note with the same `word` and `options`, and runs again, at most three times. An answer gets that one chance: if it still can't be placed, its question is asked again.

**Keeps** (0.4.0). A decision can keep a change's text instead of answering a question:

```json
{"path":"/v/Drafts/essay.md","keep":{"check":"Spelling.Variant","before":"color","after":"colour","start":10,"end":15}}
```

`check`, `before` and `after` are copied from the change. `start` and `end` are the UTF-16 span of `before` in the note's text now, after the plugin undid the change. prosefix reads the note to check that `before` is there; if it isn't, the batch is refused, as malformed input is. It stores the keep with the note's path and the text around the place. From then on, every run on the note finds that place. It is found by its offsets, or by the text around it if the note has changed elsewhere. A change with the same `check`, `before` and `after` at exactly that place isn't made, and no change is reported there. The keep covers that place in that note only. If the text at the place changes, the keep no longer applies.

**Forgetting** (0.4.0). `{"path":"/v/Drafts/essay.md","forget":"<key>"}` removes the decision stored under `key`, an answer or a keep, from the cache `path` resolves to. Forgetting a key that isn't there does nothing. Forgetting doesn't change the note: the plugin restores the text itself.

It writes each decision into the cache that `path` resolves to: the project cache from the settings file, or the user cache. On success it prints `{"written":3,"forgotten":0,"keys":["3b9e…","…","…"],"caches":["/v/.prosefix/cache.json"]}` and exits 0. `keys` (0.4.0) has one key per decision, in the order given: the question's key for an answer, the keep's own key for a keep, and the forgotten key for a forget. A keep's key is the same whenever the same keep is sent again. `written` counts answers and keeps; `forgotten` counts the entries removed. Malformed input prints `{"error":"…"}` and exits 2.

After `--decide`, the plugin runs `prosefix --json-lines --llm cached PATH`. That run applies the answers and reports the remaining questions.

### `prosefix --settings --json PATH...` (0.5.0)

It resolves each file's settings, as a run would, and runs no passes. It takes the same paths and flags as a run: directories are walked, excludes apply, and `--target`, `--style`, `--only` and `--skip` count. It looks for no model and starts no LanguageTool, so it is quick on a folder. It prints one document:

```json
{"schema":1,"prosefix":"0.5.0","files":[
  {"path":"/v/Drafts/essay.md","status":"ok","reason":null,
   "settings":{"target":"uk","style":null,"only":["style","proof"],"skip":[],"target_source":"detected","guide":"oxford","style_source":"default","voice":"own","voice_source":"front matter","conventions":{"serial_comma":"always"},"detected":{"uk":6,"us":0}}},
  {"path":"/v/notes.md","status":"skipped","reason":"prosefix: off","settings":{…}},
  {"path":"/v/gone.md","status":"error","reason":"no such file","settings":{…}}]}
```

`status` is `ok`, `skipped` (front matter `prosefix: off`) or `error`; an error's `settings` are the defaults. It exits 0. `settings` is the object a run reports. Its `guide` and `style_source` fields are new in 0.5.0, in every run's `settings` too (`voice`, `voice_source` and `conventions` are described under "Voice and conventions"):

- `guide`: the style guide the passes use, which is `style` when it is set, else the target's default (`chicago` for us, `oxford` for uk). `style` stays the value as set, null when automatic.
- `style_source`: where `style` came from: `flag`, `front matter`, `project` or `default`.

So the plugin can label an automatic guide "Automatic (Oxford)" before a run, and again when the target changes.

### Voice and conventions (0.5.0)

A note's `voice` says what kind of writing it is. Under `plain`, the default, prosefix applies the model's confident picks in matters of taste. Under `own`, it keeps the author's text and offers those picks as questions, each with prosefix's pick as the `suggestion`. The matters of taste are the serial comma, a comma or full stop at a closing quote, numbers spelled out, compound forms and optional commas.

A named convention fixes one of those matters for the note, under either voice. It is never offered as a question; only its exceptions are left to the model. A convention overrides the style guide's rule for that matter.

| Setting | Values | Flag |
|---|---|---|
| `voice` | `plain` (default), `own` | `--voice` |
| `serial_comma` | `always`, `never` | `--serial-comma` |
| `quote_punctuation` | `inside`, `logical` | `--quote-punctuation` |
| `numbers` | `words`, `numerals` | `--numbers` |
| `characters` | `typographic`, `keyboard` | `--characters` |
| `uk_spelling` | `ise`, `oxford` | `--uk-spelling` |

Each is a key in front matter (`prosefix: {voice: own, serial_comma: always}`) and in a settings file. A flag beats front matter, which beats a settings file, as for `target`. `prosefix --settings` reports them: its text line ends with `voice own (front matter)` and each convention set, such as `serial_comma always`; `--settings --json` gives the `settings` object above.

An offered question has the same shape as any question, with `options`, `suggestion`, `key` and the rest, and `--decide` answers it as it does any other. Under `own`, each comma the comma tier would add as optional, and each comma of the author's it would remove, is its own question with `check: "commas"`. A comma the model marks required is applied. A question's `start` and `end` cover the words around that comma. An answer, or a keep, works as it does for any question. A keep survives a later run under either voice. Two kinds of answer apply only under `own`:

- An answer to a comma question. Under `plain`, proofix's comma tier applies the model's edits and doesn't look for these answers.
- An answer to a question about moving a comma or full stop inside a closing quote. Under `plain`, stylefix moves the mark inside whatever the answer was.

An answer to a comma question also needs the comma tier's results, so it doesn't apply under `--llm none`. The comma tier caches its `own` results apart from its `plain` ones. After a note switches to `own`, the tier asks the model again about each sentence where a comma question can arise. Under `--llm cached` right after the switch, it offers no comma questions until a run with a model.

The four flags go to prosefix as options of a run and of `--settings`. They are not options of `--decide`.

### Settings files layer (0.5.0)

Before 0.5.0, the nearest settings file replaced all the others. Now every settings file from the note's folder up to the topmost applies, and the nearest wins key by key. A value is replaced, not merged, and lists are replaced too: a folder's `skip` replaces the vault's.

- Each folder holds at most one settings file, found as before: `prosefix.toml`, then `.prosefix.toml`, then `pyproject.toml`'s `[tool.prosefix]`.
- The topmost file is the project. Its folder holds the cache, so notes in a nested project now use the topmost file's cache. A per-subfolder `.prosefix/cache.json` is no longer used. `--decide` writes to the cache that its `path` resolves to under the same rule.
- Only the topmost file may set `cache`. Another file that sets it is a settings error.
- A folder file's `exclude` and `accept_file` are relative to that file's own folder.
- The walk stops at a boundary, which it includes. The boundary is the nearest repository root at or above the note's folder: a folder holding `.git` (a file or a directory) or `.hg`. When there is none, it is the nearest folder holding `.obsidian`. When there is neither, it is the filesystem root. So a vault inside a repository, such as Quartz's `content/`, takes the repository's settings file, and a settings file above a plain vault doesn't apply.
- Every settings file between the note and the boundary is now read. A malformed file in a parent folder, or an older file there with a key this version doesn't know, is now an error for the notes below it.
- A value from any settings file has source `project`.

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

`model_info.created` is in Unix seconds, from the endpoint's `/models` (`created`, or `created_at` as an ISO time), or null. The plugin lists models newest first.

With `--key-stdin`, the first line of stdin is the API key. It is never echoed and never written. The command exits 0 when `ok` is true and 1 otherwise.

### `prosefix --setup --url URL [--model NAME] [--key-stdin] [--thinking-switch] --json`

It is non-interactive. It tests the endpoint, then, only if the test passes, writes prosefix's config file (`$XDG_CONFIG_HOME/prosefix/config.toml`, default `~/.config/prosefix/config.toml`) with mode 0600. A key from stdin goes into the file as `api_key`.

Without `--key-stdin`, if `--url` equals the `url` of the configured endpoint, its key is kept. The configured endpoint is the one prosefix would use without flags: from prosefix's config file, adjudicate's (`~/.config/adjudicate/config.toml`) or the `PROSEFIX_LLM_*` and `ADJUDICATE_LLM_*` variables, layered as for any run (0.3.1; 0.3.0 read prosefix's file only). A key given as `api_key_env`, or by `PROSEFIX_LLM_KEY` or `ADJUDICATE_LLM_KEY`, is written as `api_key_env` naming the variable, never as its value. The same holds for `--check-endpoint --url U` without a key, which uses the saved key for that URL. This exception to the rule that a layer naming a `url` drops the key of the layers below it lets the plugin change model in one click. A different `--url` without `--key-stdin` means no key.

```json
{"ok":true,"written":"/Users/x/.config/prosefix/config.toml","url":"…","model":"…","error":null}
```

## 3. Exit codes

These are unchanged from today: 0 is success, 1 is `--check` finding changes (and `--check-endpoint` failing), and 2 is a usage or configuration error. With `--json-lines`, a failure on one file is reported in that file's line and doesn't change the exit code.

# prosefix for Obsidian: design

Date: 2026-11-27. Status: for Andrew's approval.

## Intent

prosefix fixes spelling, style, typos and punctuation in Markdown. Today it is a command-line tool. Andrew wants an Obsidian plugin so that other people can run prosefix on a note or on a folder of notes, recursively, and settle every decision in a graphical interface. Nobody should need a terminal to use it. It should be clean, intuitive and pleasant to use, and its options belong in the GUI.

The plugin is for other Obsidian users, distributed through the community plugin directory. Desktop-only is fine (Andrew).

## Goals

- Run prosefix on the current note, on any note, or on a folder and everything below it.
- After a run, show the user **only the questions**, meaning the items prosefix will not apply by itself. Changes prosefix is confident about are applied straight away (Andrew).
- A summary says how many changes were applied. **"Review all"** lists every one of them (Andrew).
- **"Accept without reviewing (may contain errors)"** takes the model's suggestion for every open question. The label is exact (Andrew).
- Answers are remembered. A re-run does not ask a settled question again.
- Every run can be undone.
- The plugin checks what the machine has (prosefix, Vale, LanguageTool, typos, a model) and guides setup. A model endpoint can be set up and tested from a form.
- The plugin passes the community directory's automated scan and review.

## Non-goals

- Mobile.
- Checking as you type. prosefix runs on demand.
- Bundling, downloading or installing prosefix or its tools. The directory forbids it (see Constraints).
- A second implementation of prosefix's rules in TypeScript.
- Editing prosefix's project settings files (`prosefix.toml`). The endpoint config is the one file the plugin writes outside the vault, and prosefix writes it.

## Anti-goals

These would make the plugin a failure even if it worked.

- A write the user cannot undo.
- A change in a note the user cannot see or find again.
- The plugin and prosefix disagreeing about what a note should say. One applier, in one place.
- Needing the terminal for anything after installation.

## Constraints

- **Directory policy.** A plugin must not install or update itself or its dependencies. Client-side telemetry is banned. The README must disclose:
  - network use, naming each service and why;
  - access to files outside the vault, and why;
  - paid or account-only services.
  See the [developer policies](https://github.com/obsidianmd/obsidian-developer-docs/blob/main/en/Community%20directory/Developer%20policies.md).
- **Manifest.** `isDesktopOnly: true`, because the plugin uses `child_process` and `fs`. The id has lowercase letters and hyphens, contains no "obsidian" and does not end in "plugin". The name has no "Obsidian" or "Plugin". The description is at most 250 characters, starts with a verb and ends with a period.
- **Automated scan.** Every release is checked by `obsidianmd/eslint-plugin`, including `no-nodejs-modules` (passes when the plugin is desktop-only), `hardcoded-config-path` (use `vault.configDir`) and `platform` (use `Platform`).
- **Guidelines.**
  - Use `Vault.process` for background writes and the Editor API for the active note.
  - No `innerHTML`.
  - Sentence case in the UI, and `setHeading()` in settings.
  - No default hotkeys.
- **PATH.** Obsidian started from the macOS Dock does not see the shell's PATH, so the plugin must find prosefix anyway.
- **Platforms.** v1 supports macOS only (Andrew). prosefix is untested on Windows (it uses `signal.SIGKILL`), and its install hints are Homebrew commands. The manifest can't restrict the OS, so on Windows and Linux the plugin loads, says that only macOS is supported for now, and runs nothing. The code should still avoid assuming POSIX paths, so that Linux and Windows can be added later.

## Approaches considered

The question was who applies the user's answers to the notes.

1. **prosefix applies them; the plugin collects them.** The plugin records each answer in prosefix's decision cache, then re-runs prosefix on the note with `--llm cached`. Every edit is computed by Python.
   - For: one applier, and remembering answers comes for free.
   - Against: about a second's re-run per note.
2. **The plugin splices edits itself by offset.**
   - For: instant.
   - Against: splicing, dependent changes and case handling would exist in two languages, and remembering answers would still need a way into the cache.
3. **A long-running prosefix process** speaking JSON over stdio.
   - For: warm LanguageTool and cache, so it's fastest on repeated runs.
   - Against: the most new prosefix code, plus crash and restart handling in the plugin.

**Chosen: 1** (Andrew). Approach 3 can be added later if runs feel slow. Nothing in approach 1 rules it out.

## Decided with Andrew

- The flow: questions only, with "Review all" and the applied count, and the exact lazy-accept label.
- Layout **A: a side panel** listing the questions grouped by note. Clicking a question opens the note and highlights the words.
- Approach 1.
- Desktop-only, for distribution to others; macOS only in v1.
- Installing prosefix with one copied terminal command is acceptable.

## The design

### Division of labour

| prosefix (Python) | plugin (TypeScript) |
|---|---|
| finds and decides every change | runs prosefix, shows results, collects answers |
| records answers in its cache (`--decide`) | writes notes through Obsidian's API |
| reports positions, options and suggestions | keeps snapshots for undo |
| sets up and tests the endpoint | shows setup state and the endpoint form |

The plugin never computes an edit. It writes the `output` text that prosefix returned, after checking that the note hasn't changed since the run read it.

**`output` is settled** (my call; the builder check found approach 1 fails without it). A question's cache key hashes its sentence and the sentences on either side (`Cache.key`, `sentence_context(radius=1)`). Today stylefix builds its items on the original text and proofix on intermediate texts. So once the plugin writes `output`, any confident change near a question changes its key, and an answer stored under the old key is never found again. prosefix therefore guarantees the following for `--json` and `--json-lines`:

- Every review item's key, position and context are what a run on `output` would compute.
- A run on `output` with the same settings and cache finds no further confident changes.

The likely implementation: when `output` differs from the input, prosefix runs once more on `output`, sharing the endpoint and cache. It reports that run's questions, and the changes of both runs composed with adjudicate's `changes` module. Only questions whose context changed go back to the model. The stream 2 builder chooses the implementation; the guarantee is the contract.

### A run, step by step

1. The user starts a run on a note or a folder, from the file menu, the command palette or the ribbon.
2. A run dialog shows the options, filled from settings: variety (detect, US or UK), style guide, use the model. "Don't show this again" makes later runs start at once; settings can bring the dialog back.
3. The plugin runs `prosefix --json-lines <paths>`.
   - For the active note with unsaved edits, it runs `prosefix - --stdin-filename <path> --json-lines` with the editor's text.
   - Paths are absolute, using the vault's base path.
   - The panel shows "12 of 38 notes" as each line arrives, and Cancel kills the process.
4. For each note that prosefix changed (each file entry carries `input_sha256`, the hash of the text prosefix read):
   - the plugin saves a snapshot of the original;
   - it writes `output` with `Vault.process`, after checking that the current content still hashes to `input_sha256`;
   - if the note changed meanwhile, the plugin skips it and marks it "changed during the run, run again".
   The confident changes are now in the note. The questions are still open.
5. The panel shows the run: the applied count, Review all, Undo run, then the questions grouped by note.
6. The user answers questions.
   - The plugin sends each note's answers to `prosefix --decide`, then re-runs that note with `--llm cached` and writes the new output as in step 4.
   - Answers given in quick succession to the same note are batched (500 ms). That's my call: it hides the re-run time while answering by keyboard.
   - Questions that remain come back with fresh positions.
7. **Accept without reviewing (may contain errors)** sends the model's suggestion for every open question in the run that has one, then re-runs the affected notes. Questions with no suggestion stay open, and the panel says how many.

### The panel (layout A)

- **Header for each run:** scope ("Drafts/, 38 notes"), "✓ 1,350 changes applied", **Review all**, **Undo run**. Older runs fold up below.
- **Questions grouped by note.** Each card shows:
  - the file and line;
  - the question in plain words, from prosefix's `message`;
  - the sentence with the span highlighted;
  - **the rule, in plain words** (`explain`): the distinction in the target variety, with a tiny example. Most users are not editors and often write in a variety that isn't their own (Andrew);
  - the model's suggestion, with its reason and confidence, where there is one;
  - option buttons, the suggestion marked;
  - **Keep** and **Edit…**. Edit… is free text, stored as the user's own choice.
- **Clicking a card** opens the note, scrolls to the span and highlights it with a CodeMirror decoration.
- **Keyboard,** while the panel has focus: `1`–`9` pick an option, `K` keeps, `E` edits, `J`/`↓` next, `↑` previous. These are not global hotkeys, so the no-default-hotkeys rule holds.
- **The lazy button** sits at the foot of the list with its exact label.
- **What counts as a question** (my call). A question is a review item with options: adjudicate's `undecided` items, including LanguageTool matches with several suggestions. Under `--json`, prosefix sends those matches through adjudicate even without a model, as it already does for `--llm cached`. So they get a key, and an answer can be recorded. The remaining review items are shown under each note as **Notes**, for information:
  - alerts with no replacement;
  - other-variety spellings that could not be converted;
  - comma rewrites the model proposed and the checks rejected.
  A note can be dismissed in the panel. The user fixes it by editing the note. Making alerts and comma rewrites answerable would need a second decision store and a Keep path in passes that apply nothing today, so v1 doesn't.
- **Review all** lists every applied change grouped by note, showing before → after and the reason. It is for reading (see Undo).
- **Empty states:** "No questions, all changes applied", and "prosefix isn't set up yet" with a link to setup.

### Undo

- Before writing a note, the plugin saves its original text under `<vault.configDir>/plugins/<id>/runs/<run-id>/`. It keeps the last 10 runs. That's my call; it can become a setting.
- **Undo run** restores every note that still equals what the run wrote. For notes edited since, a modal lists them and offers to restore them anyway or skip them.
- **Undo this note**, in Review all and on each note's group, restores that note's snapshot, with the same check as Undo run.
- **No per-change revert in v1** (my call). Change ids are numbered by position within each pass, so they shift once answers change the cache. A reverted rule-based change, such as a Vale swap or a typo fix, has no cache entry, so the next re-run of that note would put it straight back. Doing this properly needs a Keep for rule-based changes, recorded in prosefix. That's a later feature, and it would also let a reverted change stay reverted.

### Setup and settings

- **Finding prosefix.** The plugin finds the executable in this order:
  1. the path set in settings;
  2. PATH plus the usual macOS install places: `/opt/homebrew/bin`, `/usr/local/bin`, `~/.local/bin`.
  It shows the version it found and checks it against the minimum this plugin needs.
- **Per-device settings** stay in `app.saveLocalStorage`, not `data.json`, so they don't sync between machines. Following the Git plugin, these are the prosefix path and extra PATH entries.
- **Status.** `prosefix --doctor --json` fills a list with ✓ or ✗ for prosefix, Vale, LanguageTool, typos and a model. Each missing item has:
  - what it adds, taken from prosefix's own `skipped` data;
  - the install command for this OS, with a Copy button;
  - Check again.
  The installation command is the single step that uses a terminal. Directory policy forbids the plugin running it, and a command with a Copy button is acceptable (Andrew). The recommended command is `brew install andrewbroz/tap/prosefix`, which installs every tool. `uv tool install prosefix` is shown as the alternative.
- **Model.** A form for the URL, the model (filled from the endpoint's model list), and an API key. **Test** runs `prosefix --check-endpoint --json`. **Save** runs prosefix's non-interactive setup, which writes prosefix's config file: `$XDG_CONFIG_HOME/prosefix/config.toml`, by default `~/.config/prosefix/config.toml`, with mode 0600. The key goes to prosefix on stdin, never on the command line.
  - **No environment-variable option** in the form (my call). Obsidian started from the Dock doesn't inherit the shell's environment. A config naming an unset `api_key_env` makes `resolve_endpoint` raise `ConfigError`, and every run would fail with exit 2.
  - An advanced setting passes extra environment variables to prosefix, following the Git plugin, for users who keep keys in the environment.
  - If an existing config already names `api_key_env` and the variable isn't visible to Obsidian, the status list says so and offers those two fixes.
- **Defaults:**
  - variety (detect, US, UK);
  - style guide;
  - use the model (auto, cached only, none);
  - show the run dialog;
  - under Advanced: skip tiers, jobs, timeout.
- **First run without prosefix:** the panel opens on setup instead of failing.

### Setup for someone with no technical background

Andrew: the user may have no technical ability. Pasting one command into Terminal is the limit. Every other step happens in the GUI, and the user is guided through it. They'll do setup once, and again now and then when a new model comes out. The plugin should not make them learn anything they don't need.

- **A guided setup in the panel**, step by step, with one thing to do on each screen. It opens on first use, and whenever something needed is missing. Each step says what to do and, in one plain sentence, why. It never asks the user to edit a file or a setting outside the plugin.
- **Homebrew first.** The plugin checks for `brew` in `/opt/homebrew/bin` and `/usr/local/bin`. If it is missing, the first step installs Homebrew:
  - the official one-line command with a Copy button;
  - "Open Terminal", which opens the Terminal app with nothing typed;
  - one sentence warning that Terminal will ask for the Mac's password and may install Apple's developer tools, and that this is normal.
- **Then one command** installs prosefix and all its tools: `brew install andrewbroz/tap/prosefix`.
- **No "Check again" in the normal path.** While a step waits on a command, the plugin checks every few seconds and moves on by itself once the command has finished. A manual "Check again" remains as a fallback.
- **The plugin finds prosefix by itself** in Homebrew's directories. The path and PATH settings live under Advanced and are never part of the guided path.
- **Choosing a model** is a choice between providers, not a form with a URL. My call on the providers:
  - **Ollama**, a free model that runs on this Mac. The plugin detects it when it's running.
  - **OpenAI**, **Anthropic** and **OpenRouter**, each needing only an API key. The step links to the page where that key is created.
  - **Other**, under Advanced, for any URL and model.
  The plugin fills in the URL and picks a sensible default model from the provider's list, then tests it and saves it. The builder must check each provider's OpenAI-compatible URL against its current documentation.
- **When a new model comes out,** "Change model" in settings shows the provider's current models in a dropdown, newest first. Changing the model is one choice and one click.
- **Plain words throughout.** "Language model", not "endpoint". "English: match the note / US / UK", not "variety". Pass, tier and check names stay out of the default UI and appear only under Advanced.
- **Errors in plain words.** Each one says what happened and the one thing to do. A traceback or exit code goes behind "Show details" and is never the message.
- **Updates.** When the plugin needs a newer prosefix, it shows `brew upgrade prosefix` with a Copy button and an automatic check, as in the steps above.

### Commands and entry points

| Entry point | What it does |
|---|---|
| "Fix current note" | runs on the active note |
| "Fix a folder…" | opens a folder picker |
| "Open panel" | shows the side panel |
| "Accept without reviewing (may contain errors)" | the lazy accept, from the command palette |
| file menu on a note or folder | "Fix with prosefix" |
| ribbon icon | opens the panel |

No default hotkeys.

### What prosefix and its libraries must add

These changes are additive. Schema 1 consumers keep working, and the plugin requires the prosefix version that ships them.

1. **Review items that can be answered** (adjudicate, stylefix, proofix, prosefix).
   - `ReviewItem` gains optional `start`, `end`, `options`, `suggestion`, `confidence`, `reason` and `key`. These are set for questions (see the panel) and absent for notes.
   - `adjudicate.Item` has `start` and `end`, but they are 1-based, end-inclusive columns within one line of that pass's own input. That input is the stylefix body without front matter, or one of proofix's intermediate texts. prosefix converts them to UTF-16 offsets into `output`. Settling (above) makes this direct, because the reported questions come from a run on `output`.
   - `key` is exactly `Cache.key(scope, item)` from the settled run, so `--decide` and `--llm cached` agree.
   - **`suggestion`** is the model's pick even when it was too unsure to apply, so "Accept without reviewing" can use it. It is null when there's no model or no pick. A run with no model at all has no suggestions, and the lazy button says so.
   - Under `--json`, LanguageTool matches with several suggestions always go through adjudicate (proofix's `asking`), so the first run and the cached re-run report the same questions with the same keys.
   - In `--json`, review positions are UTF-16 offsets into **`output`**, because that is the text the user sees once the confident changes are written. Changes keep their offsets into the input. The man page states both.
2. **`input_sha256`** on each file entry: the SHA-256 of the exact text prosefix read, so the plugin can tell whether a note changed during a run.
3. **`prosefix --decide`** reads `{"decisions":[{"path":…, "key":…, "choice":…}]}` on stdin. `choice` is an option, `"KEEP"`, or `{"text": "…"}` for Edit….
   - It writes each answer to the cache that `path` resolves to, the project cache or the user cache, with `decided_by: "user"` (a new cache field) and confidence 1.
   - A user decision is never overwritten by a model decision, and `--llm cached` applies it.
   - adjudicate's lookup today accepts a cached choice only if it is one of the item's options. It must also accept a user's free-text choice for the same key.
4. **`--json-lines`**: one file entry per line as each file finishes, then one closing line holding the endpoint and `skipped`. Same fields as `--json`.
5. **`--doctor --json`** and **`--check-endpoint --json`**: machine-readable versions of what those commands print today. `--doctor --json` includes, for each missing tool, what it adds and the install command for this OS. For v1 these are the Homebrew commands already in `tools.HINTS` and `Skipped.fix`.
6. **Non-interactive setup**: `prosefix --setup --url URL [--model NAME] [--key-stdin] [--thinking-switch]`. It tests the endpoint and writes the config only if the test passes, with a JSON result on stdout.

### Repositories and packaging

- A new repo, `AndrewBroz/obsidian-prosefix` (checked out at `~/Code/prosefix-obsidian`), set up with the obsidian-plugin-setup skill:
  - lint that matches the directory scan;
  - end-to-end tests in real Obsidian (wdio-obsidian-service);
  - a sandboxed Obsidian for debugging;
  - CI and release workflows.
- The prosefix-side work happens in adjudicate, stylefix, proofix and prosefix, with version bumps and pins updated in that order.
- **README disclosures** for the plugin:
  - it runs prosefix from outside the vault;
  - it writes prosefix's config file;
  - it may send note text to the model endpoint the user configures (LanguageTool runs locally, on 127.0.0.1);
  - a hosted model may cost money.

## Parallel work plan

Three streams can run at once. The plugin builds against the JSON contract above, using a fake prosefix script that replays fixture JSON.

- **Stream 1, answerable review items:** adjudicate → stylefix → proofix. The stylefix quote-punctuation work is running in parallel in its own session and also touches stylefix, so this stream rebases on it.
- **Stream 2, prosefix commands:** settled output, `input_sha256`, `--decide`, `--json-lines`, `--doctor --json`, `--check-endpoint --json`, non-interactive setup, review offsets into `output`. It integrates stream 1's fields when they land. Settling is the largest and riskiest piece, so it goes first.
- **Stream 3, the plugin:** scaffold, panel, run flow, undo, setup, settings, tests against fixtures. Then real end-to-end tests once streams 1 and 2 have merged.

## Left to the builder

- Wording of question text where prosefix's `message` reads badly in a card.
- Visual styling, within Obsidian's CSS variables so themes work.
- How older runs fold up in the panel.
- The exact fixture set.

## Open questions for Andrew

None. Both were answered on 2026-11-27: macOS only for v1, and a copied install command is acceptable.

# Voice: the author's choices, set once per note

Status: approved by Andrew, 2026-11-28.

## Why

Andrew's measure of success: prosefix leaves the author the fewest evaluations, and it can be set per note, so that approving changes is often trivial. A run on technical prose is usually just applied. Prose with an individual voice keeps that voice, and the tool still enforces the conventions the author wants.

His two rules for every change to what prosefix does:

1. Author choices exist in some kinds of writing. Those are given as options, not applied automatically.
2. Unambiguous categories exist. The tool handles those, with undo on review.

The case that prompted this was an essay about rhythm. proofix's comma model removed the author's grouping comma in "speak or walk, or dance or sing or play". It also added introductory commas that the author leaves out throughout. Both were applied without asking. The comma prompt already tells the model to leave optional commas alone, so a prompt can't enforce this.

## Goals

- One setting, `voice`, says what kind of writing a note is:
  - `plain`: technical or professional prose. The model's confident picks in matters of taste are applied, and the author can undo each one on review. An undo sticks: 0.4.0's keeps.
  - `own`: prose with the author's voice. In matters of taste, the author's text stands. prosefix offers its pick as a question with a suggestion. It never removes punctuation the author wrote unless the author answers yes.
- Named conventions let an author enforce what they want under either voice. For example `serial_comma = "always"`. A category with a named convention is no longer a matter of taste: it's never offered, and the model only judges its exceptions.
- Settings layer. A vault default lives in the vault's `prosefix.toml`. A folder default lives in a settings file in that folder. A note's own setting goes in its front matter. A flag beats all of them. Everything has a sensible default, so nothing has to be set.

## Non-goals

- Detecting a note's voice from its text.
- Rules that cover several places at once, such as "never curl quotes in this note". Keeps cover one place.
- Changing which questions count as questions of fact. Those still go to the model and are fixed: prosefix fixes everything it reasonably can.

## Anti-goals

- A setting the author has to set before prosefix is useful.
- An author-choice category applied silently under `voice: own`.
- `voice: own` asking more questions than it needs. Unambiguous fixes are applied without asking, and a category with a named convention is never offered as a matter of taste.

## Categories

Every change prosefix can make falls into one of three kinds.

**Unambiguous: applied under either voice, with undo on review.** Hygiene, mechanical fixes, known misspellings, doubled words from the fixed list, variety spellings when the target is set, curly quotes and dashes in the guide's style, and capitals at sentence starts.

**Questions of fact: the model decides under either voice.** Sense-dependent spellings (licence or license), whether a word is a name, held typos, doubled words outside the fixed list, and LanguageTool matches with several suggestions. A confident pick is applied; otherwise it's a question.

**Matters of taste: applied under `plain`, offered under `own`.**

| Category | Where it lives | Named convention |
|---|---|---|
| Serial comma | stylefix `serial-comma` | `serial_comma`: `always`, `never` |
| Comma or full stop at a closing quote | stylefix `punctuation` (inside: a rewrite; logical: questions) | `quote_punctuation`: `inside`, `logical` |
| Numbers spelled out | stylefix `numbers` | `numbers`: `words`, `numerals` |
| Optional commas (introductory, before a short final clause, between clauses) | proofix `commas` | none; `voice` decides |
| Compound forms (e-mail, email) | proofix `compounds` | none |

A named convention overrides the guide's own rule for that category. Unset, the guide's rule stands. The table is the builder's starting list, and it may change in review.

What a named convention does (my calls):

- **It makes the category a question of fact, under either voice.** The author has chosen the rule, so only its exceptions are left to judge. The model still decides each item, because the rules have exceptions it handles: a serial comma kept where `omit` would join two items, a numeral kept in a percentage, a unit, money or a version. A confident pick is applied; an unsure one is a question. No new rule-only path is added.
- `serial_comma`: `always` and `never` set the guide's `serial_comma` to `require` and `omit`. They switch the rule on for a guide with no opinion.
- `quote_punctuation`: `inside` and `logical` are the guide's own two values.
- `numbers`: `words` spells out numbers below the guide's threshold, or below 10 for a guide with none. `numerals` turns the rule off: numerals are left as written. Nothing turns words into numerals.

## Approaches

**A. The libraries offer instead of apply. Chosen.** stylefix and proofix each gain one option: the categories whose picks are offered rather than applied. Both already turn a low-confidence pick into a question with a suggestion, using adjudicate's withhold. "Offered" is that same path at any confidence. Keys, `--decide`, carry-over and keeps all keep working. proofix's comma tier rewrites a whole sentence's commas outside adjudicate, so it gains a question form: keep the sentence, or take the model's commas. Named conventions adjust the style guide that stylefix reads. prosefix maps `voice` and the conventions onto those options. Cost: a release of adjudicate (if withhold needs a form for "offer"), stylefix and proofix.

**B. prosefix undoes taste changes after a run and asks about them.** No library changes. Ruled out: prosefix would invent questions the libraries never made, their keys wouldn't match the cache, and an answer sent through `--decide` wouldn't apply.

**C. `voice: own` turns the taste tiers off.** Cheapest. Ruled out: the author gets no options at all, against rule 1.

## Decided

- Approach A.
- A switch plus named conventions. Most notes need the switch at most; conventions are optional control.
- Sensible defaults, with optional control (Andrew).
- Under `voice: own`, the comma model labels each edit `required` or `optional` (Andrew). Required edits are applied; optional ones are offered. Removing a comma the author wrote is always offered. This changes the comma prompt and its output.
- `voice` defaults to `plain` (Andrew).

## The design

### Settings

- The new keys are `voice`, `serial_comma`, `quote_punctuation` and `numbers`. Each is allowed in front matter (`prosefix: {voice: own, serial_comma: always}`), in project and folder settings files, and as flags: `--voice`, `--serial-comma`, `--quote-punctuation` and `--numbers`.
- `voice` is `plain` when nothing sets it (Andrew). Technical notes get the fewest evaluations; an author sets `voice: own` for prose with a voice. The plugin's first-run setup can ask what a vault is mostly for.
- Layering: every settings file from the note's folder up to the topmost one applies, and the nearer file wins key by key. Today the nearest file replaces the others entirely, so anyone with nested settings files sees a change. That goes in the release notes. Details (my calls):
  - Each folder contributes at most one file, found as today: `prosefix.toml`, then `.prosefix.toml`, then `pyproject.toml`'s `[tool.prosefix]`.
  - A key's value is replaced, not merged, lists included: a folder's `skip` replaces the vault's. That keeps one rule for every key.
  - The topmost file is the project: its root holds the cache. Only it may set `cache`; another file that sets it is a settings error. `accept_file` is resolved against the folder of the file that sets it.
  - Sources keep today's words: a value from any settings file is `project`.
- Each new setting is reported in the JSON `settings` with where it came from, as `target_source` and `style_source` are: `voice` and `voice_source`, plus each named convention when one is set. `prosefix --settings` reports them too.

### Libraries

- **adjudicate:** offering is decided per item source when a run applies decisions, not stored: the cache keeps the model's pick and confidence as today (my call). A cached confident pick from an earlier `plain` run becomes, under `own`, a question with that pick as its suggestion, with no model call. A user's answer still wins over everything. If withhold can't express "at any confidence", a Decision gains a way to; the question it makes is unchanged.
- **stylefix:** `Options.offer: frozenset[str]` holds the item sources whose picks are offered (`style` for serial commas, the logical-punctuation source, `numbers`). Under `offer`, an `inside` guide's move of a comma or full stop into a closing quote, today a silent rewrite in `conventions.normalize`, becomes an item per quote too, mirroring the `logical` items in the other direction (my call; otherwise `voice: own` would still change the author's punctuation silently). Overrides for the guide's `serial_comma`, `quote_punctuation` and `spell_out_below` come from the named conventions. One `guide_overrides` mapping, or one field each, is the builder's call. A category with an explicit convention is never in `offer`.
- **proofix:** `Options.offer` likewise, for `compound` items. Under `offer` containing `commas`, the comma model labels each edit `required` or `optional`. Required edits are applied. Optional edits, and every removal of a comma the author wrote, are offered. Each comma edit is its own question, an adjudicate `Item` on the words around that comma, with the model's version as its option and its suggestion (my call). One question per edit lets the author take one comma and refuse another in the same sentence. Being adjudicate items, their answers go through `--decide`, carry-over, keeps and `forget` like every other answer. The comma cache stays as it is, holding the model's sentence-level results; the items are built from those results.

### prosefix

- It resolves `voice` and the conventions per note, like `target` and `style`, and passes `offer` and the guide overrides to both libraries.
- `voice: plain` sends an empty `offer`, so it behaves as today.
- The plugin contract gains the new settings in `settings` and in `prosefix --settings`. The plugin's selection dialog can show and set `voice` per folder and per note. That UI is the plugin session's design, not this one.

## Constraints

- adjudicate's cache keys must not change, so existing answers still apply.
- Under `voice: plain`, output is identical to today's.
- Each library stays usable on its own: `offer` defaults to empty.
- Sibling releases come in order: adjudicate, stylefix, proofix, then prosefix. Each is tagged by Andrew.

## Left to the builder

- The exact item sources to put in `offer` for each category, from the libraries' code.
- Option and field names inside the libraries.
- How the comma question reads (`message` and `explain`), within the contract's rules for questions.

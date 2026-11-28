"""One file through stylefix then proofix, with changes against the original."""

from __future__ import annotations

import contextlib
import copy
import os
import shutil
import signal
import threading
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from adjudicate import Annotation, Cache, Change, ReviewItem, Skipped, compose, derive_changes
from adjudicate.context import sentence_context
from proofix import api as proof
from proofix import lt as proof_lt
from proofix.commas import CommaCache
from stylefix import api as style
from stylefix.cli import BUILTIN_ACCEPT

from .jsonout import utf16_offsets
from .settings import FRONT, PROOF_TIERS, STYLE_TIERS, Settings


class _Flushable:
    """Written once, at the end of the run, and only if the data changed. A new
    decision changes it. So do _carry_over and process, when they move, settle or
    retire an answer from --decide, and _reuse_model_answers. That happens in every
    output mode, --json, --diff and --check included. Otherwise preview modes and
    read-only projects never write the cache."""

    def _mark_clean(self):
        self._saved = copy.deepcopy(self.data)

    @property
    def dirty(self) -> bool:
        return self.data != self._saved

    def save(self):            # the libraries call this after every batch; we write once, at the end
        pass

    def flush(self):
        if self.dirty:
            self._base.save(self)
            self._mark_clean()


class SharedCache(_Flushable, Cache):
    """Also records every key the libraries look up, for _carry_over. Workers share
    the set; set.add is atomic, so it needs no lock.

    The set covers every file of one invocation. A note with the same sentence
    as an answered question in another note looks up its key, so _carry_over
    treats that answer as used: it is retired, not moved."""
    _base = Cache

    def __init__(self, path):
        Cache.__init__(self, path)
        self._mark_clean()
        self.looked_up: set[str] = set()

    def get(self, k: str) -> dict | None:
        self.looked_up.add(k)
        return Cache.get(self, k)


class UserAnswers(SharedCache):
    """The cache as --llm none sees it: the user's answers only. The model's
    cached answers are never read, and never rewritten, since without a model
    no new one arrives."""

    def get(self, k: str) -> dict | None:
        hit = SharedCache.get(self, k)
        return hit if (hit or {}).get("decided_by") == "user" else None


class SharedCommaCache(_Flushable, CommaCache):
    _base = CommaCache

    def __init__(self, path):
        CommaCache.__init__(self, path)
        self._mark_clean()


@dataclass
class Caches:
    cache: Cache
    commas: CommaCache

    def flush(self) -> list[str]:
        """Errors, one per file that could not be saved; saving never stops the run."""
        errors = []
        for c in (self.cache, self.commas):
            if hasattr(c, "flush"):
                try:
                    c.flush()
                except OSError as e:
                    errors.append(f"cannot save decisions to {c.path}: {e.strerror or e}")
        return errors


_LOCK = threading.Lock()
_OPEN: dict[Path, Caches] = {}


def caches_for(settings: Settings, mode: str) -> Caches:
    """mode: use (read and write), replay (read; written only if new answers arrive),
    user (the user's answers only, for --llm none), off (none)."""
    if mode == "off" or settings.cache is None:
        return Caches(Cache(None), CommaCache(None))
    with _LOCK:
        if settings.cache not in _OPEN:
            # comma placements are the model's: --llm none reads none of them
            commas = (CommaCache(None) if mode == "user"
                      else SharedCommaCache(settings.cache.with_name("commas.json")))
            answers = UserAnswers if mode == "user" else SharedCache
            _OPEN[settings.cache] = Caches(answers(settings.cache), commas)
        return _OPEN[settings.cache]


def flush_all() -> list[str]:
    errors: list[str] = []
    with _LOCK:
        for c in _OPEN.values():
            errors += c.flush()
        _OPEN.clear()
    return errors


class LanguageToolRunner:
    """One languagetool-server for the whole run, shared by every worker.

    Started on the first file that will ask LanguageTool, at most once (under a lock).
    If it cannot start, or stops answering later, `warn` gets one line and every file
    from then on uses the command line. close() stops it; the CLI calls it however the
    run ends."""

    def __init__(self, warn):
        self._warn = warn
        self._lock = threading.Lock()
        self._stack = contextlib.ExitStack()
        self._server = None
        self._given_up = os.environ.get("PROSEFIX_NO_LT_SERVER", "") not in ("", "0")
        self._closed = False

    @staticmethod
    def wanted(settings: Settings) -> bool:
        """This file's proof pass will run LanguageTool."""
        return ("proof" in settings.only and not settings.off
                and not {"mechanical", "adjudicated"} <= settings.skip
                and proof_lt.find_languagetool() is not None)

    def server(self, settings: Settings):
        """The running server for this file, or None: use the command line."""
        if self._given_up or not self.wanted(settings):
            return None
        with self._lock:
            if self._server is None and not (self._given_up or self._closed):
                if not shutil.which("languagetool-server"):
                    self._given_up = True
                    return None
                try:
                    self._server = self._stack.enter_context(proof_lt.LanguageToolServer())
                except (proof_lt.LTError, OSError) as e:      # OSError: it cannot even be executed
                    self._given_up = True
                    self._warn(f"LanguageTool server did not start ({e}); using the command line")
            return self._server

    def lost(self, server, error: Exception) -> None:
        """`server` failed a check after it had started: stop it, say so once, and use
        the command line from now on. Workers still using it fail and retry too."""
        with self._lock:
            if self._server is not server:              # another worker already reported it
                return
            self._server, self._given_up = None, True
            self._warn(f"LanguageTool server stopped ({error}); using the command line")
            self._stack.close()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            server, self._server = self._server, None
            try:
                self._stack.close()
            except BaseException:          # a second Ctrl-C while it stops: kill it outright
                if server is not None and server.process.poll() is None:
                    server._signal(signal.SIGKILL)
                    server.process.wait(timeout=5)
                raise


def user_accept() -> tuple[list[str], set[str]]:
    words: list[str] = []
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    for p in (BUILTIN_ACCEPT, cfg / "stylefix" / "accept.txt", cfg / "proofix" / "accept.txt"):
        if p.exists():
            words += [l.strip() for l in p.read_text(encoding="utf-8").splitlines()
                      if l.strip() and not l.strip().startswith("#")]
    return words, {w.lower() for w in words}


@dataclass
class FileResult:
    path: str
    status: str                       # changed | unchanged | skipped | error
    reason: str | None
    settings: Settings
    original: str
    output: str
    changes: list[Change] = field(default_factory=list)
    review: list[ReviewItem] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)


MAX_RUNS = 3          # a run's output almost always settles on the next run; 3 allows one more
# Each carry-over repeat is a full run of the note. A live model can change the
# text between repeats, so answers could keep moving; this stops it.
MAX_CARRIES = 3


@dataclass
class _Run:
    """One stylefix-then-proofix run over a body: text_in -> middle -> final."""
    text_in: str
    middle: str
    first: list[Change]
    final: str
    second: list[Change]
    review: list[ReviewItem]
    skipped: list[Skipped]


def process(label: str, text: str, settings: Settings, endpoint, caches: Caches,
            replay: bool, parallel: int = 4, lt: LanguageToolRunner | None = None,
            path: Path | None = None) -> FileResult:
    """One file. `path` is the note's resolved path, which --decide stores with each
    answer. With it, answers whose keys changed are carried over (see _carry_over)
    and the file is processed again until none is, at most MAX_CARRIES times.
    Then no answer for the note is pending: an answer gets one chance, so a
    stale one never answers a question the user did not. A model's answer that a
    change beside it re-keyed is kept too (see _reuse_model_answers)."""
    carry = path is not None and isinstance(caches.cache, SharedCache)
    used: list[dict] = []          # this call's applied answers, kept across its runs
    before: set[str] | None = None
    for carries in range(MAX_CARRIES + 1):
        result, asked = _process(label, text, settings, endpoint, caches, replay, parallel, lt)
        before = asked if before is None else before
        if carries == MAX_CARRIES:
            break
        moved = carry and _carry_over(result, path, caches.cache, used, before)
        reused = _reuse_model_answers(result, caches.cache)
        if not (moved or reused):
            break
    if carry:
        note = str(path)
        for e in caches.cache.data.copy().values():     # other workers add entries meanwhile
            if e.get("pending") and e.get("path") == note:
                del e["pending"]
    return result


def _carry_over(result: FileResult, path: Path, cache: SharedCache, used: list[dict],
                before: set[str]) -> bool:
    """Moves an unused answer to the open question it most likely answers, and
    settles the question an applied answer leaves behind.

    Keys hash the sentence, so one answer in a --decide batch can change the
    sentence of another question, and so that question's key: its answer is
    then never found. --decide marks each answer `pending`. An answer whose
    key was looked up is no longer pending. One that was not is moved to the
    single open question with the same word and options and no answer of its
    own.

    An applied answer can leave a question about the word that replaced it
    (UK "licence", options license/licence). That question is answered KEEP,
    so later runs, whose keys differ again, do not ask it either. `used` holds
    the answers applied so far in this process call: another answer applied
    later can change that question's key again. Only a question the answer
    raised is settled. `before` holds the question keys of the call's first
    run: a question among them was open already.

    Returns whether the cache changed, so the file must be processed again."""
    note = str(path)
    entries = cache.data.copy()            # other workers add entries meanwhile
    pending = [(k, e) for k, e in entries.items()
               if e.get("pending") and e.get("path") == note and e.get("decided_by") == "user"]
    if not (pending or used):
        # A moved answer is pending, so the last call moved none: the text is as
        # it was then and nothing is left to settle. A big cache costs one pass.
        # An answer used in this call can still settle a question that a settled
        # one hid: one question per place is shown.
        return False
    unanswered = [q for q in result.review if q.options and q.start is not None
                  and (entries.get(q.key) or {}).get("decided_by") != "user"]
    moves = []
    for k, e in pending:
        if k in cache.looked_up:
            del e["pending"]
            used.append(e)
        elif e.get("word") and e.get("options"):
            match = [q for q in unanswered if result.output[q.start:q.end] == e["word"]
                     and set(q.options) == set(e["options"])]
            if len(match) == 1:
                moves.append((e, match[0]))
    settled = []
    for e in used:
        options = e.get("options") or []
        place = _answered_place(e, result)
        if place is not None:
            # what the user has seen at that place and turned down or kept
            seen = {*options, e.get("word", ""), e["choice"]}
            s, t = place
            settled += [(q, list(q.options)) for q in unanswered
                        if q.start < t and s < q.end and result.output[q.start:q.end] == result.output[s:t]
                        and set(q.options) <= seen]
        # without a place: only an option that replaced the word (KEEP and free text are
        # not options) settles a question on the word it put in
        elif e["choice"] in options and e["choice"].lower() != e.get("word", "").lower():
            settled += [(q, options) for q in unanswered
                        if result.output[q.start:q.end].lower() == e["choice"].lower()
                        and set(q.options) == set(options) and q.key not in before]
    for q, options in settled:
        cache.put_user(q.key, "KEEP", result.output[q.start:q.end])
        cache.data[q.key].update(options=options, path=note)
    targets = Counter(q.key for _, q in moves)
    targets.update(q.key for q, _ in settled)
    moved = False
    for e, q in moves:
        if targets[q.key] > 1:     # two answers for one question, or a question just settled
            continue
        cache.put_user(q.key, e["choice"], e["word"])
        cache.data[q.key].update(options=e["options"], path=note, pending=True)
        del e["pending"]
        moved = True
    return moved or bool(settled)


def _reuse_model_answers(result: FileResult, cache: Cache) -> bool:
    """Stores the model's answer for an open question whose key a change beside it altered.

    A key hashes the item's sentence and the sentences beside it. So a change in one
    sentence, an applied answer above all, re-keys the questions next to it, and
    without a model each comes back unanswered. The model's answer from earlier in
    this call still holds: it was looked up, its word is the question's word, and its
    own sentence is the question's sentence. It is stored under the new key when the
    answers found agree. --llm none reads no model answers, so it reuses none.

    Returns whether the cache changed, so the file must be processed again."""
    if not isinstance(cache, SharedCache) or isinstance(cache, UserAnswers):
        return False
    open_ = [q for q in result.review if q.options and q.start is not None and q.key not in cache.data]
    if not open_:
        return False
    words = {result.output[q.start:q.end] for q in open_}
    found: dict[str, list[dict]] = {}       # the model's answers looked up in this call, by word
    for k in list(cache.looked_up):         # other workers add keys meanwhile
        e = cache.data.get(k)
        if (e and e.get("word") in words and e.get("decided_by") != "user"
                and isinstance(e.get("choice"), str) and e.get("context", "").count("[[") == 1):
            found.setdefault(e["word"], []).append(e)
    stored = False
    for q in open_:
        word = result.output[q.start:q.end]
        own = sentence_context(result.output, q.start, q.end, radius=0)
        choices = {e["choice"]: e for e in found.get(word, ()) if _own_sentence(e) == own}
        if len(choices) == 1:
            cache.data[q.key] = dict(next(iter(choices.values())))
            stored = True
    return stored


def _own_sentence(entry: dict) -> str:
    """The sentence of a cached answer's item, from its stored context: the item's
    sentence and its neighbours, the item marked [[...]]."""
    marked = entry["context"]
    s = marked.index("[[")
    plain = marked.replace("[[", "", 1).replace("]]", "", 1)
    return sentence_context(plain, s, s + len(entry["word"]), radius=0)


def _answered_place(e: dict, result: FileResult) -> tuple[int, int] | None:
    """Where an answer's question was, as code-point offsets into result.output, or None.

    --decide stores the question's UTF-16 `start` and `end` in the note's text as it
    was then, which is this call's input. The place is followed through the changes
    to the output: a change that overlaps it, the answer's own included, becomes part
    of it. None when the answer has no place, or the word there is no longer its word."""
    if "start" not in e:
        return None
    m = utf16_offsets(result.original)
    try:
        s, t = m.index(e["start"]), m.index(e["end"])
    except ValueError:              # past the end, or inside a surrogate pair
        return None
    if result.original[s:t] != e.get("word"):
        return None
    lo, hi = s, t                   # in the input
    before = within = 0             # how much changes before the place, and in it, grow the text
    for c in result.changes:
        grow = len(c.after) - (c.end - c.start)
        if c.start < s and c.end <= s:
            before += grow
        elif c.start < t or c.start == s:       # overlaps the place, or is inserted at it
            lo, hi, within = min(lo, c.start), max(hi, c.end), within + grow
    return lo + before, hi + before + within


def _process(label: str, text: str, settings: Settings, endpoint, caches: Caches,
             replay: bool, parallel: int,
             lt: LanguageToolRunner | None) -> tuple[FileResult, set[str]]:
    """One file, and the keys of the questions its first run asked.

    prosefix runs again on its own output until a run changes nothing,
    so `output` is settled: a run on it finds no changes and the same review items.
    The review items are that last run's, with offsets into output. If MAX_RUNS runs
    still change the text, the last run is dropped and its input is the output."""
    if settings.off:
        return FileResult(label, "skipped", "prosefix: off", settings, text, text), set()
    m = FRONT.match(text)
    head = m.group(0) if m else ""
    body = text[len(head):]
    runs = [_run_once(body, settings, endpoint, caches, replay, parallel, lt)]
    while runs[-1].final != runs[-1].text_in and len(runs) < MAX_RUNS:
        runs.append(_run_once(runs[-1].final, settings, endpoint, caches, replay, parallel, lt))
    settled = runs[-1]
    applied = runs if settled.final == settled.text_in else runs[:-1]
    stages: list[tuple[str, list[Change]]] = []
    n_first = n_second = 0
    for r in applied:
        for c in r.first:
            n_first += 1
            c.id = f"s{n_first}"
        for c in r.second:
            n_second += 1
            c.id = f"p{n_second}"
        stages += [(r.text_in, r.first), (r.middle, r.second)]
    changes = compose_stages(body, stages)
    shift = len(head)
    for c in changes:
        c.start += shift
        c.end += shift
        if c.decided_by == "cache" and c.reason == "your answer":     # how the libraries mark a user's answer
            c.decided_by = "user"
    head_lines = head.count("\n")
    review = [replace(i, line=i.line + head_lines) if i.start is None else
              replace(i, line=i.line + head_lines, start=i.start + shift, end=i.end + shift)
              for i in settled.review]
    review.sort(key=lambda i: i.line)             # stable: each pass's order kept within a line
    review = _one_question_each(review)
    if settings.note:                  # prosefix's own note is about the front matter: line 1
        review.insert(0, ReviewItem(1, "note", settings.note, "settings", "prosefix"))
    skipped = list(dict.fromkeys(k for r in runs for k in r.skipped))
    output = head + settled.text_in
    return (FileResult(label, "changed" if output != text else "unchanged", None, settings,
                       text, output, changes, review, skipped),
            {i.key for i in runs[0].review if i.options})


def _one_question_each(review: list[ReviewItem]) -> list[ReviewItem]:
    """Drops a question (an item with options) whose key, or whose span, an earlier
    question has. stylefix's items come first, so its question on a span wins over
    proofix's; once it is answered, the next run asks the other if it still applies."""
    seen: set = set()
    out = []
    for i in review:
        if i.options:
            # a question whose offsets were dropped (_unplaced) is matched by key only;
            # that happens only when MAX_RUNS stops the runs early
            marks = {("key", i.key)} | ({("span", i.start, i.end)} if i.start is not None else set())
            if marks & seen:
                continue
            seen |= marks
        out.append(i)
    return out


def compose_stages(original: str, stages: list[tuple[str, list[Change]]]) -> list[Change]:
    """Changes against original for a chain of stages. Each stage is (text before it,
    its changes); a stage's text is the previous stage's output. Ids must be set and
    unique. A change merged with earlier ones depends on all it supersedes, directly
    or through another, so dropping a change and its dependents still applies."""
    changes: list[Change] = []
    for text_k, stage in stages:
        if not stage:
            continue
        if not changes:                    # nothing before: the stage's changes are against original
            changes = list(stage)
            continue
        gone = {d for c in changes for d in c.depends_on}
        changes = ([c for c in changes if c.id in gone]
                   + compose(original, text_k, [c for c in changes if c.id not in gone], stage))
    deps = {c.id: c.depends_on for c in changes}
    for c in changes:
        closed = list(c.depends_on)
        for d in closed:                   # grows while it is walked
            closed += [e for e in deps.get(d, ()) if e not in closed]
        c.depends_on = tuple(closed)
    return changes


def _run_once(body: str, settings: Settings, endpoint, caches: Caches, replay: bool,
              parallel: int, lt: LanguageToolRunner | None) -> _Run:
    style_accept, proof_accept = user_accept()
    style_accept += list(settings.accept)
    proof_accept |= {w.lower() for w in settings.accept}
    review: list[ReviewItem] = []
    skipped: list[Skipped] = []
    style_skip = settings.skip & frozenset(STYLE_TIERS)
    if not settings.variety_conversion:
        # no clear variety: stylefix's variety tiers (spellings, and words whose spelling
        # depends on sense) are skipped for this file, and its review of spellings from
        # the other variety is not shown: both varieties are as the writer left them.
        # So are the outer quote marks and the order of dates (variety_conventions).
        style_skip |= VARIETY_TIERS
    style_opts = style.Options(target=settings.target, style=settings.style,
                               accept=style_accept, parallel=parallel, skip=style_skip,
                               require_vale=False, replay_cache=replay,
                               variety_conventions=settings.variety_conversion)
    middle, first = body, []
    if "style" in settings.only:
        r = style.fix(body, style_opts, endpoint, caches.cache)
        middle, first = r.text, r.changes
        review, skipped = review + _style_review(r.review, settings), skipped + r.skipped
    final, second = middle, []
    if "proof" in settings.only:
        proof_opts = proof.Options(target=settings.target, accept=frozenset(proof_accept),
                                   style=settings.style or "none", parallel=parallel,
                                   skip=settings.skip & frozenset(PROOF_TIERS),
                                   replay_cache=replay,
                                   oxford_ize=False)      # uk means -ise in every guide
        server = lt.server(settings) if lt is not None else None
        try:
            r2 = proof.fix(middle, proof_opts, endpoint, caches.cache, caches.commas, lt_server=server)
        except proof_lt.LTError as e:
            if server is None:
                raise
            lt.lost(server, e)                 # the server died mid-run: this file again, by command line
            r2 = proof.fix(middle, proof_opts, endpoint, caches.cache, caches.commas)
        final, second = r2.text, r2.changes
        # proofix's offsets are into middle: they hold for the body only if stylefix changed nothing
        review += r2.review if middle == body else [_unplaced(i) for i in r2.review]
        skipped += r2.skipped
        if final != middle and "style" in settings.only:
            # proofix's output is styled again (hygiene can decode "&mdash;" into a dash
            # stylefix has not seen), so a second run changes nothing. "proofix + restyle"
            # is the second pass, labelled from both passes' changes.
            r3 = style.fix(final, style_opts, endpoint, caches.cache)
            if r3.text != final:
                seen = {(i.kind, i.message, i.check) for i in review}
                review += [_unplaced(i) for i in _style_review(r3.review, settings)
                           if (i.kind, i.message, i.check) not in seen]
                skipped += [k for k in r3.skipped if k not in skipped]
                second = _second_pass(middle, r3.text, [("proofix", c) for c in r2.changes]
                                      + [("stylefix", c) for c in r3.changes])
                final = r3.text
    return _Run(body, middle, first, final, second, review, skipped)


def _unplaced(item: ReviewItem) -> ReviewItem:
    """The item without offsets: they point into a text other than the run's body."""
    return replace(item, start=None, end=None)


VARIETY_TIERS = frozenset({"variety", "ambiguous"})


def _style_review(review: list[ReviewItem], settings: Settings) -> list[ReviewItem]:
    """stylefix's review items, less its other-variety spelling notes ("'colour' looks like
    a UK spelling.") when variety conversion is off for the file."""
    if settings.variety_conversion:
        return review
    return [i for i in review if not (i.check.startswith("Spelling.") and i.check.endswith("Variant"))]


_TAG = "\x00"


def _second_pass(middle: str, final: str, tagged) -> list[Change]:
    """Changes middle -> final, each labelled from the proofix or restyle change
    it matches and given that pass; a hunk nothing matches is proofix's."""
    ann = [Annotation(c.before, c.after, f"{origin}{_TAG}{c.check}", c.reason, c.decided_by,
                      c.confidence) for origin, c in tagged]
    out = derive_changes(middle, final, ann, f"proofix{_TAG}proofix")
    for c in out:
        c.pass_, _, c.check = c.check.partition(_TAG) if _TAG in c.check else ("proofix", "", c.check)
    return out

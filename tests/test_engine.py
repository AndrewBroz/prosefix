import json
import shutil
import threading
from pathlib import Path

import pytest
from adjudicate import apply_changes
from prosefix import engine
from prosefix.settings import Settings

VAULT = Path(__file__).parent / "vault"
PROTECTED = ["[[Programme Notes|the programme note]]", "![[colour-wheel.png]]", "#policy/colour",
             "%%a private colour remark%%", "^colour-1", "> [!note]", "$c_{colour}$",
             "$$\ncolour = 1\n$$", 'color = "unchanged"', "title: Colour note"]


def run(text, **kw):
    s = Settings(**kw)
    return assert_net(text, engine.process("t.md", text, s, None, engine.caches_for(s, "off"), replay=False))


def assert_net(text, r):
    """The report's changes that no other change supersedes are real edits, and applied
    to the input they give the output."""
    superseded = {d for c in r.changes for d in c.depends_on}
    applied = [c for c in r.changes if c.id not in superseded]
    assert all(c.before != c.after for c in applied), applied
    assert apply_changes(text, r.changes) == r.output
    return r


def test_obsidian_constructs_survive_byte_for_byte():
    text = (VAULT / "obsidian.md").read_text()
    r = run(text, target="us")
    for piece in PROTECTED:
        assert piece in r.output, piece


def test_faithful_and_whole_file_offsets():
    text = (VAULT / "obsidian.md").read_text()
    r = run(text, target="us")
    assert apply_changes(text, r.changes) == r.output
    assert all(c.id and c.pass_ in ("stylefix", "proofix") for c in r.changes)


def test_idempotent():
    for f in VAULT.glob("*.md"):
        once = run(f.read_text(), target="uk").output
        assert run(once, target="uk").output == once, f.name


def test_off_is_skipped():
    r = run((VAULT / "off.md").read_text(), off=True)
    assert (r.status, r.reason, r.changes) == ("skipped", "prosefix: off", [])


def test_only_style():
    r = run('The color is "x" -- ok.\n', target="uk", only=("style",))
    assert {c.pass_ for c in r.changes} == {"stylefix"}


def test_shared_cache_written_once_and_valid(tmp_path):
    s = Settings(target="uk", cache=tmp_path / ".prosefix" / "cache.json")
    caches = engine.caches_for(s, "use")
    assert engine.caches_for(s, "use") is caches                 # one object per file
    threads = [threading.Thread(target=engine.process,
                                args=(f"n{i}.md", "The license was granted.\n", s, None, caches, False))
               for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not (tmp_path / ".prosefix" / "cache.json").exists()   # nothing written mid-run
    caches.cache.data["k"] = {"word": "license", "choice": "licence"}  # a decision arrived
    assert caches.flush() == []
    json.loads((tmp_path / ".prosefix" / "cache.json").read_text())
    assert not (tmp_path / ".prosefix" / "commas.json").exists()      # no comma decision: not written


def test_dash_survives_next_to_protected_quotes():
    r = run('Read "#draft" and "$x$" -- now.\n', target="us")
    assert r.output == "Read “#draft” and “$x$”—now.\n"


def test_entity_dash_is_restyled_in_the_same_run():
    text = "Up &mdash; down\n"
    r = run(text, target="us")
    assert r.output == "Up—down\n"
    assert apply_changes(text, r.changes) == r.output
    assert run(r.output, target="us").output == r.output
    assert {c.pass_ for c in r.changes} <= {"stylefix", "proofix"}


def test_second_pass_composes_proofix_and_its_restyle():
    from adjudicate import Change
    middle = "a &mdash; b and teh c\n"
    proofed = "a \u2014 b and the c\n"
    final = "a\u2014b and the c\n"
    proofix = [Change(2, 9, "&mdash;", "\u2014", "hygiene", id="p1", pass_="proofix"),
               Change(16, 19, "teh", "the", "typos", decided_by="rule", id="p2", pass_="proofix")]
    restyle = [Change(1, 4, " \u2014 ", "\u2014", "punctuation", id="p3", pass_="stylefix")]
    out = engine.drop_no_ops(engine.compose_stages(middle, [(middle, proofix), (proofed, restyle)]))
    assert apply_changes(middle, out) == final
    superseded = {d for c in out for d in c.depends_on}
    labels = {(c.before, c.after): (c.pass_, c.check) for c in out if c.id not in superseded}
    # a merged change is labelled by the later stage, as adjudicate's compose does
    assert labels == {(" &mdash; ", "\u2014"): ("stylefix", "punctuation"),
                      ("teh", "the"): ("proofix", "typos")}


_BOM_HEAD = "\ufeff---\ntitle: Color program -- draft\nprosefix: {target: uk}\n---\n"


def _bom_note(tmp_path):
    from prosefix.settings import find_project, resolve
    text = _BOM_HEAD + "\nThe color program -- ok.\n"
    s = resolve(tmp_path / "n.md", text, {}, find_project(tmp_path / "n.md"))
    return text, s, engine.process("n.md", text, s, None, engine.caches_for(s, "off"), replay=False)


def test_byte_order_mark_before_front_matter_keeps_the_head_without_tools(tmp_path):
    # Needs no external tool: the dash is stylefix's own punctuation pass, so this
    # runs (and must pass) on the CI jobs without vale, languagetool or typos.
    text, s, r = _bom_note(tmp_path)
    assert s.target == "uk"                        # the front matter is read
    assert r.output.startswith(_BOM_HEAD)          # BOM and front matter byte for byte
    body = r.output[len(_BOM_HEAD):]               # the body is still fixed (colour only with vale)
    assert body in ("\nThe color program \u2013 ok.\n", "\nThe colour program \u2013 ok.\n")
    assert all(c.start >= len(_BOM_HEAD) for c in r.changes)
    assert apply_changes(text, r.changes) == r.output


@pytest.mark.skipif(not shutil.which("vale"), reason="variety spelling needs vale")
def test_byte_order_mark_before_front_matter_keeps_the_head(tmp_path):
    text, s, r = _bom_note(tmp_path)
    assert s.target == "uk"
    assert r.output.startswith(_BOM_HEAD) and "The colour program" in r.output
    assert apply_changes(text, r.changes) == r.output


def test_bad_front_matter_note_stays_on_line_1(tmp_path):
    text = "---\nkey: [unclosed\nmore: x\n---\nBody colour.\n"
    s = Settings(target="us", note="front matter does not parse")
    r = engine.process("n.md", text, s, None, engine.caches_for(s, "off"), replay=False)
    [note] = [i for i in r.review if i.pass_ == "prosefix"]
    assert note.line == 1


def test_unchanged_caches_are_not_written_and_save_errors_are_reported(tmp_path):
    s = Settings(target="uk", cache=tmp_path / "ro" / ".prosefix" / "cache.json")
    (tmp_path / "ro").mkdir()
    caches = engine.caches_for(s, "use")
    engine.process("n.md", "The licence was granted.\n", s, None, caches, False)
    assert engine.flush_all() == [] and not (tmp_path / "ro" / ".prosefix").exists()
    caches = engine.caches_for(s, "use")
    caches.cache.data["k"] = {"word": "x"}
    (tmp_path / "ro").chmod(0o555)
    try:
        errors = engine.flush_all()
    finally:
        (tmp_path / "ro").chmod(0o755)
    assert len(errors) == 1 and errors[0].startswith("cannot save decisions to ")
    assert "cache.json: Permission denied" in errors[0]


def _have_tools():
    import shutil
    return shutil.which("vale") and (shutil.which("languagetool") or shutil.which("languagetool-commandline"))


SAMPLES = [Path(__file__).parent.parent.parent / "stylefix" / "examples" / "sample.md",
           Path(__file__).parent.parent.parent / "proofix" / "examples" / "typos.md"]


@pytest.mark.skipif(not _have_tools(), reason="needs vale and languagetool")
@pytest.mark.skipif(not all(p.exists() for p in SAMPLES), reason="needs the stylefix and proofix examples")
@pytest.mark.parametrize("target", ["us", "uk"])
def test_second_run_over_the_example_vault_changes_nothing(tmp_path, target):
    s = Settings(target=target)
    for p in SAMPLES:
        once = engine.process(p.name, p.read_text(), s, None, engine.caches_for(s, "off"), replay=False)
        assert once.status == "changed"
        twice = engine.process(p.name, once.output, s, None, engine.caches_for(s, "off"), replay=False)
        assert twice.output == once.output, (p.name, [(c.before, c.after, c.pass_, c.check) for c in twice.changes])


# One LanguageTool server per run --------------------------------------------------------

import os
import signal
import time

import proofix.lt
from prosefix import cli
from prosefix.cli import main
from prosefix.settings import PROOF_TIERS

needs_server = pytest.mark.skipif(not (shutil.which("languagetool-server") and shutil.which("languagetool")),
                                  reason="no languagetool-server")


def _alive(pid: int) -> bool:
    """The server's process group (the launcher and its JVM) still has a member."""
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _record_servers(monkeypatch) -> list[int]:
    pids: list[int] = []
    real = proofix.lt.LanguageToolServer.__enter__

    def enter(self):
        out = real(self)
        pids.append(self.process.pid)
        return out
    monkeypatch.setattr(proofix.lt.LanguageToolServer, "__enter__", enter)
    return pids


def _raise_on_call(monkeypatch, owner, name: str, n: int, exc: BaseException):
    """owner.name raises exc on its n-th call; the calls before it are real."""
    real, calls, lock = getattr(owner, name), [], threading.Lock()

    def wrapper(*a, **kw):
        with lock:
            calls.append(1)
            k = len(calls)
        if k == n:
            raise exc
        return real(*a, **kw)
    monkeypatch.setattr(owner, name, wrapper)


@needs_server
def test_one_server_for_many_files(tmp_path, monkeypatch):
    pids = _record_servers(monkeypatch)
    for i in range(3):
        (tmp_path / f"{i}.md").write_text("We recieved the the scheme.\n")
    assert main([str(tmp_path), "--llm", "none", "--target", "us"]) == 0
    assert len(pids) == 1
    assert not _alive(pids[0])
    assert (tmp_path / "0.md").read_text() == "We received the scheme.\n"


@needs_server
def test_server_stopped_after_exception(tmp_path, monkeypatch):
    pids = _record_servers(monkeypatch)
    for i in range(2):
        (tmp_path / f"{i}.md").write_text("We recieved the scheme.\n")
    # the second file's settings blow up after the first file has started the server
    _raise_on_call(monkeypatch, cli, "resolve", 2, RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        main([str(tmp_path), "--llm", "none", "--target", "us", "-j", "1"])
    assert pids and not _alive(pids[0])


@needs_server
def test_server_stopped_on_ctrl_c(tmp_path, monkeypatch, capsys):
    pids = _record_servers(monkeypatch)
    for i in range(6):
        (tmp_path / f"{i}.md").write_text("We recieved the scheme.\n")
    _raise_on_call(monkeypatch, engine, "process", 2, KeyboardInterrupt())
    assert main([str(tmp_path), "--llm", "none", "--target", "us", "-j", "2"]) == 130
    assert pids and not any(_alive(p) for p in pids)
    err = capsys.readouterr().err
    assert err.endswith("prosefix: interrupted\n") and "Traceback" not in err


@needs_server
@pytest.mark.parametrize("signum", ["SIGINT", "SIGTERM"])
def test_real_signal_exits_130_and_stops_the_server(tmp_path, signum):
    """Ctrl-C, or SIGTERM as the Obsidian plugin sends to cancel a run."""
    import signal
    import subprocess
    import sys
    for i in range(12):
        (tmp_path / f"{i}.md").write_text(DRAFT_FOR_SIGINT)
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path / "c"), XDG_CACHE_HOME=str(tmp_path / "k"))
    proc = subprocess.Popen([sys.executable, "-c", "import sys; from prosefix.cli import main; sys.exit(main())",
                             str(tmp_path), "--llm", "none", "--check", "-j", "1"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)
    child = None
    for _ in range(600):                     # until prosefix has started its server
        found = subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True).stdout.split()
        if found:
            child = int(found[0])
            break
        time.sleep(0.05)
    assert child, "no server started"
    time.sleep(1)
    proc.send_signal(getattr(signal, signum))
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 130, err
    assert "Traceback" not in err and err.endswith("prosefix: interrupted\n")
    assert not _alive(child)


DRAFT_FOR_SIGINT = "We recieved the the new colour scheme -- it looks great.\n" * 20


@needs_server
def test_server_that_cannot_be_executed_falls_back(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bin"
    bad.mkdir()
    exe = bad / "languagetool-server"
    exe.write_text("#!/nonexistent/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bad}{os.pathsep}{os.environ['PATH']}")
    notes = tmp_path / "notes"
    notes.mkdir()
    for i in range(3):
        (notes / f"{i}.md").write_text("We recieved the the scheme.\n")
    assert main([str(notes), "--llm", "none", "--target", "us"]) == 0
    err = capsys.readouterr().err
    assert err.count("prosefix: LanguageTool server did not start (") == 1
    assert "; using the command line" in err
    assert all((notes / f"{i}.md").read_text() == "We received the scheme.\n" for i in range(3))


@needs_server
def test_server_dying_mid_run_falls_back(tmp_path, monkeypatch, capsys):
    servers = []
    real = proofix.lt.LanguageToolServer.__enter__

    def enter(self):
        out = real(self)
        servers.append(self)
        return out
    monkeypatch.setattr(proofix.lt.LanguageToolServer, "__enter__", enter)
    real_resolve, calls = cli.resolve, []

    def resolve(*a, **kw):                   # before the second file: the server dies
        calls.append(1)
        if len(calls) == 2:
            os.killpg(servers[0].process.pid, signal.SIGKILL)
            servers[0].process.wait()
        return real_resolve(*a, **kw)
    monkeypatch.setattr(cli, "resolve", resolve)
    for i in range(3):
        (tmp_path / f"{i}.md").write_text("We recieved the the scheme.\n")
    assert main([str(tmp_path), "--llm", "none", "--target", "us", "-j", "1"]) == 0
    err = capsys.readouterr().err
    assert err.count("prosefix: LanguageTool server stopped (") == 1, err
    assert "; using the command line" in err and "LTError" not in err
    assert len(servers) == 1
    assert all((tmp_path / f"{i}.md").read_text() == "We received the scheme.\n" for i in range(3))


def test_server_fallback_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(proofix.lt, "SERVER_START_TIMEOUT", 0.01)
    for i in range(3):
        (tmp_path / f"{i}.md").write_text("We recieved the scheme.\n")
    main([str(tmp_path), "--llm", "none", "--target", "us"])
    err = capsys.readouterr().err
    have = bool(shutil.which("languagetool-server") and shutil.which("languagetool"))
    assert err.count("prosefix: LanguageTool server did not start (") == (1 if have else 0)
    if have:
        assert "; using the command line" in err
        assert (tmp_path / "0.md").read_text() == "We received the scheme.\n"    # the command line did it


def test_no_server_when_switched_off_or_not_needed(tmp_path, monkeypatch):
    starts = []
    monkeypatch.setattr(proofix.lt.LanguageToolServer, "__enter__",
                        lambda self: starts.append(1) or (_ for _ in ()).throw(AssertionError("started")))
    (tmp_path / "n.md").write_text("We recieved the scheme.\n")
    monkeypatch.setenv("PROSEFIX_NO_LT_SERVER", "1")
    main([str(tmp_path / "n.md"), "--llm", "none", "--target", "us", "--diff"])
    monkeypatch.delenv("PROSEFIX_NO_LT_SERVER")
    main([str(tmp_path / "n.md"), "--llm", "none", "--only", "style", "--diff"])
    main([str(tmp_path / "n.md"), "--llm", "none", "--skip", "mechanical,adjudicated", "--diff"])
    assert starts == []


def test_proof_options_and_server_passed(monkeypatch):
    seen = {}
    real = engine.proof.fix

    def fix(text, options, endpoint, cache, commas, lt_server=None):
        seen.update(options=options, lt_server=lt_server)
        return real(text, options, endpoint, cache, commas)
    monkeypatch.setattr(engine.proof, "fix", fix)

    class Runner:
        def server(self, settings):
            return "SERVER"
    s = Settings(target="uk")              # the Oxford guide: Oxford spelling
    engine.process("t.md", "Text.\n", s, None, engine.caches_for(s, "off"), replay=False, lt=Runner())
    assert seen["options"].oxford_ize is True and seen["lt_server"] == "SERVER"
    s = Settings(target="uk", style="guardian")
    engine.process("t.md", "Text.\n", s, None, engine.caches_for(s, "off"), replay=False, lt=Runner())
    assert seen["options"].oxford_ize is False


def test_basics_is_a_proof_tier(tmp_path, capsys):
    assert "basics" in PROOF_TIERS
    p = tmp_path / "n.md"
    p.write_text("We need analysis,design and testing.\n")
    assert main([str(p), "--llm", "none", "--only", "proof", "--skip",
                 "basics,mechanical,adjudicated,typos", "--diff"]) == 0
    assert capsys.readouterr().out == ""


@needs_server
def test_server_killed_when_interrupted_while_stopping(tmp_path, monkeypatch):
    pids = _record_servers(monkeypatch)

    def interrupted(self, *exc):          # Ctrl-C arrives while the server is being stopped
        raise KeyboardInterrupt
    monkeypatch.setattr(proofix.lt.LanguageToolServer, "__exit__", interrupted)
    (tmp_path / "n.md").write_text("We recieved the scheme.\n")
    assert main([str(tmp_path / "n.md"), "--llm", "none", "--target", "us"]) == 130
    assert pids
    for _ in range(50):
        if not _alive(pids[0]):
            break
        time.sleep(0.1)
    assert not _alive(pids[0])


def test_undecided_variety_skips_stylefix_variety_tiers(monkeypatch):
    seen = []
    real = engine.style.fix

    def spy(text, opts, ep, cache):
        seen.append(opts.skip)
        return real(text, opts, ep, cache)
    monkeypatch.setattr(engine.style, "fix", spy)
    run("The colour and the flavor.\n", target="us", variety_conversion=False)
    assert seen and all({"variety", "ambiguous"} <= s for s in seen)
    seen.clear()
    run("The colour and the flavor.\n", target="us")
    assert seen and not any({"variety", "ambiguous"} & s for s in seen)


@pytest.mark.skipif(not shutil.which("vale"), reason="variety spelling needs vale")
def test_undecided_variety_leaves_both_spellings():
    text = "The colour and the flavor. The theatre is open.\n"
    r = run(text, target="us", variety_conversion=False)
    assert "colour" in r.output and "theatre" in r.output
    assert not [i for i in r.review if "Variant" in i.check]
    assert "color" in run(text, target="us").output



def test_undecided_variety_leaves_quote_marks_and_dates():
    # After an answer tips a British note to unclear, its single quotes must not turn double.
    text = "She called it \u2018the best weekend\u2019, on 5 December 2026.\n"
    assert run(text, target="us", variety_conversion=False).output == text
    assert run(text, target="us").output == "She called it \u201cthe best weekend,\u201d on December 5, 2026.\n"

def test_model_removed_double_is_labelled_by_the_model(monkeypatch):
    from adjudicate.llm import Endpoint

    class First(Endpoint):
        def __init__(self):
            super().__init__(url="http://x/v1", model="m")

        def chat(self, system, user, timeout=None, json_mode=True):
            if "comma placement" in system:
                return json.dumps({"changed": [], "notes": []})
            ids = [int(l.split()[1]) for l in user.splitlines() if l.startswith("Item ")]
            return json.dumps({"decisions": [{"id": i, "choice": 1, "confidence": 0.95,
                                              "reason": "one copy"} for i in ids]})
    monkeypatch.setenv("PATH", "/nonexistent")
    s = Settings(target="us")
    r = engine.process("t.md", "How do you know that that is wrong?\n", s, First(),
                       engine.caches_for(s, "off"), replay=False)
    assert r.output == "How do you know that is wrong?\n"
    [c] = r.changes
    assert (c.pass_, c.check, c.decided_by, c.reason) == ("proofix", "adjudicated", "model", "one copy")


def _scripted_runs(monkeypatch, script):
    """Replace one run with a script: text in -> (middle, final). Each run reports
    one review item naming its input, and the same skipped tool."""
    from adjudicate import ReviewItem, Skipped, derive_changes
    calls = []

    def run_once(body, *args):
        calls.append(body)
        middle, final = script.get(body, (body, body))
        first, second = derive_changes(body, middle), derive_changes(middle, final)
        for c in first:
            c.pass_ = "stylefix"
        for c in second:
            c.pass_ = "proofix"
        return engine._Run(body, final, [(body, first), (middle, second)],
                           [ReviewItem(1, "alert", f"seen {body!r}")], [Skipped("vale", "absent", "-")])
    monkeypatch.setattr(engine, "_run_once", run_once)
    return calls


def test_output_is_settled(monkeypatch):
    # run 1 changes two words; run 2 changes one of them again, in both of its stages
    calls = _scripted_runs(monkeypatch, {"One two three.\n": ("One 2 three.\n", "One 2 3.\n"),
                                         "One 2 3.\n": ("One II 3.\n", "One ii 3.\n")})
    s = Settings(target="uk")
    caches = engine.caches_for(s, "off")
    text = "---\ntitle: t\n---\nOne two three.\n"
    r = engine.process("t.md", text, s, None, caches, replay=False)
    assert r.output == "---\ntitle: t\n---\nOne ii 3.\n" and len(calls) == 3
    again = engine.process("t.md", r.output, s, None, caches, replay=False)
    assert again.status == "unchanged" and again.output == r.output
    assert [(i.line, i.message) for i in again.review] == [(i.line, i.message) for i in r.review]
    assert [i.message for i in r.review] == ["seen 'One ii 3.\\n'"]
    assert r.review[0].line == 4                                 # after the front matter
    assert r.skipped == again.skipped and len(r.skipped) == 1
    assert_net(text, r)
    assert len({c.id for c in r.changes}) == len(r.changes)
    ids = {c.after: c.id for c in r.changes}
    assert [c.id for c in r.changes] == ["s1", "p1", "s2", "p2"]
    assert set(r.changes[3].depends_on) == {"s1", "s2"}          # closed through s2
    drop = ids["2"]                    # the first-run change, and everything resting on it
    keep = [c for c in r.changes if c.id != drop and drop not in c.depends_on]
    assert apply_changes(text, keep) == "---\ntitle: t\n---\nOne two 3.\n"


def test_settling_stops_when_runs_never_converge(monkeypatch):
    calls = _scripted_runs(monkeypatch, {"x a\n": ("x b\n", "x b\n"), "x b\n": ("x c\n", "x c\n"),
                                         "x c\n": ("x a\n", "x a\n")})
    s = Settings(target="uk")
    text = "x a\n"
    r = engine.process("t.md", text, s, None, engine.caches_for(s, "off"), replay=False)
    assert len(calls) == engine.MAX_RUNS
    assert r.output == "x c\n"                     # the input of the last run, which is dropped
    assert apply_changes(text, r.changes) == r.output
    assert [i.message for i in r.review] == ["seen 'x c\\n'"]


def test_one_run_composes_as_before():
    from adjudicate import Change, compose
    first = [Change(4, 7, "two", "2", id="s1")]
    second = [Change(4, 5, "2", "II", id="p1"), Change(6, 11, "three", "3", id="p2")]
    want = compose("One two three.", "One 2 three.", first, second)
    first = [Change(4, 7, "two", "2", id="s1")]
    second = [Change(4, 5, "2", "II", id="p1"), Change(6, 11, "three", "3", id="p2")]
    assert engine.compose_stages("One two three.", [("One two three.", first),
                                                    ("One 2 three.", second)]) == want


def test_carry_over_stops_after_max_carries(tmp_path, monkeypatch):
    s = Settings(target="uk", only=("style",), cache=tmp_path / "cache.json")
    caches = engine.caches_for(s, "use")
    caches.cache.data["k"] = {"choice": "a", "decided_by": "user", "path": str(tmp_path / "n.md"),
                              "pending": True}
    calls = []
    monkeypatch.setattr(engine, "_carry_over", lambda *a: calls.append(1) or True)
    engine.process("n.md", "Text.\n", s, None, caches, False, path=tmp_path / "n.md")
    assert len(calls) == engine.MAX_CARRIES and "pending" not in caches.cache.data["k"]


def test_answered_place_follows_the_changes_to_the_output():
    from types import SimpleNamespace as NS
    original = "A colour, the licence here.\n"
    output = "A color, the new license there.\n"
    changes = [NS(start=2, end=8, after="color"),             # before the place: one shorter
               NS(start=14, end=21, after="new license"),     # the answer's own change, and more
               NS(start=22, end=26, after="there")]           # after the place: no effect
    place = engine._answered_place({"start": 14, "end": 21, "word": "licence"},
                                   NS(original=original, output=output, changes=changes))
    assert output[slice(*place)] == "new license"
    assert engine._answered_place({"start": 14, "end": 21, "word": "license"},
                                  NS(original=original, output=output, changes=changes)) is None
    assert engine._answered_place({"word": "licence"}, NS(original=original, output=output, changes=[])) is None



def test_a_change_undone_later_in_the_run_is_not_reported(monkeypatch):
    # stylefix adds a comma, proofix takes it out: the note is unchanged, and nothing is reported
    _scripted_runs(monkeypatch, {"We sat and ate.\n": ("We sat, and ate.\n", "We sat and ate.\n")})
    s = Settings(target="uk")
    r = engine.process("t.md", "We sat and ate.\n", s, None, engine.caches_for(s, "off"), replay=False)
    assert r.status == "unchanged" and r.changes == []


def test_each_change_keeps_its_own_passs_reason(monkeypatch):
    # proofix adds a comma late in the sentence, then the restyle adds a serial comma
    # before it. Both are "" -> ",": matched by text in order, the first hunk took
    # proofix's reason and the second stylefix's.
    from types import SimpleNamespace as NS
    from adjudicate import Change
    body = "We ate eggs, ham and toast at the end so we left.\n"
    proofed = body.replace("end so", "end, so")
    restyled = proofed.replace("ham and", "ham, and")

    def style_fix(text, *a):
        if text != proofed:
            return NS(text=text, changes=[], review=[], skipped=[])
        at = proofed.index(" and")
        return NS(text=restyled, changes=[Change(at, at, "", ",", "SerialComma", "serial", "cache", 1.0,
                                                 pass_="stylefix")], review=[], skipped=[])

    def proof_fix(text, *a, **k):
        if text != body:
            return NS(text=text, changes=[], review=[], skipped=[])
        at = body.index(" so")
        return NS(text=proofed, changes=[Change(at, at, "", ",", "commas", "a clause", "cache", 1.0,
                                                pass_="proofix")], review=[], skipped=[])
    monkeypatch.setattr(engine.style, "fix", style_fix)
    monkeypatch.setattr(engine.proof, "fix", proof_fix)
    s = Settings(target="uk")
    r = assert_net(body, engine.process("t.md", body, s, None, engine.caches_for(s, "off"), replay=False))
    assert r.output == restyled
    assert sorted((body[:c.start].split()[-1], c.pass_, c.reason) for c in r.changes) == [
        ("end", "proofix", "a clause"), ("ham", "stylefix", "serial")]


def test_rhythm_note_reports_only_what_changed(monkeypatch):
    # The plugin's case: run 1 adds a serial comma (stylefix) and three commas (proofix);
    # run 2 takes four commas out, three of them the ones just added. The note differs
    # from the input in two places, and the report lists those two and nothing else.
    a = "When people speak or walk, or dance or sing or play. In the world of dynamical systems a rhythm.\n"
    s1 = a.replace("dance or", "dance, or")
    p1 = s1.replace("speak or", "speak, or").replace("sing or", "sing, or").replace("systems a", "systems, a")
    out = p1.replace(", or", " or")
    _scripted_runs(monkeypatch, {a: (s1, p1), p1: (p1, out)})
    s = Settings(target="us")
    r = assert_net(a, engine.process("t.md", a, s, None, engine.caches_for(s, "off"), replay=False))
    assert r.output == out == ("When people speak or walk or dance or sing or play. "
                               "In the world of dynamical systems, a rhythm.\n")
    superseded = {d for c in r.changes for d in c.depends_on}
    assert sorted((c.before, c.after) for c in r.changes if c.id not in superseded) == [("", ","), (",", "")]
    assert not any(c.before == c.after for c in r.changes)


def test_proofix_questions_keep_their_place_after_a_stylefix_change(monkeypatch):
    # A question's offsets are into proofix's input. When stylefix changed text before
    # it, as in a run whose change the user keeps from being made, they are mapped back.
    from types import SimpleNamespace as NS
    from adjudicate import Change, ReviewItem
    body = 'He said "hi" on monday.\n'
    styled = body.replace('"hi"', "“hi”!")              # one longer
    at = styled.index("monday")

    def style_fix(text, *a):
        if text != body:
            return NS(text=text, changes=[], review=[], skipped=[])
        return NS(text=styled, changes=[Change(8, 12, '"hi"', "“hi”!", "punctuation", pass_="stylefix")],
                  review=[], skipped=[])

    def proof_fix(text, *a, **k):
        q = ReviewItem(1, "undecided", "?", "spelling", "proofix", at, at + 6, ("Monday",), key="k")
        inside = ReviewItem(1, "undecided", "?", "x", "proofix", 9, 11, ("a",), key="k2")
        return NS(text=text, changes=[], review=[q, inside], skipped=[])
    monkeypatch.setattr(engine.style, "fix", style_fix)
    monkeypatch.setattr(engine.proof, "fix", proof_fix)
    run = engine._run_once(body, Settings(target="us"), None, engine.caches_for(Settings(target="us"), "off"),
                           False, 1, None)
    q, inside = run.review
    assert body[q.start:q.end] == "monday"
    assert inside.start is None                     # inside stylefix's change: no place in the body
def test_confusables_is_a_proof_tier():
    assert "confusables" in PROOF_TIERS


def test_capitals_is_a_proof_tier_on_by_default(tmp_path, capsys):
    assert "capitals" in PROOF_TIERS
    p = tmp_path / "n.md"
    p.write_text("the meeting ran late. we left.\n")
    base = [str(p), "--llm", "none", "--only", "proof", "--skip", "mechanical,adjudicated,typos,commas"]
    assert main(base + ["--diff"]) == 0
    assert "+The meeting ran late. We left." in capsys.readouterr().out
    base[-1] += ",capitals"
    assert main(base + ["--diff"]) == 0
    assert capsys.readouterr().out == ""


def test_plain_offers_nothing_and_own_offers_the_taste_tiers():
    assert engine.offer_for(Settings()) == (frozenset(), frozenset())
    assert engine.offer_for(Settings(voice="own", conventions={"serial_comma": "always"})) == (
        frozenset({"punctuation", "numbers"}), frozenset({"compounds", "commas"}))


def test_conventions_become_guide_overrides():
    assert engine.guide_overrides(Settings(conventions={"serial_comma": "never", "numbers": "numerals"})) == {
        "serial_comma": "omit", "spell_out_below": None}
    assert engine.guide_overrides(Settings(style="none", conventions={"numbers": "words"})) == {"spell_out_below": 10}


def test_a_convention_the_guide_already_has_is_not_an_override():
    assert engine.guide_overrides(Settings(conventions={"serial_comma": "always", "numbers": "words"})) == {}


def test_keyboard_characters_override_the_guide_and_answer_no_question():
    s = Settings(voice="own", conventions={"characters": "keyboard"})
    assert engine.guide_overrides(s) == {"characters": "keyboard"}
    assert engine.offer_for(s)[0] == frozenset({"serial-comma", "punctuation", "numbers"})
    assert engine.guide_overrides(Settings(conventions={"characters": "typographic"})) == {}


def test_uk_spelling_is_a_guide_override_only_where_the_guide_differs():
    assert engine.guide_overrides(Settings(target="uk", conventions={"uk_spelling": "ise"})) == {"uk_spelling": "ise"}
    assert engine.guide_overrides(Settings(target="uk", conventions={"uk_spelling": "oxford"})) == {}
    assert engine.guide_overrides(Settings(target="uk", style="guardian", conventions={"uk_spelling": "oxford"})) == {
        "uk_spelling": "oxford"}

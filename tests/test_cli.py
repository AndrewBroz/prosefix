import hashlib
import io
import json
import os
import shutil
from pathlib import Path

import pytest

from adjudicate import Change, apply_changes
from prosefix import __version__, jsonout
from prosefix.cli import main

DOC = 'The color of the program is "important" -- really.\n'


@pytest.fixture
def note(tmp_path):
    p = tmp_path / "n.md"
    p.write_text(DOC)
    return p


def test_in_place_by_default(note, capsys):
    assert main([str(note), "--llm", "none"]) == 0
    assert note.read_text() != DOC


def test_check_and_strict(note, capsys):
    assert main([str(note), "--check", "--llm", "none"]) == 1
    assert note.read_text() == DOC
    main([str(note), "--llm", "none"])
    assert main([str(note), "--check", "--llm", "none"]) == 0


def test_diff_writes_nothing(note, capsys):
    assert main([str(note), "--diff", "--llm", "none"]) == 0
    assert note.read_text() == DOC
    assert capsys.readouterr().out.startswith("---")


def test_stdin_filter(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(DOC))
    assert main(["-", "--llm", "none"]) == 0
    assert "—" in capsys.readouterr().out


def test_output_file(note, tmp_path):
    out = tmp_path / "o.md"
    assert main([str(note), "-o", str(out), "--llm", "none"]) == 0
    assert note.read_text() == DOC and out.exists()


def test_directory_walk_skips_hidden_and_excluded(tmp_path):
    (tmp_path / "prosefix.toml").write_text('exclude = ["drafts/**"]\n')
    for rel in ["a.md", "sub/b.markdown", ".obsidian/c.md", "drafts/d.md", "node_modules/e.md", "f.txt"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(DOC)
    main([str(tmp_path), "--llm", "none", "-q"])
    changed = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")
                     if p.is_file() and p.suffix in (".md", ".markdown") and p.read_text() != DOC)
    assert changed == ["a.md", "sub/b.markdown"]


def test_a_folder_files_exclude_is_relative_to_its_folder(tmp_path):
    (tmp_path / "prosefix.toml").write_text("")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "prosefix.toml").write_text('exclude = ["drafts/**"]\n')
    for rel in ["drafts/a.md", "docs/drafts/b.md", "docs/c.md"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(DOC)
    main([str(tmp_path), "--llm", "none", "-q"])
    changed = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.md") if p.read_text() != DOC)
    assert changed == ["docs/c.md", "drafts/a.md"]


def test_json_document(note, capsys):
    assert main([str(note), "--json", "--llm", "none"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == 1 and doc["endpoint"] is None
    [f] = doc["files"]
    assert f["status"] == "changed" and note.read_text() == DOC
    rebuilt = DOC
    for c in sorted(f["changes"], key=lambda c: (c["start"], c["end"]), reverse=True):
        rebuilt = rebuilt[:c["start"]] + c["after"] + rebuilt[c["end"]:]   # ASCII: utf16 == code points
    assert rebuilt == f["output"]


def test_utf16_offsets():
    text = "a\U0001F600b"
    m = jsonout.utf16_offsets(text)
    assert m[1] == 1 and m[2] == 3 and m[3] == 4


def test_json_partial_selection(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text('The colour is "x".\n')
    main([str(p), "--json", "--llm", "none", "--target", "us"])
    f = json.loads(capsys.readouterr().out)["files"][0]
    changes = [Change(c["start"], c["end"], c["before"], c["after"], id=c["id"],
                      depends_on=tuple(c["depends_on"])) for c in f["changes"]]
    s_ids = [c.id for c in changes if c.id.startswith("s")]
    if s_ids:
        drop = s_ids[0]
        keep = [c for c in changes if c.id != drop and drop not in c.depends_on]
        apply_changes(p.read_text(), keep)      # must not raise


def test_idempotent_on_crlf(tmp_path):
    p = tmp_path / "n.md"
    p.write_bytes(b"The color is fine.\r\nSecond line.\r\n")
    main([str(p), "--llm", "none"])
    assert main([str(p), "--check", "--llm", "none"]) == 0


def test_bad_settings_exit_2(tmp_path, note, capsys):
    (note.parent / "prosefix.toml").write_text("targit = 1\n")
    assert main([str(note), "--llm", "none"]) == 2
    assert "targit" in capsys.readouterr().err


def test_missing_tools_degrade_and_require(note, monkeypatch, capsys):
    monkeypatch.setenv("PATH", "/nonexistent")
    assert main([str(note), "--llm", "none"]) == 0
    err = capsys.readouterr().err
    assert "most fixes need Vale and LanguageTool" in err and "vale" in err
    assert main([str(note), "--llm", "none", "--require", "vale"]) == 2


def test_no_args_is_usage_error(capsys):
    with pytest.raises(SystemExit) as e:
        main([])
    assert e.value.code == 2


def test_doctor_runs_without_input(capsys):
    assert main(["--doctor"]) == 0
    assert "vale" in capsys.readouterr().out.lower()


def test_exclude_globs(tmp_path):
    from prosefix.cli import excluded
    assert excluded("drafts/a/b.md", ("drafts/**",))
    assert excluded("a.md", ("*.md",))
    assert excluded("sub/x.md", ("sub/*.md",))
    assert not excluded("other/x.md", ("sub/*.md",))
    assert not excluded("a.md", ("drafts/**",))


def test_missing_path_exit_2(note, tmp_path, capsys):
    assert main([str(note), str(tmp_path / "nope.md"), "--llm", "none"]) == 2
    assert "no such file" in capsys.readouterr().err
    assert note.read_text() != DOC


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_unwritable_file_does_not_stop_the_run(tmp_path, capsys):
    ro = tmp_path / "a_ro.md"
    ok = tmp_path / "b.md"
    ro.write_text(DOC)
    ok.write_text(DOC)
    ro.chmod(0o444)
    assert main([str(tmp_path), "--llm", "none"]) == 2
    err = capsys.readouterr().err
    assert "cannot write" in err and "a_ro.md" in err
    assert ro.read_text() == DOC and ok.read_text() != DOC


def test_write_keeps_mode(note):
    note.chmod(0o640)
    main([str(note), "--llm", "none"])
    assert note.stat().st_mode & 0o777 == 0o640 and note.read_text() != DOC


@pytest.mark.parametrize("flags", [[], ["--check"]])
def test_non_utf8_file_is_reported(tmp_path, capsys, flags):
    p = tmp_path / "bad.md"
    p.write_bytes("caf\xe9 au lait\n".encode("latin-1"))
    assert main([str(p), "--llm", "none", *flags]) == 2
    assert "bad.md" in capsys.readouterr().err


def test_stdin_error_still_emits_input(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("targit = 1\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(DOC))
    assert main(["-", "--llm", "none"]) == 2
    cap = capsys.readouterr()
    assert cap.out == DOC and "targit" in cap.err


def test_strict_check_on_clean_note_passes(note):
    main([str(note), "--llm", "none"])
    assert main([str(note), "--check", "--strict", "--llm", "none"]) == 0


def _excluding_project(tmp_path):
    (tmp_path / "prosefix.toml").write_text('exclude = ["drafts/**"]\n')
    (tmp_path / "drafts").mkdir()


def test_stdin_filename_matching_exclude_is_left_alone(tmp_path, monkeypatch, capsys):
    _excluding_project(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(DOC))
    assert main(["-", "--llm", "none", "--stdin-filename", str(tmp_path / "drafts" / "a.md")]) == 0
    assert capsys.readouterr().out == DOC
    monkeypatch.setattr("sys.stdin", io.StringIO(DOC))
    assert main(["-", "--llm", "none", "--json", "--stdin-filename", str(tmp_path / "drafts" / "a.md")]) == 0
    entry = json.loads(capsys.readouterr().out)["files"][0]
    assert entry["status"] == "skipped" and "excluded by" in entry["reason"]


def test_stdin_filename_not_excluded_is_still_fixed(tmp_path, monkeypatch, capsys):
    _excluding_project(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(DOC))
    assert main(["-", "--llm", "none", "--stdin-filename", str(tmp_path / "notes.md")]) == 0
    assert capsys.readouterr().out != DOC


def test_diff_marks_a_missing_final_newline_and_patch_applies_it(tmp_path, capsys):
    import shutil
    import subprocess
    p = tmp_path / "n.md"
    p.write_text(DOC.rstrip("\n"))
    assert main([str(p), "--diff", "--llm", "none"]) == 0
    diff = capsys.readouterr().out
    assert "\n\\ No newline at end of file\n" in diff
    if shutil.which("patch"):
        copy = tmp_path / "copy.md"
        copy.write_text(DOC.rstrip("\n"))
        subprocess.run(["patch", "-s", str(copy)], input=diff, text=True, check=True)
        main([str(p), "--llm", "none"])
        assert copy.read_text() == p.read_text()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_check_with_cached_decisions_in_a_read_only_project(tmp_path, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text(DOC)
    tmp_path.chmod(0o555)
    try:
        assert main([str(p), "--check", "--llm", "cached"]) == 1
    finally:
        tmp_path.chmod(0o755)
    assert "Traceback" not in capsys.readouterr().err
    assert not (tmp_path / ".prosefix").exists()


@pytest.mark.parametrize("flags", [["--check"], ["--diff"], ["--json"], []])
def test_preview_modes_write_no_empty_cache(tmp_path, flags):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text(DOC)
    main([str(p), "--llm", "cached", *flags])
    assert not (tmp_path / ".prosefix").exists()


def test_cache_save_failure_is_reported_not_fatal(note, monkeypatch, capsys):
    from prosefix import engine
    monkeypatch.setattr(engine, "flush_all", lambda: ["cannot save decisions to /x/cache.json: Permission denied"])
    assert main([str(note), "--llm", "cached"]) == 0
    assert "prosefix: cannot save decisions to /x/cache.json: Permission denied" in capsys.readouterr().err


@pytest.mark.parametrize("umask", [0o022, 0o002, 0o077])
def test_new_output_file_follows_the_umask(note, tmp_path, umask):
    out = tmp_path / "o.md"
    old = os.umask(umask)
    try:
        assert main([str(note), "-o", str(out), "--llm", "none"]) == 0
    finally:
        os.umask(old)
    assert out.stat().st_mode & 0o777 == 0o666 & ~umask


def test_file_edited_during_the_run_is_left_alone(note, monkeypatch, capsys):
    from prosefix import engine
    real = engine.process

    def process(*a, **kw):
        r = real(*a, **kw)
        note.write_text(DOC + "Typed while prosefix ran.\n")     # Obsidian autosaves
        return r
    monkeypatch.setattr(engine, "process", process)
    assert main([str(note), "--llm", "none"]) == 2
    assert note.read_text() == DOC + "Typed while prosefix ran.\n"
    assert f"prosefix: {note}: changed during the run; left alone" in capsys.readouterr().err


def test_unwritable_report_is_an_error_not_a_traceback(note, tmp_path, capsys):
    assert main([str(note), "--llm", "none", "--report", str(tmp_path / "no" / "r.md")]) == 2
    assert "cannot write report" in capsys.readouterr().err


def test_unknown_style_is_a_usage_error(note, capsys):
    with pytest.raises(SystemExit) as e:
        main([str(note), "--style", "nope", "--llm", "none"])
    assert e.value.code == 2 and "chicago" in capsys.readouterr().err


def test_output_with_stdin_is_a_usage_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(DOC))
    with pytest.raises(SystemExit) as e:
        main(["-", "-o", str(tmp_path / "out.md"), "--llm", "none"])
    assert e.value.code == 2 and "-o cannot be used with -" in capsys.readouterr().err
    assert not (tmp_path / "out.md").exists()


def test_decisions_are_saved_when_the_run_is_interrupted(tmp_path):
    from prosefix import engine
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text(DOC)

    def process(label, text, settings, endpoint, caches, replay, parallel=4, lt=None, path=None):
        caches.cache.data["k"] = {"word": "color", "choice": "colour"}     # a paid decision
        raise KeyboardInterrupt
    import unittest.mock
    with unittest.mock.patch.object(engine, "process", process):
        assert main([str(p), "--llm", "cached"]) == 130
    assert json.loads((tmp_path / ".prosefix" / "cache.json").read_text()) == {
        "k": {"word": "color", "choice": "colour"}}


def test_detected_variety_is_reported_and_kept(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("The colour scheme and the programme -- finalise the licence.\n")
    assert main([str(p), "--llm", "none"]) == 0
    assert "colour" in p.read_text() and "programme" in p.read_text()
    assert "en-GB (detected)" in capsys.readouterr().out


def test_detected_variety_label_is_on_stderr_for_stdin(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("The colour scheme and the programme -- finalise the licence.\n"))
    assert main(["-", "--llm", "none"]) == 0
    cap = capsys.readouterr()
    assert "en-GB (detected)" in cap.err and "detected" not in cap.out


def test_json_target_source(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("The colour scheme and the programme.\n")
    main([str(p), "--json", "--llm", "none"])
    s = json.loads(capsys.readouterr().out)["files"][0]["settings"]
    assert s["target_source"] == "detected" and s["detected"]["uk"] >= 2


def test_single_file_prints_review_items(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("I had had enough of it.\n")
    main([str(p), "--llm", "none", "--target", "us"])
    cap = capsys.readouterr()
    assert "review —" in cap.err and "[proofix" in cap.err and f"{p}:1:" in cap.err


def test_many_files_hint_instead_of_items(tmp_path, capsys):
    for n in "ab":
        (tmp_path / f"{n}.md").write_text("I had had enough of it.\n")
    main([str(tmp_path), "--llm", "none", "--target", "us"])
    cap = capsys.readouterr()
    assert "review —" not in cap.err + cap.out and "(--changes lists them)" in cap.out


def test_changes_lists_review_after_changes(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("The \"color\" is here. I had had enough of it.\n")     # quotes curl without tools
    main([str(p), "--llm", "none", "--target", "uk", "--changes"])
    err = capsys.readouterr().err
    assert err.index("->") < err.index("review —")


def test_change_line_has_context_window():
    from types import SimpleNamespace as NS
    from prosefix.cli import _change_line
    text = "Everything about the programme , which covers analysis and design and testing."
    start = text.index(" ,")
    c = NS(start=start, end=start + 2, before=" ,", after=",", pass_="proofix", check="C",
           decided_by="rule", reason="")
    line = _change_line("f.md", 1, c, text)
    assert "'programme , which' -> 'programme, which'" in line
    nl = "end of a sentence.\ncolour here and more words"
    s = nl.index("colour")
    c = NS(start=s, end=s + 6, before="colour", after="color", pass_="stylefix", check="C",
           decided_by="rule", reason="")
    # the window stops at a line break on either side (final review, minor 7)
    assert "'colour here and' -> 'color here and'" in _change_line("f.md", 2, c, nl)
    two = "first line ends\nthe the\nnext line"
    s = two.index("the the")
    c = NS(start=s + 3, end=s + 7, before=" the", after="", pass_="proofix", check="C",
           decided_by="rule", reason="")
    assert "'the the' -> 'the'" in _change_line("f.md", 2, c, two)


def test_one_tools_line_and_one_model_line(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    p = tmp_path / "n.md"
    p.write_text("The the end.\n")
    main([str(p), "--llm", "auto", "--target", "us"])
    err = capsys.readouterr().err
    assert err.count("most fixes need Vale and LanguageTool") == 1
    assert "brew install vale languagetool typos-cli" in err
    assert err.count("need a model — prosefix --setup") == 1
    assert "skipped" not in err


def test_llm_none_prints_no_model_line(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    p = tmp_path / "n.md"
    p.write_text("The the end.\n")
    main([str(p), "--llm", "none", "--target", "us"])
    err = capsys.readouterr().err
    assert "need a model" not in err and "most fixes need" in err


def test_quiet_prints_no_tools_model_or_tip(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    p = tmp_path / "n.md"
    p.write_text("The the end.\n")
    main([str(p), "-q", "--target", "us"])
    assert capsys.readouterr().err == ""


def test_first_run_tip_once(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("The color -- here.\n")
    main([str(p), "--llm", "none"])
    assert "tip: prosefix --diff" in capsys.readouterr().err
    main([str(p), "--llm", "none", "-q"])
    assert "tip:" not in capsys.readouterr().err


def test_no_tip_in_check_diff_json_stdin_output(tmp_path, capsys, monkeypatch):
    p = tmp_path / "n.md"
    p.write_text("The color -- here.\n")
    for extra in (["--check"], ["--diff"], ["--json"], ["-o", str(tmp_path / "o.md")]):
        main([str(p), "--llm", "none", *extra])
        assert "tip:" not in capsys.readouterr().err, extra
    monkeypatch.setattr("sys.stdin", io.StringIO("The color -- here.\n"))
    main(["-", "--llm", "none"])
    assert "tip:" not in capsys.readouterr().err


def test_help_opens_plainly(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    head = capsys.readouterr().out.split("\n\n")[1]
    assert head.startswith("prosefix fixes spelling, style, typos and punctuation in Markdown files, in place.")


def test_tip_once_with_llm_none_and_fresh_cache_home(tmp_path, capsys, monkeypatch):
    home = tmp_path / "cachehome"
    monkeypatch.setenv("XDG_CACHE_HOME", str(home))
    p = tmp_path / "n.md"
    p.write_text("The color -- here.\n")
    main([str(p), "--llm", "none"])
    assert "tip: prosefix --diff" in capsys.readouterr().err
    assert (home / "prosefix").is_dir() and not list((home / "prosefix").iterdir())
    p.write_text("The color -- here.\n")
    main([str(p), "--llm", "none"])
    assert "tip:" not in capsys.readouterr().err


def test_single_file_diff_prints_review_lines_to_stderr(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("I had had enough of it.\n")
    main([str(p), "--llm", "none", "--target", "us", "--diff"])
    cap = capsys.readouterr()
    assert "review \u2014" in cap.err and "review" not in cap.out
    main([str(p), "--llm", "none", "--target", "us", "--diff", "-q"])
    assert "review \u2014" not in capsys.readouterr().err


def test_undecided_variety_note_and_json(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("The colour and the flavor -- ok.\n")
    main([str(p), "--llm", "none"])
    out = capsys.readouterr().out
    assert ("no clear variety (1 UK, 1 US words); variety spellings left alone "
            "— set --target or lang:") in out
    assert "colour" in p.read_text()
    p.write_text("The colour and the flavor -- ok.\n")
    main([str(p), "--json", "--llm", "none"])
    s = json.loads(capsys.readouterr().out)["files"][0]["settings"]
    assert s["variety_conversion"] is False and s["target_source"] == "default"


def test_no_evidence_keeps_using_en_us_note(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("Plain words -- only.\n")
    main([str(p), "--llm", "none"])
    assert "no clear variety (0 UK, 0 US words); using en-US" in capsys.readouterr().out
    p.write_text("Plain words -- only.\n")
    main([str(p), "--json", "--llm", "none"])
    assert "variety_conversion" not in json.loads(capsys.readouterr().out)["files"][0]["settings"]


def test_only_typos_missing_gets_its_own_line(note, monkeypatch, capsys):
    from adjudicate import Skipped
    from prosefix import engine
    real = engine.process

    def no_typos(*a, **k):
        r = real(*a, **k)
        r.skipped = [Skipped("known-misspelling fixes", "typos not found", "brew install typos-cli")]
        return r
    monkeypatch.setattr(engine, "process", no_typos)
    main([str(note), "--llm", "none", "--diff"])
    err = capsys.readouterr().err
    assert "prosefix: known-misspelling fixes need typos \u2014 brew install typos-cli" in err
    assert "most fixes need Vale and LanguageTool" not in err


def test_json_alert_spans_its_word_in_output(tmp_path, capsys):
    # LanguageTool's spelling alert names one word: its span lets a plugin mark that word
    # and add it to the dictionary. The dash changes before it shift it in output.
    p = tmp_path / "n.md"
    p.write_text("The color -- I said -- was nice. I had had Stratonovich enough.\n")
    assert main([str(p), "--json", "--target", "us", "--llm", "none"]) == 0
    [f] = json.loads(capsys.readouterr().out)["files"]
    alerts = [i for i in f["review"] if i["kind"] == "alert" and "Stratonovich" in i["message"]]
    if not alerts:
        pytest.skip("LanguageTool isn't installed")
    units = f["output"].encode("utf-16-le")
    assert units[2 * alerts[0]["start"]:2 * alerts[0]["end"]].decode("utf-16-le") == "Stratonovich"


def test_review_items_sorted_by_line(monkeypatch):
    from adjudicate import ReviewItem
    from prosefix import engine
    from prosefix.settings import Settings
    real_style, real_proof = engine.style.fix, engine.proof.fix

    def style_fix(*a, **k):
        r = real_style(*a, **k)
        r.review = [ReviewItem(3, "alert", "style on 3", "S", "stylefix")] + r.review
        return r

    def proof_fix(*a, **k):
        r = real_proof(*a, **k)
        r.review = [ReviewItem(1, "alert", "proof on 1", "P", "proofix"),
                    ReviewItem(2, "alert", "proof on 2", "P", "proofix")] + r.review
        return r
    monkeypatch.setattr(engine.style, "fix", style_fix)
    monkeypatch.setattr(engine.proof, "fix", proof_fix)
    monkeypatch.setenv("PATH", "/nonexistent")
    s = Settings(target="us")
    r = engine.process("t.md", "a\nb\nc\n", s, None, engine.caches_for(s, "off"), replay=False)
    lines = [i.line for i in r.review]
    assert lines == sorted(lines) and [i.message for i in r.review][:3] == [
        "proof on 1", "proof on 2", "style on 3"]


def test_json_input_sha256(note, capsys):
    main([str(note), "--json", "--llm", "none"])
    f = json.loads(capsys.readouterr().out)["files"][0]
    assert f["input_sha256"] == hashlib.sha256(note.read_bytes()).hexdigest()


def test_json_stdin_keeps_crlf_and_hashes_bytes(monkeypatch, capsys):
    raw = b"a\r\nb\r\n"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="ascii"))
    main(["-", "--json", "--llm", "none"])
    f = json.loads(capsys.readouterr().out)["files"][0]
    assert f["input_sha256"] == hashlib.sha256(raw).hexdigest()


def test_json_error_entry_has_no_input_sha256(tmp_path, capsys):
    p = tmp_path / "bad.md"
    p.write_bytes(b"\xff\xfe bad")
    main([str(p), "--json", "--llm", "none"])
    f = json.loads(capsys.readouterr().out)["files"][0]
    assert f["status"] == "error" and "input_sha256" not in f


def test_stdin_not_utf8_is_an_error_result(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"\xff\xfe"), encoding="ascii"))
    assert main(["-", "--json", "--llm", "none"]) == 2
    f = json.loads(capsys.readouterr().out)["files"][0]
    assert f["status"] == "error" and f["reason"].startswith("not UTF-8 text")


def _lines(capsys):
    return [json.loads(x) for x in capsys.readouterr().out.splitlines()]


def test_json_lines_one_line_per_file_then_summary(tmp_path, capsys):
    paths = []
    for name in "ab":
        p = tmp_path / f"{name}.md"
        p.write_text(DOC)
        paths.append(str(p))
    assert main([*paths, "--json-lines", "--llm", "none"]) == 0
    *files, last = _lines(capsys)
    assert len(files) == 2 and all(f["type"] == "file" for f in files)
    assert sorted(f["path"] for f in files) == sorted(paths)
    assert last["type"] == "summary" and last["schema"] == 1 and last["prosefix"] == __version__
    assert all(Path(p).read_text() == DOC for p in paths)


def test_json_lines_missing_path_is_an_error_line(note, tmp_path, capsys):
    gone = str(tmp_path / "gone.md")
    assert main([str(note), gone, "--json-lines", "--llm", "none"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    lines = [json.loads(x) for x in captured.out.splitlines()]
    [err] = [x for x in lines if x.get("path") == gone]
    assert list(err) == ["type", "path", "status", "reason", "settings"]
    assert err["status"] == "error" and err["reason"] == "no such file"


def test_json_lines_stdin(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(DOC.encode()), encoding="utf-8"))
    assert main(["-", "--stdin-filename", "x.md", "--json-lines", "--llm", "none"]) == 0
    f, last = _lines(capsys)
    assert f["type"] == "file" and f["path"] == "x.md" and last["type"] == "summary"


def test_json_lines_report_keeps_the_order_of_the_paths(tmp_path, capsys, monkeypatch):
    import threading
    from prosefix import engine
    process, b_done = engine.process, threading.Event()

    def b_first(label, *a, **kw):                  # a finishes only after b
        if label.endswith("a.md"):
            b_done.wait(5)
        result = process(label, *a, **kw)
        if label.endswith("b.md"):
            b_done.set()
        return result

    monkeypatch.setattr(engine, "process", b_first)
    paths = []
    for name in "ab":
        (tmp_path / f"{name}.md").write_text(DOC)
        paths.append(str(tmp_path / f"{name}.md"))
    report = tmp_path / "r.md"
    assert main([*paths, "--json-lines", "--llm", "none", "-j", "2", "--report", str(report)]) == 0
    assert [f.get("path") for f in _lines(capsys)][:2] == paths[::-1]
    assert [line[3:] for line in report.read_text().splitlines() if line.startswith("## ")] == paths


def test_json_lines_unwritable_report_exits_2(note, tmp_path, capsys):
    assert main([str(note), "--json-lines", "--llm", "none",
                 "--report", str(tmp_path / "no" / "r.md")]) == 2
    captured = capsys.readouterr()
    assert "cannot write report" in captured.err
    assert [x["type"] for x in map(json.loads, captured.out.splitlines())] == ["file", "summary"]


def test_json_lines_excludes_other_output_modes(note):
    with pytest.raises(SystemExit) as e:
        main([str(note), "--json-lines", "--diff"])
    assert e.value.code == 2


# Questions: review items with options -----------------------------------------------------

needs_vale = pytest.mark.skipif(not shutil.which("vale"), reason="needs vale (stylefix's ambiguous words)")
QUESTION_NOTE = "---\ntitle: Gauges\n---\n\U0001F600 The meter is broken.\n"


def _questions(entry):
    return [i for i in entry["review"] if "options" in i]


@needs_vale
def test_json_question_offsets_point_into_output(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text(QUESTION_NOTE)
    assert main([str(p), "--json", "--target", "uk", "--llm", "cached"]) == 0
    [f] = json.loads(capsys.readouterr().out)["files"]
    [q] = [q for q in _questions(f) if q["check"] == "ambiguous"]
    units = f["output"].encode("utf-16-le")
    assert units[2 * q["start"]:2 * q["end"]].decode("utf-16-le") == "meter"
    assert set(q["options"]) == {"metre", "meter"} and q["suggestion"] is None
    assert len(q["key"]) == 24 and int(q["key"], 16) >= 0
    assert list(q)[:5] == ["pass", "line", "kind", "check", "message"]
    assert q["explain"] and list(q)[-3:] == ["reason", "explain", "key"]
    assert all("key" not in i for i in f["review"] if "options" not in i)

    p.write_text(f["output"])
    main([str(p), "--json", "--target", "uk", "--llm", "cached"])
    [again] = json.loads(capsys.readouterr().out)["files"]
    assert again["status"] == "unchanged"
    assert sorted(q["key"] for q in _questions(again)) == sorted(q["key"] for q in _questions(f))


def test_json_question_without_explain_leaves_it_out():
    from adjudicate import ReviewItem
    item = ReviewItem(1, "question", "Which?", check="c", pass_="stylefix", start=0, end=1,
                      options=("a", "b"), key="k", explain="")
    q = jsonout._review_item(item, "a", jsonout.utf16_offsets("a"))
    assert "explain" not in q and list(q)[-2:] == ["reason", "key"]


def _question(word="monday", options=("Monday", "Mondays", "money", "today"), reason="no model configured",
              start=3):
    from adjudicate import ReviewItem
    return ReviewItem(1, "undecided", f"'{word}': {reason}", check="spelling", pass_="proofix",
                      start=start, end=None if start is None else start + len(word), options=options,
                      reason=reason, key="k")


@pytest.mark.parametrize("options, message", [
    (("Monday", "Mondays", "money", "today"), "Keep 'monday', or change it to 'Monday', 'Mondays', 'money' or 'today'?"),
    (("Monday",), "Keep 'monday', or change it to 'Monday'?"),
    (("monday", "Monday"), "Keep 'monday', or change it to 'Monday'?"),     # the word itself isn't repeated
])
def test_json_question_message_is_a_question(options, message):
    q = jsonout._review_item(_question(options=options), "on monday.", jsonout.utf16_offsets("on monday."))
    assert q["message"] == message


def test_json_question_without_a_place_still_asks():
    q = jsonout._review_item(_question(start=None), "on monday.", [])
    assert q["message"] == "Keep it, or change it to 'Monday', 'Mondays', 'money' or 'today'?"


def test_json_model_error_is_in_the_summary_once():
    from types import SimpleNamespace
    detail = 'custom returned HTTP 500: {"error": "Cannot connect to host dgx-vllm:8000"}'
    review = [_question(reason=f"model error: {detail}"), _question(word="licence", options=("license",),
                                                                    reason=f"model error: {detail}")]
    results = [SimpleNamespace(status="unchanged", review=review)]
    assert jsonout.model_error(results) == detail
    assert {jsonout._review_item(i, "on monday.", jsonout.utf16_offsets("on monday."))["reason"] for i in review} == {"model error"}
    ep = SimpleNamespace(url="http://h/v1", model="m", sources={"url": "config"})
    assert jsonout.summary(ep, [], detail)["endpoint"] == {"url": "http://h/v1", "model": "m",
                                                          "source": "config", "error": detail}
    assert jsonout.summary(ep, [])["endpoint"]["error"] is None
    assert jsonout.summary(None, [], detail)["endpoint"] is None


@needs_vale
def test_json_plain_and_cached_runs_ask_the_same_questions(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text(QUESTION_NOTE)
    keys = []
    for llm in ([], ["--llm", "cached"]):
        main([str(p), "--json", "--target", "uk", *llm])
        [f] = json.loads(capsys.readouterr().out)["files"]
        keys.append(sorted(q["key"] for q in _questions(f)))
    assert keys[0] and keys[0] == keys[1]


@needs_vale
def test_users_answer_is_labelled_user(tmp_path, capsys):
    from adjudicate import Cache
    (tmp_path / "prosefix.toml").write_text("")         # the project cache: .prosefix/cache.json
    p = tmp_path / "n.md"
    p.write_text(QUESTION_NOTE)
    main([str(p), "--json", "--target", "uk", "--llm", "cached"])
    [f] = json.loads(capsys.readouterr().out)["files"]
    [q] = [q for q in _questions(f) if q["check"] == "ambiguous"]
    cache = Cache(tmp_path / ".prosefix" / "cache.json")
    cache.put_user(q["key"], "metre")
    cache.save()
    main([str(p), "--json", "--target", "uk", "--llm", "cached"])
    [f] = json.loads(capsys.readouterr().out)["files"]
    assert "The metre is broken." in f["output"]
    [c] = [c for c in f["changes"] if c["after"] == "metre"]
    assert (c["decided_by"], c["reason"]) == ("user", "your answer")
    assert q["key"] not in [x["key"] for x in _questions(f)]
    main([str(p), "--changes", "--target", "uk", "--llm", "cached"])
    [line] = [l for l in capsys.readouterr().err.splitlines() if "metre" in l]
    assert "[stylefix ambiguous, user, your answer]" in line


def _have_lt():
    return shutil.which("languagetool") or shutil.which("languagetool-commandline")


@pytest.mark.skipif(not _have_lt(), reason="needs languagetool")
def test_json_question_asked_once_per_key(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PROSEFIX_NO_LT_SERVER", "1")    # LanguageTool's command line reports "I has" twice
    p = tmp_path / "n.md"
    p.write_text("I has a apple and there going home.\n")
    main([str(p), "--json", "--target", "us", "--llm", "cached"])
    [f] = json.loads(capsys.readouterr().out)["files"]
    keys = [q["key"] for q in _questions(f)]
    assert keys and len(keys) == len(set(keys))


@needs_vale
@pytest.mark.skipif(not _have_lt(), reason="needs languagetool")
def test_json_one_question_per_span_stylefix_first(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("We need a license to practice here.\n")
    main([str(p), "--json", "--target", "uk", "--llm", "cached"])
    [f] = json.loads(capsys.readouterr().out)["files"]
    units = f["output"].encode("utf-16-le")
    on_license = [q for q in _questions(f) if q.get("start") is not None
                  and units[2 * q["start"]:2 * q["end"]].decode("utf-16-le") == "license"]
    assert [q["pass"] for q in on_license] == ["stylefix"]


@needs_vale
def test_json_output_is_what_a_write_gives(tmp_path, capsys):
    # Without a model, a capitalised swap is a question when an answer can be stored
    # (--llm none included), and is applied under --no-cache. --json and a write agree.
    p = tmp_path / "n.md"
    outputs = {}
    for flags in (["--llm", "auto"], ["--llm", "none"], ["--llm", "none", "--no-cache"]):
        p.write_text("We like the Color of it.\n")
        main([str(p), "--json", "--target", "uk", *flags])
        [f] = json.loads(capsys.readouterr().out)["files"]
        main([str(p), "--target", "uk", *flags, "-q"])
        assert p.read_text() == f["output"]
        outputs[" ".join(flags)] = (f["output"], [q["check"] for q in _questions(f)])
    assert outputs == {"--llm auto": ("We like the Color of it.\n", ["capitalized"]),
                       "--llm none": ("We like the Color of it.\n", ["capitalized"]),
                       "--llm none --no-cache": ("We like the Colour of it.\n", [])}


def test_settings_reports_each_notes_target_and_guide_without_running(tmp_path, capsys, monkeypatch):
    def no_model(*a, **k):
        raise AssertionError("--settings must not look for a model")
    monkeypatch.setattr("prosefix.cli.resolve_endpoint", no_model)
    monkeypatch.setattr("prosefix.engine.process", no_model)
    (tmp_path / "prosefix.toml").write_text("")
    (tmp_path / "us.md").write_text("The color of it.\n")
    (tmp_path / "uk.md").write_text("The colour of the programme in the centre.\n")
    (tmp_path / "ap.md").write_text("---\nprosefix: {style: ap}\n---\nText.\n")
    (tmp_path / "off.md").write_text("---\nprosefix: off\n---\nText.\n")
    assert main(["--settings", "--json", str(tmp_path), str(tmp_path / "nope.md")]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == 1 and doc["prosefix"] == __version__
    got = {Path(f["path"]).name: f for f in doc["files"]}
    assert set(got["us.md"]) == {"path", "status", "reason", "settings"}
    s = got["uk.md"]["settings"]
    assert (s["target"], s["target_source"], s["style"], s["guide"], s["style_source"]) == (
        "uk", "detected", None, "oxford", "default")
    assert (got["ap.md"]["settings"]["guide"], got["ap.md"]["settings"]["style_source"]) == ("ap", "front matter")
    assert got["us.md"]["status"] == "ok" and got["us.md"]["settings"]["guide"] == "chicago"
    assert (got["off.md"]["status"], got["off.md"]["reason"]) == ("skipped", "prosefix: off")
    assert got["nope.md"]["status"] == "error"
    assert main(["--settings", "--json", "--target", "uk", str(tmp_path / "us.md")]) == 0
    [f] = json.loads(capsys.readouterr().out)["files"]
    assert (f["settings"]["target"], f["settings"]["target_source"], f["settings"]["guide"]) == ("uk", "flag", "oxford")


def test_settings_in_a_terminal(tmp_path, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    (tmp_path / "uk.md").write_text("The colour of the programme in the centre.\n")
    assert main(["--settings", str(tmp_path / "uk.md")]) == 0
    out = capsys.readouterr().out
    assert out == f"{tmp_path / 'uk.md'}: uk (detected), oxford (default for uk), voice plain (default)\n"


def test_settings_in_a_terminal_show_the_voice_and_conventions(tmp_path, capsys):
    (tmp_path / "prosefix.toml").write_text('serial_comma = "never"\n')
    (tmp_path / "essay.md").write_text("---\nprosefix: {voice: own}\n---\n"
                                       "The colour of the programme in the centre.\n")
    assert main(["--settings", str(tmp_path / "essay.md")]) == 0
    assert capsys.readouterr().out == (f"{tmp_path / 'essay.md'}: uk (detected), oxford (default for uk), "
                                       "voice own (front matter), serial_comma never\n")


def test_settings_json_reports_voice_and_conventions(tmp_path, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    (tmp_path / "n.md").write_text("Text.\n")
    assert main(["--settings", "--json", str(tmp_path / "n.md")]) == 0
    s = json.loads(capsys.readouterr().out)["files"][0]["settings"]
    assert set(s) == {"target", "style", "only", "skip", "target_source", "guide", "style_source",
                      "voice", "voice_source", "detected"}
    assert (s["voice"], s["voice_source"]) == ("plain", "default")
    assert main(["--settings", "--json", "--voice", "own", "--numbers", "numerals",
                 str(tmp_path / "n.md")]) == 0
    s = json.loads(capsys.readouterr().out)["files"][0]["settings"]
    assert (s["voice"], s["voice_source"], s["conventions"]) == ("own", "flag", {"numbers": "numerals"})


def test_an_unknown_voice_flag_is_a_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        main(["--settings", "--voice", "nope", str(tmp_path)])
    assert e.value.code == 2 and "invalid choice: 'nope'" in capsys.readouterr().err


def test_json_settings_name_the_guide(tmp_path, capsys):
    p = tmp_path / "n.md"
    p.write_text("Text.\n")
    main([str(p), "--json", "--llm", "none", "--no-cache"])
    s = json.loads(capsys.readouterr().out)["files"][0]["settings"]
    assert (s["guide"], s["style_source"]) == ("chicago", "default")


def test_keyboard_characters_from_front_matter(tmp_path, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    note = tmp_path / "n.md"
    note.write_text("---\nprosefix: {characters: keyboard}\n---\n"
                    "He said “it works” – pages 5-6 – and it's fine.\n")
    assert main(["--llm", "none", "--only", "style", "--target", "us", str(note)]) == 0
    assert note.read_text().endswith('He said "it works"---pages 5--6---and it\'s fine.\n')


@pytest.mark.parametrize("flag", [["--characters", "keyboard"], ["--quote-marks", "straight"]])
def test_keyboard_characters_flag_and_its_old_name(tmp_path, flag):
    (tmp_path / "prosefix.toml").write_text("")
    note = tmp_path / "n.md"
    note.write_text("He said “it works” -- and it's fine.\n")
    assert main(["--llm", "none", "--only", "style", "--target", "us", *flag, str(note)]) == 0
    assert note.read_text() == 'He said "it works"---and it\'s fine.\n'


def test_straight_quote_marks_from_front_matter(tmp_path, capsys):
    # The convention's 0.6.0 name, still read.
    (tmp_path / "prosefix.toml").write_text("")
    note = tmp_path / "n.md"
    note.write_text("---\nprosefix: {quote_marks: straight}\n---\n"
                    "He said “it works” and it's fine.\n")
    assert main(["--llm", "none", "--only", "style", "--target", "us", str(note)]) == 0
    assert note.read_text().endswith('He said "it works" and it\'s fine.\n')


OXFORD = "We will organize and realize it, analyse it and advertise it.\n"
ISE = "We will organise and realise it, analyse it and advertise it.\n"


@needs_vale    # stylefix's word list catches realise and analyze; Vale's rules catch advertize
@pytest.mark.parametrize("flags, expected", [
    ([], OXFORD),                                    # the Oxford guide, the UK default, uses Oxford spelling
    (["--style", "guardian"], ISE),
    (["--uk-spelling", "ise"], ISE),
    (["--style", "guardian", "--uk-spelling", "oxford"], OXFORD),
])
def test_uk_spelling_is_the_guides_unless_the_note_sets_it(tmp_path, flags, expected):
    # Oxford spelling is a word list, not a swap of endings: -ize where the suffix is
    # Greek, but analyse and advertise keep their s.
    (tmp_path / "prosefix.toml").write_text("")
    note = tmp_path / "n.md"
    note.write_text("We will organize and realise it, analyze it and advertize it.\n")
    assert main(["--llm", "none", "--only", "style", "--target", "uk", *flags, str(note)]) == 0
    assert note.read_text() == expected

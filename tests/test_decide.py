"""prosefix --decide: answers to questions, stored in the cache a note's path resolves to."""

import io
import json
import os
import shutil
from pathlib import Path

import pytest

from prosefix.cli import main

needs_vale = pytest.mark.skipif(not shutil.which("vale"), reason="needs vale (stylefix's ambiguous words)")
needs_lt = pytest.mark.skipif(not (shutil.which("languagetool") or shutil.which("languagetool-commandline")),
                              reason="needs languagetool")


def decide(monkeypatch, capsys, doc) -> tuple[int, dict]:
    monkeypatch.setattr("sys.stdin", io.StringIO(doc if isinstance(doc, str) else json.dumps(doc)))
    code = main(["--decide"])
    return code, json.loads(capsys.readouterr().out)


def run_json(path: Path, capsys, *flags, llm="cached") -> dict:
    main([str(path), "--json", "--target", "uk", "--llm", llm, *flags])
    [f] = json.loads(capsys.readouterr().out)["files"]
    return f


def questions(f: dict) -> list[dict]:
    return [i for i in f["review"] if "options" in i]


def word(f: dict, q: dict) -> str:
    units = f["output"].encode("utf-16-le")           # offsets count UTF-16 code units
    return units[2 * q["start"]:2 * q["end"]].decode("utf-16-le")


def asked_on(f: dict, text: str) -> list[dict]:
    """The questions whose span overlaps the first `text` in the output (ASCII only)."""
    start = f["output"].index(text)
    return [q for q in questions(f) if q["start"] < start + len(text) and start < q["end"]]


def answer(path: Path, f: dict, q: dict, choice) -> dict:
    """A decision as the plugin sends it: word, options, start and end copied from the question."""
    return {"path": str(path), "key": q["key"], "choice": choice, "word": word(f, q),
            "options": q["options"], "start": q["start"], "end": q["end"]}


def user_cache() -> Path:
    return Path(os.environ["XDG_CACHE_HOME"]) / "prosefix" / "cache.json"


def test_decisions_go_to_the_cache_each_path_resolves_to(tmp_path, monkeypatch, capsys):
    proj = tmp_path / "vault"
    proj.mkdir()
    (proj / "prosefix.toml").write_text("")
    loose = tmp_path / "loose" / "notes.md"
    code, out = decide(monkeypatch, capsys, {"decisions": [
        {"path": str(proj / "essay.md"), "key": "k1", "choice": "licence",
         "word": "license", "options": ["licence", "license"]},
        {"path": str(proj / "essay.md"), "key": "k2", "choice": "KEEP"},
        {"path": str(loose), "key": "k3", "choice": {"text": "licensed"}}]})
    project_cache = proj.resolve() / ".prosefix" / "cache.json"
    assert (code, out) == (0, {"written": 3, "forgotten": 0, "keys": ["k1", "k2", "k3"],
                               "caches": [str(project_cache), str(user_cache())]})
    data = json.loads(project_cache.read_text())
    assert data["k1"]["decided_by"] == "user" and data["k1"]["choice"] == "licence"
    assert data["k1"]["word"] == "license" and data["k1"]["options"] == ["licence", "license"]
    assert data["k1"]["path"] == str((proj / "essay.md").resolve()) and data["k1"]["pending"] is True
    assert data["k2"]["choice"] == "KEEP" and "options" not in data["k2"]
    [k3] = json.loads(user_cache().read_text()).values()
    assert (k3["choice"], k3["decided_by"], k3["path"]) == ("licensed", "user", str(loose.resolve()))
    code, out = decide(monkeypatch, capsys, {"decisions": [
        {"path": str(loose), "key": "k4", "choice": "a"}, {"path": str(loose), "key": "k4", "choice": "b"}]})
    assert out["written"] == 1 and json.loads(user_cache().read_text())["k4"]["choice"] == "b"


@pytest.mark.parametrize("doc", [
    "not json",
    "[]",
    '{"answers": []}',
    {"decisions": {}},
    {"decisions": ["k"]},
    {"decisions": [{"path": "/n.md", "choice": "a"}]},
    {"decisions": [{"path": "", "key": "k", "choice": "a"}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "start": 3}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "start": 5, "end": 3}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "start": True, "end": 3}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "start": -1, "end": 3}]},
    {"decisions": [{"path": "/n.md", "key": 3, "choice": "a"}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": ""}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": ["a"]}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": {"text": ""}}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "word": 1}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "options": "a"}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "options": None}]},
    {"decisions": [{"path": "/n.md", "key": "k", "choice": "a", "options": ["a", 2]}]},
])
def test_malformed_input_writes_nothing(tmp_path, monkeypatch, capsys, doc):
    if isinstance(doc, dict) and isinstance(doc["decisions"], list):     # one good decision first
        doc = {"decisions": [{"path": str(tmp_path / "a.md"), "key": "ok", "choice": "x"},
                             *doc["decisions"]]}
    code, out = decide(monkeypatch, capsys, doc)
    assert code == 2 and list(out) == ["error"] and out["error"]
    assert not user_cache().exists()


def test_settings_error_is_reported(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text('cache = "../outside.json"\n')
    code, out = decide(monkeypatch, capsys, {"decisions": [
        {"path": str(tmp_path / "n.md"), "key": "k", "choice": "a"}]})
    assert code == 2 and "cache" in out["error"]


@pytest.mark.parametrize("extra", [["n.md"], ["--json"], ["--json-lines"], ["--diff"], ["--check"],
                                   ["-o", "x.md"], ["--stdin-filename", "a.md"], ["--strict"],
                                   ["--target", "uk"], ["--style", "chicago"], ["--only", "style"],
                                   ["--skip", "typos"], ["--llm", "cached"], ["--setup"],
                                   ["--check-endpoint"], ["--doctor"], ["-q"]])
def test_decide_takes_no_paths_or_output_mode(extra, capsys):
    with pytest.raises(SystemExit) as e:
        main(["--decide", *extra])
    assert e.value.code == 2


@needs_vale
def test_round_trip(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("The meter is broken.\n")
    [q] = [q for q in questions(run_json(p, capsys)) if q["check"] == "ambiguous"]
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": q["key"], "choice": "metre"}]})[0] == 0
    f = run_json(p, capsys)
    assert "The metre is broken." in f["output"]
    assert q["key"] not in [x["key"] for x in questions(f)]


@needs_vale
@needs_lt
def test_answer_carried_over_when_another_answer_changes_its_key(tmp_path, monkeypatch, capsys):
    # Answering stylefix's "license" changes the sentence proofix sees, so the key
    # of proofix's "has" question changes and its stored answer is not found.
    monkeypatch.setenv("PROSEFIX_NO_LT_SERVER", "1")
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("I has a license for the programme.\n")
    f = run_json(p, capsys)
    asked = {word(f, q): q for q in questions(f)}
    answers = {"license": "licence", "has": "have"}
    assert {asked[w]["pass"] for w in answers} == {"stylefix", "proofix"}
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": asked[w]["key"], "choice": c, "word": w, "options": asked[w]["options"]}
        for w, c in answers.items()]})[0] == 0
    f = run_json(p, capsys)
    assert "I have a licence for the" in f["output"]
    assert asked_on(f, "licence") == asked_on(f, "have") == []
    data = json.loads((tmp_path / ".prosefix" / "cache.json").read_text())
    assert not [e for e in data.values() if e.get("pending")]


@needs_vale
def test_used_answer_is_not_carried_to_a_question_elsewhere(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("We need a license here.\n\nThe license is old.\n")
    f = run_json(p, capsys)
    first, second = [q for q in questions(f) if word(f, q) == "license"]
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": first["key"], "choice": "licence", "word": "license",
         "options": first["options"]}]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == "We need a licence here.\n\nThe license is old.\n"
    assert [q["key"] for q in questions(f) if word(f, q) == "license"] == [second["key"]]
    data = json.loads((tmp_path / ".prosefix" / "cache.json").read_text())
    assert second["key"] not in data and "pending" not in data[first["key"]]


@needs_vale
def test_word_an_answer_put_in_is_not_asked_about(tmp_path, monkeypatch, capsys):
    # stylefix asks about "licence" as well as "license": once the user has
    # chosen "licence", that question is settled, now and in later runs.
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("We need a license here.\n")
    [q] = [q for q in questions(run_json(p, capsys)) if q["check"] == "ambiguous"]
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": q["key"], "choice": "licence", "word": "license",
         "options": q["options"]}]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == "We need a licence here.\n" and asked_on(f, "licence") == []
    p.write_text(f["output"])
    again = run_json(p, capsys)
    assert again["status"] == "unchanged" and asked_on(again, "licence") == []


@needs_vale
def test_keep_answer_settles_nothing_else(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("We need a license here.\n\nThe license is old.\n")
    f = run_json(p, capsys)
    first, second = [q for q in questions(f) if word(f, q) == "license"]
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": first["key"], "choice": "KEEP", "word": "license",
         "options": first["options"]}]})[0] == 0
    f = run_json(p, capsys)
    # proofix may now ask its own question on the first span; stylefix asks only the second
    assert [q["key"] for q in questions(f) if q["pass"] == "stylefix"] == [second["key"]]


@needs_vale
@needs_lt
def test_keep_answer_settles_the_other_question_on_its_place(tmp_path, monkeypatch, capsys):
    # British "license" is a verb. Keeping it over stylefix's "licence" must not make
    # LanguageTool ask whether "license" should be "licence" on the same word.
    monkeypatch.setenv("PROSEFIX_NO_LT_SERVER", "1")
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("The team received the license on Monday.\n\nThe license is old.\n")
    f = run_json(p, capsys)
    first, second = [q for q in questions(f) if word(f, q) == "license"]
    assert decide(monkeypatch, capsys, {"decisions": [answer(p, f, first, "license")]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == p.read_text()
    assert asked_on(f, "license") == []                  # the first "license": nothing asked
    assert second["key"] in [q["key"] for q in questions(f)]
    again = run_json(p, capsys)
    assert asked_on(again, "license") == []


@needs_vale
@needs_lt
def test_applied_answer_settles_the_other_question_on_its_place(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PROSEFIX_NO_LT_SERVER", "1")
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("The team received the licence on Monday.\n")
    f = run_json(p, capsys)
    [q] = [q for q in questions(f) if word(f, q) == "licence"]
    assert decide(monkeypatch, capsys, {"decisions": [answer(p, f, q, "license")]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == "The team received the license on Monday.\n"
    assert asked_on(f, "license") == []
    p.write_text(f["output"])
    again = run_json(p, capsys)
    assert again["status"] == "unchanged" and asked_on(again, "license") == []


@needs_lt
def test_answer_that_capitalises_a_word_applies(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PROSEFIX_NO_LT_SERVER", "1")
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    # "french" is a question ("to french" is a verb); "monday" would be capitalized outright
    p.write_text("She speaks french at home.\n")
    f = run_json(p, capsys)
    [q] = [q for q in questions(f) if word(f, q) == "french"]
    assert decide(monkeypatch, capsys, {"decisions": [answer(p, f, q, "French")]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == "She speaks French at home.\n"
    assert [c["decided_by"] for c in f["changes"]] == ["user"]


@needs_vale
def test_none_applies_answers_and_asks_as_cached_does(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("The meter is broken. We packed tents, stoves and maps.\n")
    none, cached = run_json(p, capsys, llm="none"), run_json(p, capsys)
    assert none["output"] == cached["output"]
    assert [q["key"] for q in questions(none)] == [q["key"] for q in questions(cached)] != []
    [q] = [q for q in questions(none) if q["check"] == "ambiguous"]
    assert decide(monkeypatch, capsys, {"decisions": [answer(p, none, q, "metre")]})[0] == 0
    none = run_json(p, capsys, llm="none")
    assert "The metre is broken." in none["output"]
    assert [c["decided_by"] for c in none["changes"]] == ["user"]
    assert none["output"] == run_json(p, capsys)["output"]


@needs_vale
def test_none_ignores_the_models_answers(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("The meter is broken.\n")
    [q] = [q for q in questions(run_json(p, capsys)) if q["check"] == "ambiguous"]
    cache = tmp_path / ".prosefix" / "cache.json"
    cache.parent.mkdir()
    cache.write_text(json.dumps({q["key"]: {"word": "meter", "choice": "metre", "confidence": 0.9,
                                            "reason": "a length", "context": ""}}))
    assert "The metre is broken." in run_json(p, capsys)["output"]
    none = run_json(p, capsys, llm="none")
    assert none["output"] == "The meter is broken.\n"
    assert q["key"] in [x["key"] for x in questions(none)]
    assert json.loads(cache.read_text())[q["key"]]["choice"] == "metre"      # never rewritten


@needs_vale
def test_question_open_before_the_answer_is_not_settled(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("We need a license here.\n\nThe licence is old.\n")
    f = run_json(p, capsys)
    [answered] = [q for q in questions(f) if word(f, q) == "license"]
    [other] = [q for q in questions(f) if word(f, q) == "licence"]
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": answered["key"], "choice": "licence", "word": "license",
         "options": answered["options"]}]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == "We need a licence here.\n\nThe licence is old.\n"
    assert asked_on(f, "licence") == []                  # raised by the answer: settled
    assert [q["key"] for q in questions(f) if word(f, q) == "licence"] == [other["key"]]


@needs_vale
def test_a_pending_answer_gets_one_chance(tmp_path, monkeypatch, capsys):
    # A stale answer matches two open questions, so it moves to neither. Once the
    # user answers one of them, it must not move to the other in a later run.
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("We need a license here.\n\nThe license is old.\n")
    f = run_json(p, capsys)
    first, second = [q for q in questions(f) if word(f, q) == "license"]
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": "stale", "choice": "licence", "word": "license",
         "options": first["options"]}]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == p.read_text()
    assert decide(monkeypatch, capsys, {"decisions": [
        {"path": str(p), "key": first["key"], "choice": "KEEP", "word": "license",
         "options": first["options"]}]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == p.read_text()
    assert second["key"] in [q["key"] for q in questions(f)]



@needs_vale
def test_models_answer_survives_an_answer_in_the_next_sentence(tmp_path, monkeypatch, capsys):
    # An item's key hashes its sentence and the sentences beside it. Answering "meter"
    # changes the key of "program" next to it; the model's answer for "program", used
    # earlier in the same call, must still stand, not come back as a question.
    from adjudicate.context import sentence_context
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("The meter is broken. The program starts now.\n")
    f = run_json(p, capsys)
    meter = next(q for q in questions(f) if word(f, q) == "meter")
    program = next(q for q in questions(f) if word(f, q) == "program")
    cache = tmp_path / ".prosefix" / "cache.json"
    cache.parent.mkdir()
    s, e = f["output"].index("program"), f["output"].index("program") + 7
    cache.write_text(json.dumps({program["key"]: {
        "word": "program", "choice": "program", "confidence": 1.0, "reason": "software",
        "context": sentence_context(f["output"], s, e)}}))
    f = run_json(p, capsys)
    assert asked_on(f, "program") == []
    assert decide(monkeypatch, capsys, {"decisions": [answer(p, f, meter, "metre")]})[0] == 0
    f = run_json(p, capsys)
    assert f["output"] == "The metre is broken. The program starts now.\n"
    assert asked_on(f, "program") == []
    p.write_text(f["output"])
    assert asked_on(run_json(p, capsys), "program") == []          # stored under its new key


def _quote_change(p, capsys):
    f = run_json(p, capsys, "--target", "us")
    [c] = [c for c in f["changes"] if c["before"] == '"hi"' or c["before"] == '"']
    return f, c


def keep_of(p, c) -> dict:
    return {"path": str(p), "keep": {k: c[k] for k in ("check", "before", "after", "start", "end")}}


def test_a_kept_change_stays_undone(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text('He said "hi" today.\n')
    f, c = _quote_change(p, capsys)          # the plugin applied it, then the user undid it: the text is as before
    code, out = decide(monkeypatch, capsys, {"decisions": [keep_of(p, c)]})
    assert code == 0 and out["written"] == 1 and len(out["keys"]) == 1
    f = run_json(p, capsys, "--target", "us")
    assert f["status"] == "unchanged" and f["changes"] == [] and f["output"] == p.read_text()
    # the place is found again after the note changes above it
    p.write_text('A new first line.\n\nHe said "hi" today.\n')
    f = run_json(p, capsys, "--target", "us")
    assert '"hi"' in f["output"] and f["changes"] == []
    # the same keep sent again has the same key; forgetting it lets the change happen again
    assert decide(monkeypatch, capsys, {"decisions": [keep_of(p, {**c, "start": c["start"] + 19,
                                                                  "end": c["end"] + 19})]})[1]["keys"] != out["keys"]
    code, gone = decide(monkeypatch, capsys, {"decisions": [{"path": str(p), "forget": k}
                                                            for k in json.loads((tmp_path / ".prosefix" / "cache.json").read_text())]})
    assert code == 0 and gone["forgotten"] == 2
    assert run_json(p, capsys, "--target", "us")["output"] == 'A new first line.\n\nHe said “hi” today.\n'


def test_keep_key_is_stable_and_keys_follow_the_decisions(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text('He said "hi" today.\n')
    _, c = _quote_change(p, capsys)
    batch = {"decisions": [{"path": str(p), "key": "k1", "choice": "a"}, keep_of(p, c),
                           {"path": str(p), "forget": "nope"}]}
    code, out = decide(monkeypatch, capsys, batch)
    assert code == 0 and out["keys"][0] == "k1" and out["keys"][2] == "nope"
    assert (out["written"], out["forgotten"]) == (2, 0)
    assert decide(monkeypatch, capsys, batch)[1]["keys"] == out["keys"]
    data = json.loads((tmp_path / ".prosefix" / "cache.json").read_text())
    assert data[out["keys"][1]]["keep"] == {k: c[k] for k in ("check", "before", "after")}
    assert decide(monkeypatch, capsys, {"decisions": [{"path": str(p), "forget": "k1"}]})[1]["forgotten"] == 1
    assert "k1" not in json.loads((tmp_path / ".prosefix" / "cache.json").read_text())


@pytest.mark.parametrize("keep", [
    {"check": "punctuation", "before": "nope", "after": "x", "start": 8, "end": 12},     # not the text there
    {"check": "punctuation", "before": '"hi"', "after": "x", "start": 8},                  # no end
    {"check": "punctuation", "before": '"hi"', "start": 8, "end": 12},                     # no after
])
def test_a_keep_that_does_not_fit_the_note_is_refused(tmp_path, monkeypatch, capsys, keep):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text('He said "hi" today.\n')
    code, out = decide(monkeypatch, capsys, {"decisions": [{"path": str(p), "keep": keep}]})
    assert code == 2 and "error" in out and not (tmp_path / ".prosefix" / "cache.json").exists()


def test_serial_comma_pick_in_the_own_voice_is_asked_then_answered(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosefix.toml").write_text("")
    p = tmp_path / "n.md"
    p.write_text("We bought apples, pears and plums.\n")
    flags = ("--target", "us", "--voice", "own")
    [q] = questions(run_json(p, capsys, *flags, llm="none"))
    cache = tmp_path / ".prosefix" / "cache.json"
    cache.parent.mkdir()
    cache.write_text(json.dumps({q["key"]: {"word": word(run_json(p, capsys, *flags, llm="none"), q),
                                            "choice": q["options"][0], "confidence": 0.9,
                                            "reason": "a list of three", "context": ""}}))
    f = run_json(p, capsys, *flags)
    [q] = questions(f)
    assert q["suggestion"] == "We bought apples, pears, and plums"
    assert f["output"] == "We bought apples, pears and plums.\n"          # asked, not applied
    assert decide(monkeypatch, capsys, {"decisions": [answer(p, f, q, q["options"][0])]})[0] == 0
    f = run_json(p, capsys, *flags)
    assert f["output"] == "We bought apples, pears, and plums.\n"
    assert questions(f) == []

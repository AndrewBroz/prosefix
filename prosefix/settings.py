"""Settings for one file: built-in defaults < settings files < front matter < flags.

Every settings file from the note's folder up to the topmost one applies. The nearer
file wins key by key."""

from __future__ import annotations

import functools
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PASSES = ("style", "proof")
STYLE_TIERS = ("variety", "guide", "ambiguous", "numbers", "serial-comma", "abbreviations", "punctuation")
PROOF_TIERS = ("hygiene", "mechanical", "basics", "typos", "adjudicated", "capitals", "confusables",
               "compounds", "commas")
TIERS = STYLE_TIERS + PROOF_TIERS
SETTINGS_FILES = ("prosefix.toml", ".prosefix.toml")
FRONT = re.compile(r"\A\ufeff?---\r?\n(.*?)\r?\n---\r?\n", re.S)

VOICES = ("plain", "own")
# The named conventions: each overrides the style guide's rule for one matter of taste.
CONVENTIONS = {"serial_comma": ("always", "never"), "quote_punctuation": ("inside", "logical"),
               "numbers": ("words", "numerals"), "characters": ("typographic", "keyboard"),
               "uk_spelling": ("ise", "oxford")}
# Conventions under their old names, still read: 0.6.0 called characters quote_marks.
RENAMED = {"quote_marks": ("characters", {"curly": "typographic", "straight": "keyboard"})}
_CHOICES = {"target": ("us", "uk"), "voice": VOICES, **CONVENTIONS}
_LISTS = {"only": PASSES, "skip": TIERS, "exclude": None, "accept": None}
_NOTE_KEYS = ("target", "style", "only", "skip", "voice", *CONVENTIONS)
_PROJECT_KEYS = (*_NOTE_KEYS, "exclude", "accept", "accept_file", "cache")


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Project:
    """The settings files that apply in one folder, merged.

    root is the topmost file's folder. source is the nearest file. origins maps each
    key in values to the file that set it."""
    root: Path | None
    source: Path | None
    values: dict
    origins: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Settings:
    target: str = "us"
    style: str | None = None
    only: tuple[str, ...] = PASSES
    skip: frozenset[str] = frozenset()
    exclude: tuple[str, ...] = ()
    accept: tuple[str, ...] = ()
    cache: Path | None = None
    project: Path | None = None
    off: bool = False
    note: str | None = None
    target_source: str = "default"
    style_source: str = "default"                 # flag | front matter | project | default
    voice: str = "plain"
    voice_source: str = "default"                 # as style_source
    conventions: dict[str, str] = field(default_factory=dict)      # only those set
    detected: tuple[int, int] | None = None       # (uk, us) word counts, when detection ran
    # False when detection found words of both varieties but no clear majority: the US
    # default stands for everything else, but variety spellings are left as written.
    variety_conversion: bool = True

    @property
    def guide(self) -> str:
        """The style guide the passes use: `style`, or the target's default."""
        from stylefix.styleguides import DEFAULT_FOR
        return self.style or DEFAULT_FOR[self.target]


def _validate(table, where: str, allowed: tuple[str, ...]) -> dict:
    if not isinstance(table, dict):
        raise SettingsError(f"{where}: settings must be a table")
    table = dict(table)
    for old, (new, values) in RENAMED.items():
        if old in table and old not in allowed:
            if table[old] not in values:
                raise SettingsError(f"{where}: {old} has unknown value {table[old]!r} (known: {', '.join(values)})")
            table.setdefault(new, values[table.pop(old)])
    for k, v in table.items():
        if k not in allowed:
            raise SettingsError(f"{where}: unknown key '{k}' (known: {', '.join(allowed)})")
        if k in _CHOICES and v not in _CHOICES[k]:
            raise SettingsError(f"{where}: {k} has unknown value {v!r} (known: {', '.join(_CHOICES[k])})")
        if k in ("style", "accept_file", "cache") and not isinstance(v, str):
            raise SettingsError(f"{where}: {k} must be a string, not {v!r}")
        if k == "style" and v not in _guides():
            raise SettingsError(f"{where}: style has unknown value {v!r} (known: {', '.join(_guides())})")
        if k in _LISTS:
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise SettingsError(f"{where}: {k} must be a list of strings, not {v!r}")
            choices = _LISTS[k]
            bad = [x for x in v if choices is not None and x not in choices]
            if bad:
                raise SettingsError(f"{where}: {k} has unknown value '{bad[0]}' "
                                    f"(known: {', '.join(choices)})")
    return table


def _guides() -> list[str]:
    from stylefix import styleguides
    return styleguides.choices()


def _load_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise SettingsError(f"{path}: cannot read settings: {e}") from e


def _settings_file(d: Path) -> tuple[Path, dict] | None:
    """Folder d's one settings file and its values, or None."""
    for name in SETTINGS_FILES:
        f = d / name
        if f.is_file():
            return f, _validate(_load_toml(f), str(f), _PROJECT_KEYS)
    py = d / "pyproject.toml"
    if py.is_file():
        table = _load_toml(py).get("tool", {}).get("prosefix")
        if table is not None:
            return py, _validate(table, f"{py} [tool.prosefix]", _PROJECT_KEYS)
    return None


def _is_repository(p: Path) -> bool:
    """A .git directory, a .git file (a worktree or submodule) or a .hg directory."""
    return (p / ".git").exists() or (p / ".hg").is_dir()


@functools.lru_cache(maxsize=None)
def _project_for_dir(d: Path) -> Project:
    up = [d, *d.parents]
    boundary = (next((p for p in up if _is_repository(p)), None)
                or next((p for p in up if (p / ".obsidian").is_dir()), None)
                or up[-1])
    folders = up[:up.index(boundary) + 1]
    files = [f for p in folders if (f := _settings_file(p))]      # nearest first
    if not files:
        return Project(None, None, {})
    for f, values in files[:-1]:
        if "cache" in values:
            raise SettingsError(f"{f}: only the topmost settings file, {files[-1][0]}, may set cache")
    values, origins = {}, {}
    for f, table in reversed(files):
        values.update(table)
        origins.update(dict.fromkeys(table, f))
    return Project(files[-1][0].parent, files[0][0], values, origins)


def find_project(path: Path) -> Project:
    """The settings that apply to path.

    The walk goes up from path's folder to a boundary, which it includes. The boundary
    is the nearest repository root at or above that folder: a folder holding a .git
    file or directory, or a .hg directory. Without one, it is the nearest folder holding
    .obsidian. Without either, it is the filesystem root. So a vault inside a repository
    (Quartz's content/) takes the repository's settings, and a file above a plain vault
    doesn't apply. Every settings file found on the way applies, and the nearer file
    wins key by key."""
    d = path if path.is_dir() else path.parent
    return _project_for_dir(d.resolve())


find_project.cache_clear = _project_for_dir.cache_clear       # for tests


def front_matter(text: str) -> tuple[dict | None, str | None]:
    m = FRONT.match(text)
    if not m:
        return None, None
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError as e:
        return None, f"front matter does not parse ({type(e).__name__}); project settings used"
    if data is None:
        return {}, None
    if not isinstance(data, dict):
        return None, "front matter is not a mapping; project settings used"
    return data, None


def _inside(project: Project, key: str, value: str) -> Path:
    """value resolved against the folder of the file that set key. It must stay inside
    the project root, symlinks included."""
    root, source = project.root, project.origins[key]
    bad = SettingsError(f"{source}: {key} must be a path inside {root}, not {value!r}")
    if Path(value).is_absolute():
        raise bad
    path = source.parent / value
    if not path.resolve().is_relative_to(root.resolve()):
        raise bad
    return path


def _read_accept_file(project: Project, name: str) -> list[str]:
    path = _inside(project, "accept_file", name)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise SettingsError(f"{path}: cannot read accept_file: {e}") from e
    return [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]


def cache_path(project: Project) -> Path:
    """The decision cache for files in `project`: its `cache` setting, else
    .prosefix/cache.json at its root, else the user cache."""
    if "cache" in project.values:
        cache = _inside(project, "cache", project.values["cache"])
        allowed = project.root
    elif project.root:
        cache, allowed = project.root / ".prosefix" / "cache.json", project.root
    else:
        allowed = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        cache = allowed / "prosefix" / "cache.json"
    for f in (cache, cache.with_name("commas.json")):      # every file prosefix will write
        if not f.resolve().is_relative_to(allowed.resolve()):
            raise SettingsError(f"{project.origins.get('cache', project.source) or 'settings'}: cache file {f} must be a path inside "
                                f"{allowed}, not a link to {f.resolve()}")
    return cache


def resolve(path: Path | None, text: str, flags: dict, project: Project) -> Settings:
    v: dict = {}
    v.update(project.values)
    source = "project" if "target" in v else None
    style_source = "project" if "style" in v else "default"
    voice_source = "project" if "voice" in v else "default"
    fm, note = front_matter(text)
    off = False
    if fm is not None:
        p = fm.get("prosefix")
        where = f"{path or '-'}: front matter 'prosefix'"
        if p is False or p == "off":
            off = True
        elif isinstance(p, dict):
            v.update(_validate(p, where, _NOTE_KEYS))
            if "target" in p:
                source = "front matter"
            if "style" in p:
                style_source = "front matter"
            if "voice" in p:
                voice_source = "front matter"
        elif p is not None:
            raise SettingsError(f"{where} must be off or a mapping, not {p!r}")
        if not (isinstance(p, dict) and "target" in p):
            lang = str(fm.get("lang", "")).strip().lower()
            if lang in ("en-gb", "en-uk"):
                v["target"], source = "uk", "lang"
            elif lang == "en-us":
                v["target"], source = "us", "lang"
    v.update({k: val for k, val in flags.items() if val is not None})
    if flags.get("target") is not None:
        source = "flag"
    if flags.get("style") is not None:
        style_source = "flag"
    if flags.get("voice") is not None:
        voice_source = "flag"
    accept = list(v.get("accept", []))
    if project.root and "accept_file" in v:
        accept += _read_accept_file(project, v["accept_file"])
    detected = None
    convert = True
    if source is None:
        from stylefix.api import detect_variety
        d = detect_variety(FRONT.sub("", text, count=1), accept=accept)
        v["target"], detected = d.target or "us", (d.uk, d.us)
        source = "detected" if d.target else "default"
        convert = d.target is not None or d.uk + d.us == 0
    return Settings(target=v["target"], style=v.get("style"),
                    only=tuple(v.get("only", PASSES)), skip=frozenset(v.get("skip", ())),
                    exclude=tuple(v.get("exclude", ())), accept=tuple(accept),
                    cache=cache_path(project),
                    project=project.source, off=off, note=note,
                    target_source=source, style_source=style_source,
                    voice=v.get("voice", "plain"), voice_source=voice_source,
                    conventions={k: v[k] for k in CONVENTIONS if k in v},
                    detected=detected, variety_conversion=convert)

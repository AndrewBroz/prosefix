"""External programs prosefix can use, and how to get them."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass

HINTS = {"vale": "brew install vale", "languagetool": "brew install languagetool",
         "typos": "brew install typos-cli", "model": "prosefix --setup"}

# What each tool adds to a run, in the words of the plugin contract.
ADDS = {"vale": "variety, guide, ambiguous, numbers",
        "languagetool": "mechanical, adjudicated", "typos": "typos"}


@dataclass(frozen=True)
class Tools:
    vale: str | None
    languagetool: str | None
    typos: str | None


def detect() -> Tools:
    return Tools(shutil.which("vale"),
                 shutil.which("languagetool") or shutil.which("languagetool-commandline"),
                 shutil.which("typos"))


def install_hint(name: str) -> str:
    return HINTS[name]


# Homebrew's prefixes on Apple silicon and on Intel Macs.
BREW_PATHS = ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")


def install_command(name: str) -> str:
    """install_hint with Homebrew's full path when Homebrew is found, for a program to run.
    A fresh install on Apple silicon isn't on Terminal's PATH yet, and an app started from
    the Dock never has the shell's PATH, so bare "brew" can fail in either."""
    hint = HINTS[name]
    if not hint.startswith("brew "):
        return hint
    path = shutil.which("brew") or next((p for p in BREW_PATHS if os.access(p, os.X_OK)), None)
    return (path or "brew") + hint.removeprefix("brew")


def version(path: str) -> str | None:
    """The first dotted number in the output of `path --version`, or None."""
    try:
        done = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\d+(?:\.\d+)+", done.stdout + done.stderr)
    return m.group(0) if m else None

"""External programs prosefix can use, and how to get them."""

from __future__ import annotations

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


def version(path: str) -> str | None:
    """The first dotted number in the output of `path --version`, or None."""
    try:
        done = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\d+(?:\.\d+)+", done.stdout + done.stderr)
    return m.group(0) if m else None

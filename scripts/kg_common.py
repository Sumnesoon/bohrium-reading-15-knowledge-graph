"""Shared helpers for the literature-knowledge-graph skill.

Standard library only.  Everything that other modules need to agree on lives
here: skill-root discovery, asset loading, text normalisation, hashing and the
small error type used by the CLI.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import unicodedata

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(SKILL_ROOT, "assets")

VERSION = "1.1.1"
SCHEMA_VERSION = "kg-1.0"

DEFAULT_ARTIFACTS = [
    "result.json",
    "graph.json",
    "nodes.jsonl",
    "edges.jsonl",
    "graph.dot",
    "graph.mmd",
    "graph.svg",
    "graph.png",
    "graph.trig",
    "graph.jsonld",
    "provenance.json",
    "alignment.json",
    "validation.json",
    "queries.json",
    "manifest.json",
]


class KGError(Exception):
    """A condition the CLI should report as a structured failure."""

    def __init__(self, message: str, code: str = "kg_error", hint: str = ""):
        super().__init__(message)
        self.code = code
        self.hint = hint

    def as_dict(self) -> dict:
        return {"status": "error", "code": self.code, "message": str(self), "hint": self.hint}


# --------------------------------------------------------------------------- #
# assets
# --------------------------------------------------------------------------- #
_ASSET_CACHE: dict[str, dict] = {}


def load_asset(name: str) -> dict:
    """Load a JSON asset once.  ``name`` is a file name inside ``assets/``."""
    if name in _ASSET_CACHE:
        return _ASSET_CACHE[name]
    path = name if os.path.isabs(name) else os.path.join(ASSETS, name)
    if not os.path.isfile(path):
        raise KGError("missing asset: %s" % path, code="asset_missing")
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    _ASSET_CACHE[name] = data
    return data


# --------------------------------------------------------------------------- #
# text
# --------------------------------------------------------------------------- #
_WS = re.compile(r"\s+")


def norm_ws(text: str) -> str:
    """Collapse whitespace; this is the canonical form used for quote matching."""
    return _WS.sub(" ", (text or "").replace("\u00a0", " ")).strip()


def norm_label(text: str) -> str:
    """Aggressive key used for alignment lookups (not for display)."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = text.replace("\u2010", "-").replace("\u2011", "-").replace("\u2013", "-")
    text = re.sub(r"[\u2018\u2019\u201c\u201d]", "'", text)
    text = re.sub(r"[^0-9a-z\u4e00-\u9fff+#.\- ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-")
    return text


def simple_key(text: str) -> str:
    """Even more aggressive: drops punctuation and spaces (abbreviation compare)."""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff+]+", "", norm_label(text))


def abbrev_of(label: str) -> str:
    """Uppercase the initials of a phrase: ``filter separator network`` -> ``FSN``."""
    words = [w for w in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", label) if w]
    return "".join(w[0] for w in words).upper()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# sentence units
# --------------------------------------------------------------------------- #
_ABBREV = {
    "e.g", "i.e", "et al", "etc", "vs", "fig", "eq", "ref", "no", "cf",
    "approx", "ca", "dr", "prof", "mr", "ms", "sec", "tab", "resp", "u.s",
}
_SENT_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\u4e00-\u9fff])")


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    """Split a paragraph into ``(start, end, sentence)`` span triples.

    Offsets index into the *normalised* paragraph text, so a quote can be
    re-derived with ``paragraph_text[start:end]``.
    """
    text = norm_ws(text)
    pieces: list[tuple[int, int, str]] = []
    cursor = 0
    while cursor < len(text):
        match = _SENT_END.search(text, cursor)
        end = match.start() if match else len(text)
        candidate = text[cursor:end]
        tail = candidate.rstrip()
        tail_word = tail[-12:].lower().rstrip(".").split()[-1:] if tail else []
        if match and tail_word and tail_word[0] in _ABBREV:
            # keep scanning: the "sentence break" was an abbreviation
            nxt = _SENT_END.search(text, match.end())
            continue_end = nxt.start() if nxt else len(text)
            candidate = text[cursor:continue_end]
            end = continue_end
        if candidate.strip():
            lead = len(candidate) - len(candidate.lstrip())
            pieces.append((cursor + lead, end, candidate.strip()))
        if not match:
            break
        cursor = end
        while cursor < len(text) and text[cursor] == " ":
            cursor += 1
    if not pieces and text.strip():
        pieces.append((0, len(text), text.strip()))
    # re-anchor offsets on the stripped sentence text
    fixed: list[tuple[int, int, str]] = []
    for start, end, sent in pieces:
        idx = text.find(sent, start, max(end, start + len(sent)) + 2)
        if idx < 0:
            idx = start
        fixed.append((idx, idx + len(sent), sent))
    return fixed


def find_all_occurrences(haystack: str, needle: str, limit: int = 50) -> list[tuple[int, int]]:
    """Case-insensitive but otherwise literal occurrences of ``needle``."""
    if not needle:
        return []
    out: list[tuple[int, int]] = []
    low_h, low_n = haystack.lower(), needle.lower()
    start = 0
    while len(out) < limit:
        idx = low_h.find(low_n, start)
        if idx < 0:
            break
        out.append((idx, idx + len(needle)))
        start = idx + max(1, len(needle))
    return out


CONTRAST_CUES = [
    "however", "in contrast", "by contrast", "unlike", "whereas", "while",
    "although", "nevertheless", "on the other hand", "conversely",
]
DIRECT_EVIDENCE_CUES = [
    "we ", "our ", "this paper", "this work", "we propose", "we present",
    "we introduce", "results show", "we find", "we observe", "we evaluate",
]
REPORT_CUES = [
    "et al", "reported", "previous work", "prior work", "was proposed",
    "have shown", "studies", "related work", "as reported", "in [",
]


def classify_voice(quote: str, source_author_surnames: list[str]) -> tuple[str, str]:
    """Return ``(voice, reason)`` where voice is own/other/neutral.

    ``own`` means the sentence speaks about this paper's own work or the
    authors' own claims; ``other`` means it relays another group's work.
    """
    low = " " + norm_ws(quote).lower() + " "
    for cue in DIRECT_EVIDENCE_CUES:
        if cue in low:
            return "own", "author-self cue: %s" % cue.strip()
    for cue in REPORT_CUES:
        if cue in low:
            return "other", "report/attribution cue: %s" % cue
    for surname in source_author_surnames:
        if surname and surname.lower() in low:
            return "other", "author surname cited: %s" % surname
    return "neutral", "no attribution cue"


# --------------------------------------------------------------------------- #
# io
# --------------------------------------------------------------------------- #
def read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise KGError("file not found: %s" % path, code="not_found")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise KGError("invalid JSON in %s: %s" % (path, exc), code="bad_json") from exc


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def write_json(path: str, data, indent: int | None = 2) -> str:
    """Write JSON. ``indent=None`` emits compact JSON (used for large deliverables)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        if indent is None:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
        else:
            json.dump(data, fh, ensure_ascii=False, indent=indent, sort_keys=False)
        fh.write("\n")
    return path


def write_text(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def write_jsonl(path: str, rows) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def log(msg: str) -> None:
    sys.stderr.write("[kg] %s\n" % msg)
    sys.stderr.flush()

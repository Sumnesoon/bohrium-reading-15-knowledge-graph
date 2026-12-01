"""Candidate extraction, entity alignment and rule-proposed graphs.

The extractor is deliberately conservative: every candidate carries the sentence
it came from and the character offsets inside that paragraph, so nothing enters
the graph without a quote a reviewer can re-derive.  Semantic judgement that a
rule cannot make (is this comparison really a claim of superiority?) is left to
the agent via the draft file; the rule layer proposes, the validator checks.

No external NLP model and no network access are used.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from kg_common import (
    abbrev_of,
    classify_voice,
    find_all_occurrences,
    norm_label,
    norm_ws,
    norm_ws as _nw,
    simple_key,
    split_sentences,
)

# --------------------------------------------------------------------------- #
# sentence units
# --------------------------------------------------------------------------- #
def sentence_units(sources: list[dict]) -> list[dict]:
    units: list[dict] = []
    for src in sources:
        for para in src.get("paragraphs") or []:
            text = norm_ws(para.get("text") or "")
            for start, end, sent in split_sentences(text):
                units.append({
                    "source_id": src["source_id"],
                    "paragraph_id": para["paragraph_id"],
                    "section": para.get("section"),
                    "kind": para.get("kind", "body"),
                    "para_text": text,
                    "sentence": sent,
                    "start": start,
                    "end": end,
                    "sentence_index": len(units),
                })
    return units


# --------------------------------------------------------------------------- #
# local cues
# --------------------------------------------------------------------------- #
_ABBREV_PAIR_PATTERNS = [
    # network (FSN)  /  filter separator network (FSN)
    re.compile(r"(?P<full>[A-Za-z][A-Za-z0-9\-]*(?:\s+[A-Za-z][A-Za-z0-9\-]*){1,6})\s*\((?P<abbr>[A-Z][A-Za-z0-9\-]{1,12}s?)\)"),
    # FSN (filter separator network)
    re.compile(r"\b(?P<abbr>[A-Z][A-Za-z0-9\-]{1,12})\s*\((?P<full>[A-Za-z][A-Za-z0-9\-]*(?:\s+[A-Za-z][A-Za-z0-9\-]*){1,6})\)"),
]

_DATASET_CUE = re.compile(
    r"(?:datasets|dataset|corpora|corpus|benchmarks|benchmark|development set|test set|dev set|"
    r"training set|annotated)\s*(?:called|named)?\s*(?:such as|including|like|,|:)?\s*"
    r"(?P<name>[A-Z][A-Za-z0-9\-\.]*(?:\s+(?:[A-Z0-9][A-Za-z0-9\-\.]*|[0-9]+)){0,3})",
    re.I,
)
_ON_DATASET = re.compile(
    r"\bon\s+(?:the\s+)?(?P<name>[A-Z][A-Za-z0-9\-\.]*(?:\s+(?:[A-Z0-9][A-Za-z0-9\-\.]*|[0-9]+)){0,3})\s*"
    r"(?:datasets?|corpora?|benchmarks?|test set|dev set|development set)\b"
)

_TASK_HEAD = (
    "extraction|recognition|classification|linking|translation|parsing|generation|"
    "retrieval|summarization|tagging|resolution|alignment|prediction"
)
_TASK_PATTERN = re.compile(
    r"\b(?P<phrase>[a-z][a-z\-]*(?:\s+[a-z][a-z\-]*){0,3}\s+(?:%s))\b" % _TASK_HEAD
)

_NUMBER_PCT = re.compile(r"\b(?P<value>[0-9]{1,3}(?:\.[0-9]+)?)\s?(?:%|percent)\b")
_METRIC_VALUE = re.compile(
    r"\b(?P<metric>F1|F-?score|precision|recall|accuracy|AUC|BLEU|EM|exact match)\b"
    r"[^.;]{0,40}?\b(?P<value>[0-9]{1,3}(?:\.[0-9]+)?)\b",
    re.I,
)
# a change in points is a delta, not a score: "dropped by 0.8 points"
_DELTA_TAIL = re.compile(r"^\s*(?:points?\b|pt\b|percent-points?|%)")

_PROPOSAL_CUE = re.compile(r"\bwe\s+(?:propose|present|introduce|develop|design)\b", re.I)
_ATTRIBUTION = re.compile(r"\b(?P<name>[A-Z][a-z]{1,20})\s+et\s+al\.?", re.I)

_CONDITION_PATTERNS = [
    re.compile(r"\bunder\s+(?:the\s+)?(?P<c>[A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){0,3})\s*(?:setting|condition|scenario)?", re.I),
    re.compile(r"\b(?P<c>(?:zero|few|one|five|[0-9]+)[\-\s]shot)\b", re.I),
    re.compile(r"\b(?P<c>[a-z\-]+\s+split)\b", re.I),
    re.compile(r"\b(?:on|over)\s+the\s+(?P<c>(?:dev|development|test|train(?:ing)?)\s+set)\b", re.I),
    re.compile(r"\bwith\s+(?:a\s+|an\s+)?(?P<c>[A-Z][A-Za-z0-9\-]*\-(?:base|large|small|tiny))\b"),
    re.compile(r"\busing\s+(?:a\s+|an\s+)?(?P<c>[A-Z][A-Za-z0-9\-]+)\s+(?:as\s+(?:the\s+)?(?:encoder|backbone))", re.I),
]

_GENERIC_CUES_FOR_DATASET = ("dataset", "datasets", "corpus", "benchmark", "benchmarks", "test set", "dev set")
_METHOD_WORDS = ("network", "net ", "model", "framework", "encoder", "decoder", "transformer",
                 "lstm", "cnn", "rnn", "bert", "roberta", "gpt", "attention", "tree", "gnn",
                 "classifier", "embedding", "prompt", "contrastive", "module", "layer", "loss")
_METHOD_SUFFIX = re.compile(r"(Net|Network|Former|BERT|LSTM|CNN|RNN|GNN|GAN|VAE|Tree|Encoder|Decoder|Attention|Classifier)$")


def extract_conditions(sentence: str) -> list[str]:
    found: list[str] = []
    for pattern in _CONDITION_PATTERNS:
        for match in pattern.finditer(sentence):
            value = norm_ws(match.group("c"))
            if len(value) < 3:
                continue
            if norm_label(value) in ("the", "a", "an", "this", "that"):
                continue
            if value.lower() not in (v.lower() for v in found):
                found.append(value)
    return found[:4]


# --------------------------------------------------------------------------- #
# candidate entities
# --------------------------------------------------------------------------- #
class CandidateBook:
    """Collects mentions, then decides which of them deserve a node."""

    def __init__(self, rules: dict, entity_types: dict):
        self.rules = rules
        self.stop_labels = {norm_label(s) for s in rules.get("stop_labels", [])}
        self.function_words = {norm_label(s) for s in rules.get("function_words", [])} | self.stop_labels
        self.generic_suffix = {norm_label(s) for s in rules.get("generic_suffix_tokens", [])}
        self.special_tokens = {norm_label(s) for s in rules.get("special_tokens", [])}
        self.method_gate = [c.lower() for c in rules.get("method_gate_cues", [])]
        self.type_priority = list(rules.get("type_priority") or [])
        self.limits = rules.get("label_length_limits") or {"min": 2, "max": 60, "max_tokens": 5}
        self.reject_patterns = [re.compile(p, re.I) for p in rules.get("reject_label_patterns", [])]
        self.metric_aliases = {norm_label(k): v for k, v in rules.get("metric_aliases", {}).items()}
        self.metric_canonical = {norm_label(v) for v in self.metric_aliases.values()}
        self.type_defs = {t["id"]: t for t in entity_types.get("types", [])}
        self.cands: dict[str, dict] = {}
        self.abbrev_pairs: list[dict] = []

    # -- registration ------------------------------------------------------ #
    def _get(self, key: str, label: str, ctype: str, type_scores: dict | None = None) -> dict:
        entry = self.cands.get(key)
        if entry is None:
            entry = {
                "key": key,
                "type": ctype,
                "type_scores": Counter(),
                "labels": Counter(),
                "aliases": Counter(),
                "mentions": [],
                "sources": set(),
                "expansions": set(),
                "self_reference": False,
            }
            self.cands[key] = entry
        entry["labels"][label] += 1
        if type_scores:
            for k, v in type_scores.items():
                entry["type_scores"][k] += v
        return entry

    def add_mention(self, entry: dict, unit: dict, surface: str, start: int, end: int,
                    extra: dict | None = None) -> None:
        if len(entry["mentions"]) >= 60:
            return
        rec = {
            "source_id": unit["source_id"],
            "paragraph_id": unit["paragraph_id"],
            "section": unit.get("section"),
            "sentence": unit["sentence"],
            "start": unit["start"] + start,
            "end": unit["start"] + end,
            "surface": surface,
        }
        if extra:
            rec.update(extra)
        entry["mentions"].append(rec)
        entry["sources"].add(unit["source_id"])

    # -- surface hygiene --------------------------------------------------- #
    def _trim(self, surface: str, start: int) -> tuple[str, int]:
        """Strip leading/trailing function words from a candidate span."""
        words = surface.split()
        while words and norm_label(words[0]) in self.function_words:
            words.pop(0)
        while len(words) > 1 and norm_label(words[-1]) in self.function_words:
            words.pop()
        if not words:
            return "", start
        trimmed = " ".join(words)
        idx = surface.find(trimmed)
        if idx < 0:
            return "", start
        return trimmed, start + idx

    def _accepted(self, surface: str, allow_metric: bool = False) -> bool:
        key = norm_label(surface)
        if not key or key in self.function_words or key in self.special_tokens:
            return False
        if len(key) < int(self.limits.get("min", 2)):
            return False
        words = surface.split()
        if len(words) > int(self.limits.get("max_tokens", 5)):
            return False
        if len(key) > int(self.limits.get("max", 60)):
            return False
        if words and norm_label(words[0]) in self.function_words:
            return False
        if len(words) > 1 and norm_label(words[-1]) in self.function_words:
            return False
        if not allow_metric and (norm_label(surface) in self.metric_aliases
                                 or norm_label(surface) in self.metric_canonical):
            return False
        if not allow_metric:
            for pattern in self.reject_patterns:
                if pattern.search(surface):
                    return False
        return True

    def _method_signal(self, surface: str, sentence: str, start: int, end: int) -> bool:
        if _METHOD_SUFFIX.search(surface):
            return True
        if re.search(r"[0-9+#]", surface):
            return True
        if re.search(r"[a-z][A-Z]", surface):
            return True
        letters = re.sub(r"[^A-Za-z]", "", surface)
        if letters and letters.isupper() and len(letters) >= 3:
            return True
        window = sentence[max(0, start - 90):end + 90].lower()
        return any(cue in window for cue in self.method_gate)

    # -- extraction -------------------------------------------------------- #
    def scan(self, units: list[dict]) -> None:
        for unit in units:
            self._scan_abbrev_pairs(unit)
            self._scan_metrics(unit)
            self._scan_tasks(unit)
            self._scan_datasets(unit)
            self._scan_attributions(unit)
            self._scan_proper_nouns(unit)

    def _scan_abbrev_pairs(self, unit: dict) -> None:
        sent = unit["sentence"]
        for pattern in _ABBREV_PAIR_PATTERNS:
            for match in pattern.finditer(sent):
                full = norm_ws(match.group("full"))
                # "The entity dependency tree (EDT)" carries an article: try trimmed
                # variants until the initials line up with the acronym
                words = full.split()
                for start in range(0, min(4, len(words))):
                    candidate = " ".join(words[start:])
                    if candidate and simple_key(abbrev_of(candidate)) == simple_key(
                            norm_ws(match.group("abbr")).rstrip("s")):
                        full = candidate
                        break
                else:
                    full = " ".join(words[1:]) if len(words) > 1 else full
                abbr_raw = norm_ws(match.group("abbr"))
                abbr = abbr_raw
                if abbr_raw.endswith("s") and len(abbr_raw) > 3 and simple_key(abbrev_of(full)) == simple_key(abbr_raw[:-1]):
                    abbr = abbr_raw[:-1]
                if not full or not abbr or len(abbr) < 2:
                    continue
                if simple_key(abbrev_of(full)) != simple_key(abbr):
                    continue
                low_full = full.lower()
                ctype = ""
                if any(w in low_full for w in ("dataset", "corpus", "benchmark")):
                    ctype = "dataset"
                elif any(w in low_full for w in _METHOD_WORDS):
                    ctype = "method"
                self.abbrev_pairs.append({
                    "expansion": full,
                    "abbrev": abbr,
                    "source_id": unit["source_id"],
                    "paragraph_id": unit["paragraph_id"],
                    "sentence": sent,
                })
                scores = {ctype: 2} if ctype else {"method": 1}
                entry = self._get("%s:%s" % (ctype or "method", norm_label(abbr)), abbr,
                                  ctype or "method", scores)
                entry["aliases"][full] += 1
                entry["expansions"].add(full)
                self.add_mention(entry, unit, abbr, match.start("abbr"), match.end("abbr"),
                                 {"pair_role": "abbrev", "expansion": full})
                if ctype:
                    full_entry = self._get("%s:%s" % (ctype, norm_label(full)), full, ctype,
                                           {ctype: 2})
                    full_entry["aliases"][abbr] += 1
                    self.add_mention(full_entry, unit, full, match.start("full"), match.end("full"),
                                     {"pair_role": "expansion"})

    def _scan_metrics(self, unit: dict) -> None:
        sent = unit["sentence"]
        for alias_key, canonical in self.metric_aliases.items():
            pattern = r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(alias_key)
            for match in re.finditer(pattern, sent, re.I):
                surface = sent[match.start():match.end()]
                entry = self._get("metric:" + norm_label(canonical), canonical, "metric", {"metric": 3})
                entry["aliases"][surface] += 1
                self.add_mention(entry, unit, surface, match.start(), match.end())

    def _scan_tasks(self, unit: dict) -> None:
        sent = unit["sentence"]
        for match in _TASK_PATTERN.finditer(sent):
            phrase = norm_ws(match.group("phrase"))
            words = phrase.split()
            if len(words) < 2 or len(words) > 4:
                continue
            if any(norm_label(w) in self.function_words for w in words[:-1]):
                continue
            if norm_label(phrase) in self.function_words:
                continue
            if len(norm_label(phrase)) < 8:
                continue
            entry = self._get("task:" + norm_label(phrase), phrase, "task", {"task": 2})
            self.add_mention(entry, unit, phrase, match.start("phrase"), match.end("phrase"))

    def _scan_datasets(self, unit: dict) -> None:
        sent = unit["sentence"]
        for pattern in (_DATASET_CUE, _ON_DATASET):
            for match in pattern.finditer(sent):
                raw = norm_ws(match.group("name")).rstrip(".,;:")
                surface, start = self._trim(raw, match.start("name"))
                if not surface or not self._accepted(surface):
                    continue
                if not re.search(r"[A-Z0-9]", surface):
                    continue
                if len(surface.split()) > 4:
                    continue
                low = norm_label(surface)
                if low in self.generic_suffix:
                    continue
                entry = self._get("dataset:" + low, surface, "dataset", {"dataset": 2})
                self.add_mention(entry, unit, surface, start, start + len(surface))

    def _scan_attributions(self, unit: dict) -> None:
        sent = unit["sentence"]
        for match in _ATTRIBUTION.finditer(sent):
            name = match.group("name")
            if len(name) < 3 or norm_label(name) in self.function_words:
                continue
            entry = self._get("researcher:" + norm_label(name), name + " et al.", "researcher",
                              {"researcher": 2})
            entry["aliases"][name] += 1
            self.add_mention(entry, unit, match.group(0), match.start(), match.end())

    def _scan_proper_nouns(self, unit: dict) -> None:
        sent = unit["sentence"]
        pattern = re.compile(
            r"\b(?P<tok>[A-Z][A-Za-z0-9+#]*(?:[-–][A-Za-z0-9]+)*"
            r"(?:\s+(?:Task\s+)?[0-9]+)?"
            r"(?:\s+[A-Z][A-Za-z0-9+#]*(?:[-–][A-Za-z0-9]+)*){0,3}"
            r"(?:\s+[0-9]+)?)\b"
        )
        for match in pattern.finditer(sent):
            raw = norm_ws(match.group("tok")).rstrip(".,;:")
            # do not publish a truncated name: swallow following capitalised words
            tail_match = re.match(r"(?:\s+[A-Z][A-Za-z0-9+#\-]*)+", sent[match.end():])
            if tail_match and len(raw.split()) >= 3:
                extension = tail_match.group(0).strip()
                if len((raw + " " + extension).split()) <= 6:
                    raw = raw + " " + extension
            surface, start = self._trim(raw, match.start("tok"))
            if start > 0 and sent[start - 1] in "-\u2013\u2014/":
                continue
            if not surface or not self._accepted(surface):
                continue
            end = start + len(surface)
            if norm_label(surface) in self.metric_aliases or norm_label(surface) in self.metric_canonical:
                continue
            strong_shape = (
                bool(re.search(r"[A-Z]{2,}", surface))
                or bool(re.search(r"[a-z][A-Z]", surface))
                or bool(re.search(r"[0-9]", surface))
                or bool(re.search(r"[+#]", surface))
            )
            if not strong_shape:
                tail = sent[end:end + 40].lower()
                if not any(c in tail for c in _GENERIC_CUES_FOR_DATASET + ("model", "network", "method", "approach")):
                    continue
            ctype = self._guess_type(surface, sent, start, end)
            if ctype == "method" and not self._method_signal(surface, sent, start, end):
                continue
            key = ("%s:" % ctype) + norm_label(surface)
            entry = self._get(key, surface, ctype, {ctype: 1})
            self.add_mention(entry, unit, surface, start, end)

    def _guess_type(self, surface: str, sent: str, start: int, end: int) -> str:
        low = surface.lower()
        tail = sent[end:end + 25].lower()
        head = sent[max(0, start - 30):start].lower()
        if any(w in tail for w in ("dataset", "corpus", "benchmark")):
            return "dataset"
        if any(w in head for w in ("dataset", "corpus", "benchmark")) or any(
            w in head for w in ("on the", "trained on", "evaluated on", "tested on")
        ):
            return "dataset"
        letters = re.sub(r"[^A-Za-z]", "", surface)
        if _METHOD_SUFFIX.search(surface) or (letters and letters.isupper() and len(letters) >= 3):
            return "method"
        if any(w in tail + head for w in _METHOD_WORDS):
            return "method"
        return "method"

    # -- finalise ---------------------------------------------------------- #
    def _type_rank(self, ctype: str) -> int:
        try:
            return self.type_priority.index(ctype)
        except ValueError:
            return len(self.type_priority) + 1

    def finalize(self, min_mentions: int = 1) -> list[dict]:
        """Harmonise the type of one label across papers, then merge duplicates.

        A label such as ``TACRED`` can be seen once as a plain proper noun and once
        as "the TACRED dataset".  Without harmonisation the two readings become two
        nodes with different type prefixes and can never align; here the stronger
        evidence wins and the records are merged under one (type, label) key.
        """
        label_scores: dict[str, Counter] = defaultdict(Counter)
        for entry in self.cands.values():
            for label, count in entry["labels"].items():
                label_scores[norm_label(label)].update(entry["type_scores"])
        chosen: dict[str, str] = {}
        strong = (("dataset", 2), ("metric", 3), ("task", 2), ("researcher", 2), ("condition", 2))
        for label_key, scores in label_scores.items():
            picked = None
            top = max(scores.values()) if scores else 0
            for ctype, threshold in strong:
                # a single cue does not outvote the overwhelming evidence of another type
                if scores.get(ctype, 0) >= threshold and scores.get(ctype, 0) >= 0.5 * top:
                    picked = ctype
                    break
            if picked is None:
                ranked = sorted(scores.items(), key=lambda kv: (-kv[1], self._type_rank(kv[0])))
                picked = ranked[0][0]
            chosen[label_key] = picked

        merged: dict[str, dict] = {}
        for entry in self.cands.values():
            label_key = norm_label(entry["labels"].most_common(1)[0][0])
            ctype = chosen.get(label_key, entry["type"])
            key = "%s:%s" % (ctype, label_key)
            target = merged.get(key)
            if target is None:
                entry["type"] = ctype
                entry["key"] = key
                merged[key] = entry
            else:
                target["labels"].update(entry["labels"])
                target["aliases"].update(entry["aliases"])
                target["type_scores"].update(entry["type_scores"])
                target["mentions"].extend(entry["mentions"])
                target["sources"] |= entry["sources"]
                target["expansions"] |= entry["expansions"]

        out: list[dict] = []
        for entry in merged.values():
            if len(entry["mentions"]) < min_mentions:
                continue
            if not self._keep(entry):
                continue
            ranked = sorted(entry["type_scores"].items(),
                            key=lambda kv: (-kv[1], self._type_rank(kv[0])))
            if ranked:
                entry["type_margin"] = ranked[0][1] - (ranked[1][1] if len(ranked) > 1 else 0)
            # keep the entry key consistent with the final type
            entry["key"] = "%s:%s" % (entry["type"], norm_label(entry["labels"].most_common(1)[0][0]))
            out.append(entry)
        out = self._dedupe_by_key(out)
        out.sort(key=lambda e: (-len(e["mentions"]), e["key"]))
        return out

    def _dedupe_by_key(self, entries: list[dict]) -> list[dict]:
        merged: dict[str, dict] = {}
        for entry in entries:
            target = merged.get(entry["key"])
            if target is None:
                merged[entry["key"]] = entry
                continue
            target["mentions"].extend(entry["mentions"])
            target["labels"].update(entry["labels"])
            target["aliases"].update(entry["aliases"])
            target["sources"] |= entry["sources"]
            target["expansions"] |= entry["expansions"]
            target["type_scores"].update(entry["type_scores"])
        return list(merged.values())

    def _keep(self, entry: dict) -> bool:
        label = entry["labels"].most_common(1)[0][0]
        if not self._accepted(label, allow_metric=(entry["type"] == "metric")):
            return False
        if entry["type"] != "method":
            return True
        key = norm_label(label)
        if key.startswith(("f1", "f-score", "f-measure", "precision", "recall", "accuracy", "auc", "bleu")) \
                and len(label) <= 14:
            return False
        if re.match(r"^[0-9]", label):
            return False
        # a single capitalised surname is a researcher, not a method
        if len(label.split()) == 1 and label[:1].isupper() and label[1:].islower():
            for other in self.cands.values():
                if other["type"] == "researcher" and any(
                        norm_label(x) == key for x in other["aliases"]):
                    return False
        # a method node needs a model-shaped name or an explicit method context
        if entry["expansions"]:
            return True
        if _METHOD_SUFFIX.search(label) or re.search(r"[0-9+#]", label) or re.search(r"[a-z][A-Z]", label):
            return True
        letters = re.sub(r"[^A-Za-z]", "", label)
        if letters and letters.isupper() and len(letters) >= 3:
            return True
        for mention in entry["mentions"][:6]:
            sentence = mention.get("sentence") or ""
            surface = mention.get("surface") or label
            idx = sentence.find(surface)
            if idx >= 0 and self._method_signal(surface, sentence, idx, idx + len(surface)):
                return True
        return False
# --------------------------------------------------------------------------- #
# alignment
# --------------------------------------------------------------------------- #
def _expand_mismatch(a: dict, b: dict) -> str | None:
    """Return a reason string when two nodes claim the same acronym differently."""
    for entry in (a, b):
        exps = {simple_key(x) for x in entry.get("expansions", set())}
        if len(exps) > 1:
            return "acronym expanded inconsistently within one source"
    exps_a = {simple_key(x) for x in a.get("expansions", set())}
    exps_b = {simple_key(x) for x in b.get("expansions", set())}
    if exps_a and exps_b and not (exps_a & exps_b):
        return "same acronym, different expansions: %s vs %s" % (
            sorted(exps_a)[:2], sorted(exps_b)[:2])
    return None


def align(candidates: list[dict], rules: dict, entity_types: dict) -> dict:
    """Group candidates into clusters with an explicit merge/keep/pending decision."""
    policy = rules.get("cross_paper_policy", {})
    forbidden = set(policy.get("forbidden_types", []))
    generic_suffix = {norm_label(s) for s in rules.get("generic_suffix_tokens", [])}

    # split each candidate into per-source members so a cross-paper match is an
    # explicit, auditable merge instead of an implicit set union
    expanded: list[dict] = []
    for cand in candidates:
        by_source: dict[str, list[dict]] = defaultdict(list)
        for mention in cand["mentions"]:
            by_source[mention["source_id"]].append(mention)
        for source_id, mentions in by_source.items():
            member = dict(cand)
            member["sources"] = {source_id}
            member["mentions"] = mentions
            local = {m.get("expansion") for m in mentions if m.get("expansion")}
            if local:
                member["expansions"] = local
            expanded.append(member)

    buckets: dict[str, list[dict]] = defaultdict(list)
    for cand in expanded:
        buckets[cand["key"]].append(cand)

    clusters: list[dict] = []
    cluster_of: dict[str, str] = {}
    counter = 0

    def new_cluster(members: list[dict], decision: str, rule_id: str, reason: str,
                    confidence: float, blocked: list[dict] | None = None) -> str:
        nonlocal counter
        counter += 1
        cid = "C-%04d" % counter
        canonical = _canonical_member(members)
        clusters.append({
            "cluster_id": cid,
            "canonical_label": canonical["labels"].most_common(1)[0][0],
            "canonical_key": canonical["key"],
            "type": canonical["type"],
            "decision": decision,
            "rule": rule_id,
            "reason": reason,
            "confidence": confidence,
            "members": [
                {
                    "key": m["key"],
                    "label": m["labels"].most_common(1)[0][0],
                    "type": m["type"],
                    "sources": sorted(m["sources"]),
                    "mention_count": len(m["mentions"]),
                    "expansions": sorted(m.get("expansions") or []),
                    "evidence": [
                        {"source_id": mention["source_id"],
                         "paragraph_id": mention["paragraph_id"],
                         "quote": mention.get("sentence", "")[:300]}
                        for mention in m["mentions"][:2]
                    ],
                }
                for m in members
            ],
            "blocked": blocked or [],
        })
        for m in members:
            cluster_of[m["key"]] = cid
        return cid

    # pass 1: identical keys (already identical normalisation)
    for key, members in buckets.items():
        types = {m["type"] for m in members}
        cross_source = len({s for m in members for s in m["sources"]}) > 1
        if len(members) == 1:
            new_cluster(members, "single", "M0_single", "only one candidate for this key", 1.0)
            continue
        if types & forbidden:
            new_cluster(members, "kept_separate", "S3_result_always_scoped",
                        "result/condition nodes are scoped to one paper and never merged",
                        1.0,
                        blocked=[{"rule": "S3_result_always_scoped",
                                  "detail": "types %s are source-scoped" % sorted(types)}])
            continue
        if len(types) > 1:
            # keep each type as its own cluster
            by_type: dict[str, list[dict]] = defaultdict(list)
            for m in members:
                by_type[m["type"]].append(m)
            for ctype, group in by_type.items():
                new_cluster(group, "single" if len(group) == 1 else "kept_separate",
                            "S1_type_mismatch",
                            "same surface string used for different object types: %s" % sorted(types),
                            0.9,
                            blocked=[{"rule": "S1_type_mismatch",
                                      "detail": "type collision on %s" % sorted(types)}])
            continue
        conflict = None
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                conflict = _expand_mismatch(members[i], members[j])
                if conflict:
                    break
            if conflict:
                break
        if conflict:
            new_cluster(members, "kept_separate", "S2_acronym_meaning_conflict", conflict, 0.9,
                        blocked=[{"rule": "S2_acronym_meaning_conflict", "detail": conflict}])
            continue
        rule_id, conf, reason = "M1_identical_key", 0.99, "identical normalised label and type"
        if cross_source:
            reason += "; cross-paper identity allowed (same key, same type, no expansion conflict)"
        new_cluster(members, "merged", rule_id, reason, conf)

    # pass 2: documented abbreviations / generic suffixes across different keys
    key_to_cluster = dict(cluster_of)
    clusters_by_id = {c["cluster_id"]: c for c in clusters}
    alias_index: dict[str, str] = {}
    for c in clusters:
        for m in c["members"]:
            for alias in (m.get("expansions") or []):
                alias_index.setdefault(norm_label(alias), c["cluster_id"])

    for c in list(clusters):
        if c["decision"] not in ("single", "merged"):
            continue
        if c["type"] in forbidden:
            continue
        member = c["members"][0]
        target = None
        rule_id = None
        # M2: documented abbreviation of an expansion candidate
        for alias_key, cid in alias_index.items():
            if cid == c["cluster_id"]:
                continue
            other = clusters_by_id[cid]
            if other["type"] != c["type"]:
                continue
            keys = {simple_key(m["key"]) for m in other["members"]}
            if simple_key(c['canonical_key']) in keys and alias_key and simple_key(alias_key) == simple_key(c["canonical_key"]):
                target, rule_id = cid, "M2_documented_abbreviation"
                break
        # M3: generic suffix
        if target is None:
            tokens = norm_label(c["canonical_label"]).split()
            if len(tokens) > 1 and tokens[-1] in generic_suffix:
                stripped = norm_label(" ".join(tokens[:-1]))
                for cid, other in clusters_by_id.items():
                    if cid == c["cluster_id"] or other["type"] != c["type"]:
                        continue
                    if any(m["key"] == stripped for m in other["members"]):
                        target, rule_id = cid, "M3_generic_suffix"
                        break
        if target:
            other = clusters_by_id[target]
            if other["decision"] == "kept_separate":
                continue
            other["members"].extend(c["members"])
            other["decision"] = "merged"
            other["rule"] = rule_id
            other["reason"] = (other.get("reason", "") + " | merged %s via %s"
                               % (c["canonical_label"], rule_id)).strip(" |")
            other["confidence"] = min(other.get("confidence", 0.9), 0.92)
            c["decision"] = "absorbed"
            c["absorbed_into"] = target

    # pass 3: everything else is pending (visible, never silently merged)
    for c in clusters:
        if c["decision"] == "absorbed":
            continue
        if c["decision"] == "single":
            c["decision"] = "single"
    active = [c for c in clusters if c["decision"] != "absorbed"]
    return {
        "clusters": active,
        "index": {m["key"]: c["cluster_id"] for c in active for m in c["members"]},
        "stats": {
            "candidates": len(candidates),
            "clusters": len(active),
            "merged": sum(1 for c in active if c["decision"] == "merged"),
            "kept_separate": sum(1 for c in active if c["decision"] == "kept_separate"),
            "single": sum(1 for c in active if c["decision"] == "single"),
        },
        "policy": policy,
    }


def _canonical_member(members: list[dict]) -> dict:
    """Prefer the label with the most mentions; ties broken by shorter surface."""
    def score(m):
        label = m["labels"].most_common(1)[0][0]
        return (-len(m["mentions"]), len(label), label)
    return sorted(members, key=score)[0]


# --------------------------------------------------------------------------- #
# rule-proposed graph
# --------------------------------------------------------------------------- #
def _cue_match(quote: str, cues: list[str]) -> re.Match | None:
    for cue in cues:
        try:
            match = re.search(cue, quote, re.I)
        except re.error:
            continue
        if match:
            return match
    return None


def autograph(candidates: list[dict], alignment: dict, units: list[dict], sources: list[dict],
              relation_vocab: dict) -> dict:
    """Build a first graph from cue-gated sentence pairs.

    This is a *proposal*: every node gets its mention evidence, every edge gets the
    sentence that triggered it, and nothing is invented.  The agent improves it.
    """
    index = alignment["index"]
    relations = relation_vocab.get("relations", [])
    rel_by_id = {r["id"]: r for r in relations}

    survivors = {k: c for k, c in ((c["key"], c) for c in candidates) if k in index}
    # mentions grouped by paragraph text for fast pair scanning
    para_sentences: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for unit in units:
        para_sentences[(unit["source_id"], unit["paragraph_id"])].append(unit)

    per_sentence: dict[int, list[dict]] = defaultdict(list)
    for key, cand in survivors.items():
        for mention in cand["mentions"]:
            per_sentence[id(mention)] = []  # noqa: F841  (documents intent)
    mention_by_sentence: dict[tuple[str, str, str], list[tuple[str, dict]]] = defaultdict(list)
    for unit in units:
        for key, cand in survivors.items():
            for mention in cand["mentions"]:
                if mention["paragraph_id"] == unit["paragraph_id"] and mention["source_id"] == unit["source_id"]:
                    if mention["sentence"] == unit["sentence"]:
                        mention_by_sentence[(unit["source_id"], unit["paragraph_id"], unit["sentence"])].append((key, mention))

    nodes: list[dict] = []
    node_id_of_key: dict[str, str] = {}
    cluster_nodes: dict[str, str] = {}
    used_ids = set()

    def alloc_node() -> str:
        n = len(used_ids) + 1
        while ("E-%04d" % n) in used_ids:
            n += 1
        nid = "E-%04d" % n
        used_ids.add(nid)
        return nid

    ordered = sorted(survivors.items(), key=lambda kv: (-len(kv[1]["mentions"]), kv[0]))
    for key, cand in ordered:
        cid = index[key]
        if cid in cluster_nodes:
            node_id_of_key[key] = cluster_nodes[cid]
            continue
        nid = alloc_node()
        cluster_nodes[cid] = nid
        node_id_of_key[key] = nid
        cluster = next(c for c in alignment["clusters"] if c["cluster_id"] == cid)
        label = cluster["canonical_label"]
        aliases = sorted({a for a in cand["aliases"] if norm_label(a) != norm_label(label)})
        mention_records = []
        seen = set()
        for mention in cand["mentions"]:
            signature = (mention["source_id"], mention["paragraph_id"], mention["start"], mention["end"])
            if signature in seen:
                continue
            seen.add(signature)
            mention_records.append({
                "source_id": mention["source_id"],
                "paragraph_id": mention["paragraph_id"],
                "quote": mention["sentence"],
                "start": mention["start"],
                "end": mention["end"],
                "surface": mention["surface"],
                "section": mention.get("section"),
            })
            if len(mention_records) >= 12:
                break
        nodes.append({
            "id": nid,
            "type": cand["type"],
            "label": label,
            "aliases": aliases,
            "cluster_id": cid,
            "sources": sorted(cand["sources"]),
            "mentions": mention_records,
            "evidence": mention_records[0] if mention_records else None,
            "derived_from": "rule",
        })

    edges: list[dict] = []
    edge_keys = set()
    used_edges = set()

    def alloc_edge() -> str:
        n = len(used_edges) + 1
        while ("R-%04d" % n) in used_edges:
            n += 1
        rid = "R-%04d" % n
        used_edges.add(rid)
        return rid

    sources_by_id = {s["source_id"]: s for s in sources}
    for (source_id, paragraph_id, sentence), mentions in mention_by_sentence.items():
        unique = {}
        for key, mention in mentions:
            unique.setdefault(key, mention)
        if len(unique) < 2:
            continue
        keys = list(unique.keys())
        conditions = extract_conditions(sentence)
        dataset_labels = sorted({survivors[k]["labels"].most_common(1)[0][0]
                                 for k in unique if survivors[k]["type"] == "dataset"})
        for label in dataset_labels:
            if label.lower() not in [c.lower() for c in conditions]:
                conditions.append(label)
        relation_priority = {r["id"]: i for i, r in enumerate(relations)}
        ordered_mentions = sorted(unique.items(), key=lambda kv: kv[1]["start"])
        proposals = []
        for i in range(len(ordered_mentions)):
            key_a, mention_a = ordered_mentions[i]
            for j in range(i + 1, len(ordered_mentions)):
                key_b, mention_b = ordered_mentions[j]
                if key_a == key_b:
                    continue
                distance = mention_b["start"] - mention_a["end"]
                if distance > 160:
                    continue
                node_a, node_b = survivors[key_a], survivors[key_b]
                midpoint = (mention_a["start"] + mention_b["end"]) / 2.0
                for rel in relations:
                    if node_a["type"] not in rel["subject_types"]:
                        continue
                    if node_b["type"] not in rel["object_types"]:
                        continue
                    match = _cue_match(sentence, rel.get("cues", []))
                    if not match:
                        continue
                    cue_penalty = abs(match.start() - midpoint)
                    if cue_penalty > 120:
                        continue
                    if rel["id"] == "proposed_by":
                        gap = mention_a["start"] - match.end()
                        if gap < -5 or gap > 90:
                            continue
                    proposals.append({
                        "distance": max(0, distance),
                        "cue_penalty": cue_penalty,
                        "priority": relation_priority.get(rel["id"], 99),
                        "a": key_a, "b": key_b, "rel": rel, "match": match,
                        "start": mention_a["start"], "end": mention_b["end"],
                    })
        proposals.sort(key=lambda p: (p["distance"], p["cue_penalty"], p["priority"]))
        used_pairs = set()
        used_nodes = Counter()
        for proposal in proposals:
            if len(used_pairs) >= 3:
                break
            pair = (proposal["a"], proposal["b"])
            if pair in used_pairs:
                continue
            edge_key = (node_id_of_key[proposal["a"]], node_id_of_key[proposal["b"]], source_id, sentence)
            if edge_key in edge_keys:
                continue
            if used_nodes[proposal["a"]] >= 2 or used_nodes[proposal["b"]] >= 2:
                continue
            used_pairs.add(pair)
            used_nodes[proposal["a"]] += 1
            used_nodes[proposal["b"]] += 1
            rel = proposal["rel"]
            match = proposal["match"]
            edge_keys.add(edge_key)
            surnames = [str(x).split()[-1] for x in (sources_by_id[source_id].get("authors") or []) if x]
            voice, voice_reason = classify_voice(sentence, surnames)
            strength = "direct" if voice == "own" else "indirect"
            edges.append({
                "id": alloc_edge(),
                "type": rel["id"],
                "subject": node_id_of_key[proposal["a"]],
                "object": node_id_of_key[proposal["b"]],
                "direction": "subject_to_object",
                "direction_note": "reading order in the evidence sentence; reverse if the wording says otherwise",
                "condition": "; ".join(conditions) if conditions else "",
                "condition_reported": bool(conditions),
                "evidence": {
                    "source_id": source_id,
                    "paragraph_id": paragraph_id,
                    "quote": sentence,
                    "start": proposal["start"],
                    "end": proposal["end"],
                    "strength": strength,
                    "voice": voice,
                    "voice_reason": voice_reason,
                    "cue": match.group(0),
                },
                "asserted": strength in ("direct", "indirect"),
                "confidence": 0.8 if strength == "direct" else 0.6,
                "derived_from": "rule",
            })
    return {
        "nodes": nodes,
        "edges": edges,
        "node_id_of_key": node_id_of_key,
        "stats": {"nodes": len(nodes), "edges": len(edges)},
    }


def add_results(draft: dict, units: list[dict], limit: int = 60) -> dict:
    """Materialise numeric findings as source-scoped result nodes.

    A result node exists so that a number never floats free: it carries the metric,
    the value, the paper, the paragraph and the sentence that states it.  Results are
    never merged across papers (see ``assets/alignment-rules.json``), which is what
    keeps two papers' F1 scores from collapsing into one "consensus" claim.
    """
    nodes = draft.get("nodes") or []
    edges = draft.get("edges") or []
    used = {n["id"] for n in nodes} | {e["id"] for e in edges}

    def next_node_id() -> str:
        n = 0
        for value in used:
            if value.startswith("E-"):
                try:
                    n = max(n, int(value.split("-")[-1]))
                except ValueError:
                    pass
        n += 1
        while ("E-%04d" % n) in used:
            n += 1
        used.add("E-%04d" % n)
        return "E-%04d" % n

    def next_edge_id() -> str:
        n = 0
        for value in used:
            if value.startswith("R-"):
                try:
                    n = max(n, int(value.split("-")[-1]))
                except ValueError:
                    pass
        n += 1
        while ("R-%04d" % n) in used:
            n += 1
        used.add("R-%04d" % n)
        return "R-%04d" % n

    by_sentence: dict[tuple, list[dict]] = defaultdict(list)
    by_paragraph: dict[tuple, list[dict]] = defaultdict(list)
    for node in nodes:
        for mention in node.get("mentions") or []:
            key = (mention.get("source_id"), mention.get("paragraph_id"), mention.get("quote"))
            by_sentence[key].append(node)
            para_key = (mention.get("source_id"), mention.get("paragraph_id"))
            if all(existing["id"] != node["id"] for existing in by_paragraph[para_key]):
                by_paragraph[para_key].append(node)

    made_nodes: list[dict] = []
    made_edges: list[dict] = []
    seen: set[tuple] = set()
    for unit in units:
        key = (unit["source_id"], unit["paragraph_id"], unit["sentence"])
        present = by_sentence.get(key) or []
        if not present:
            continue
        method_nodes = [n for n in present if n["type"] == "method"]
        metric_nodes = [n for n in present if n["type"] == "metric"]
        dataset_nodes = [n for n in present if n["type"] == "dataset"]
        attributed_in_sentence = bool(method_nodes or dataset_nodes)
        if not method_nodes and not dataset_nodes:
            # fall back to the single method discussed in this paragraph, if any
            para_methods = [n for n in by_paragraph.get((unit["source_id"], unit["paragraph_id"]), [])
                            if n["type"] == "method"]
            if len(para_methods) == 1:
                method_nodes = para_methods
        if not method_nodes and not dataset_nodes:
            continue
        sentence = unit["sentence"]
        matches = list(_METRIC_VALUE.finditer(sentence)) or list(_NUMBER_PCT.finditer(sentence))
        for match in matches:
            if len(made_nodes) >= limit:
                break
            if match.re is _METRIC_VALUE:
                metric = norm_ws(match.group("metric"))
                value = match.group("value")
            else:
                metric = "%"
                value = match.group("value")
            tail = sentence[match.end():match.end() + 16]
            if _DELTA_TAIL.search(tail):
                continue
            if value.endswith("."):
                value = value[:-1]
            signature = (unit["source_id"], unit["paragraph_id"], metric.lower(), value)
            if signature in seen:
                continue
            seen.add(signature)
            conditions = extract_conditions(sentence) + [n["label"] for n in dataset_nodes]
            result_node = {
                "id": next_node_id(),
                "type": "result",
                "label": "%s %s" % (metric, value),
                "aliases": [],
                "metric": metric,
                "value": value,
                "cluster_id": None,
                "sources": [unit["source_id"]],
                "attributes": {"condition": "; ".join(dict.fromkeys(conditions))},
                "derived_from": "rule",
                "mentions": [{
                    "source_id": unit["source_id"],
                    "paragraph_id": unit["paragraph_id"],
                    "quote": sentence,
                    "start": unit["start"] + match.start(),
                    "end": unit["start"] + match.end(),
                    "surface": match.group(0),
                    "section": unit.get("section"),
                }],
            }
            result_node["evidence"] = result_node["mentions"][0]
            made_nodes.append(result_node)
            present.append(result_node)
            if attributed_in_sentence:
                span_start = min([result_node["mentions"][0]["start"]] +
                                 [m["start"] for n in (method_nodes or dataset_nodes)
                                  for m in n["mentions"] if m["quote"] == sentence])
                span_end = max([result_node["mentions"][0]["end"]] +
                               [m["end"] for n in (method_nodes or dataset_nodes)
                                for m in n["mentions"] if m["quote"] == sentence])
            else:
                span_start = result_node["mentions"][0]["start"]
                span_end = result_node["mentions"][0]["end"]
            for method in (method_nodes or [])[:1]:
                made_edges.append({
                    "id": next_edge_id(),
                    "type": "achieves" if method["type"] == "method" else "evaluates_on",
                    "subject": method["id"],
                    "object": result_node["id"],
                    "direction": "subject_to_object",
                    "direction_note": "the method is the subject that reaches the value",
                    "condition": "; ".join(dict.fromkeys(conditions)),
                    "condition_reported": bool(conditions),
                    "evidence": {
                        "source_id": unit["source_id"], "paragraph_id": unit["paragraph_id"],
                        "quote": sentence, "start": span_start, "end": span_end,
                        "strength": "direct" if attributed_in_sentence else "inferred",
                        "voice": "own",
                        "voice_reason": ("numeric result reported by the paper itself"
                                         if attributed_in_sentence else
                                         "the number is in this sentence; the method is only named "
                                         "elsewhere in the same paragraph"),
                        "cue": match.group(0),
                    },
                    "asserted": bool(attributed_in_sentence),
                    "confidence": 0.8 if attributed_in_sentence else 0.4,
                    "derived_from": "rule",
                })
            if metric_nodes:
                made_edges.append({
                    "id": next_edge_id(),
                    "type": "measured_by",
                    "subject": result_node["id"],
                    "object": metric_nodes[0]["id"],
                    "direction": "subject_to_object",
                    "direction_note": "the value is measured with this metric",
                    "condition": "",
                    "condition_reported": False,
                    "evidence": {
                        "source_id": unit["source_id"], "paragraph_id": unit["paragraph_id"],
                        "quote": sentence, "start": unit["start"] + match.start(),
                        "end": unit["start"] + match.end(), "strength": "direct",
                        "voice": "own", "voice_reason": "metric named next to its value",
                        "cue": match.group("metric") if match.re is _METRIC_VALUE else "%",
                    },
                    "asserted": True, "confidence": 0.8, "derived_from": "rule",
                })
    draft.setdefault("nodes", []).extend(made_nodes)
    draft.setdefault("edges", []).extend(made_edges)
    return {"result_nodes": len(made_nodes), "result_edges": len(made_edges)}

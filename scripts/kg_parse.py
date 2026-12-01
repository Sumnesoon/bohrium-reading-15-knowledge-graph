"""Input discovery and source parsing for the literature-knowledge-graph skill.

Two input flavours are supported, because a case may ship either:

* **JATS XML** (``primary-publisher.xml`` / ``secondary-publisher.xml`` or any
  ``*.xml``): the authoritative paragraph inventory.  Paragraph IDs come from
  the ``<p id="...">`` attribute when the publisher emitted one; otherwise a
  deterministic ID is synthesised from the enclosing section and the paragraph
  ordinal, and the origin is recorded so nobody mistakes it for a PDF page.
* **Paragraph JSON** (``material.json``, ``primary-material.json``,
  ``secondary-material.json``): a flat index of paragraph records.

Nothing here guesses content.  A file that cannot be parsed produces a
``source`` record with ``status="unparsed"`` and a reason.
"""

from __future__ import annotations

import glob
import os
import re
import xml.etree.ElementTree as ET

from kg_common import (
    KGError,
    norm_ws,
    read_json,
    read_text,
    sha256_file,
    sha256_text,
)

# file-name hints used only to order sources, never to invent metadata
PRIMARY_HINTS = ("primary", "paper-1", "paper1", "source-1", "source1", "main")
SECONDARY_HINTS = ("secondary", "paper-2", "paper2", "source-2", "source2", "added")

PARAGRAPH_CONTAINERS = ("paragraphs", "body_paragraphs", "paras", "content", "blocks")


# --------------------------------------------------------------------------- #
# case
# --------------------------------------------------------------------------- #
def load_case(path: str) -> dict:
    case = read_json(path)
    case.setdefault("case_id", case.get("id") or "case")
    case.setdefault("output_contract", {})
    case.setdefault("materials", [])
    return case


def contract_fields(contract: dict) -> list[str]:
    """Top-level field names the case asks for (best effort, ordered)."""
    if not isinstance(contract, dict):
        return []
    props = contract.get("properties") or {}
    ordered = []
    for key in contract.get("required") or []:
        if key in props or not props:
            ordered.append(key)
    for key in props:
        if key not in ordered:
            ordered.append(key)
    return ordered


def contract_required(contract: dict) -> list[str]:
    if not isinstance(contract, dict):
        return []
    return [k for k in (contract.get("required") or []) if isinstance(k, str)]


# --------------------------------------------------------------------------- #
# discovery
# --------------------------------------------------------------------------- #
def discover(input_dir: str, case: dict | None = None) -> dict:
    """Inventory the case input directory without interpreting file names as facts."""
    input_dir = os.path.abspath(input_dir)
    found: dict[str, list[str]] = {"xml": [], "json": [], "text": [], "pdf": [], "other": []}
    if not os.path.isdir(input_dir):
        raise KGError("input directory not found: %s" % input_dir, code="input_missing")
    for path in sorted(glob.glob(os.path.join(input_dir, "**", "*"), recursive=True)):
        if os.path.isdir(path):
            continue
        base = os.path.basename(path).lower()
        ext = os.path.splitext(base)[1]
        if ext == ".xml":
            found["xml"].append(path)
        elif ext == ".json":
            found["json"].append(path)
        elif ext in (".md", ".txt", ".tsv", ".csv"):
            found["text"].append(path)
        elif ext == ".pdf":
            found["pdf"].append(path)
        else:
            found["other"].append(path)

    named = {os.path.basename(p).lower(): p for p in sum(found.values(), [])}
    reserved = {"case.json", "corpus-manifest.json", "material.json",
                "primary-material.json", "secondary-material.json"}
    material_extra = [
        p for p in found["json"]
        if os.path.basename(p).lower() not in reserved
        and "material" in os.path.basename(p).lower()
    ]
    declared = []
    for entry in (case or {}).get("materials") or []:
        if isinstance(entry, str):
            declared.append(entry)
        elif isinstance(entry, dict):
            declared.append(entry.get("path") or entry.get("file") or entry.get("name") or "")
    return {
        "input_dir": input_dir,
        "files": found,
        "named": named,
        "declared_materials": [d for d in declared if d],
        "case_json": named.get("case.json"),
        "task_md": named.get("task.md"),
        "corpus_manifest": named.get("corpus-manifest.json") or named.get("corpus_manifest.json"),
        "material_index": named.get("material.json"),
        "primary_json": named.get("primary-material.json"),
        "secondary_json": named.get("secondary-material.json"),
        "xml_sources": found["xml"],
        "material_json_extra": material_extra,
    }


# --------------------------------------------------------------------------- #
# JATS
# --------------------------------------------------------------------------- #
_XML_NS = re.compile(r"\{[^}]+\}")


def _tag(elem) -> str:
    return _XML_NS.sub("", elem.tag)


def _text_of(elem) -> str:
    """Flatten an element to text, keeping inline math/italic order."""
    parts: list[str] = []

    def walk(node):
        if node.text:
            parts.append(node.text)
        for child in list(node):
            name = _tag(child)
            if name == "xref":
                # bibliography markers are identifiers, not prose: dropping them keeps
                # quotes readable and stops reference ids becoming entities
                if (child.get("ref-type") or "") != "bibr":
                    walk(child)
                if child.tail:
                    parts.append(child.tail)
                continue
            walk(child)
            if child.tail:
                parts.append(child.tail)

    def walk_children(node):
        walk(node)

    walk(elem)
    return norm_ws("".join(parts))


def _front_meta(root) -> dict:
    meta: dict[str, object] = {
        "doi": None,
        "title": None,
        "authors": [],
        "year": None,
        "journal": None,
        "license": None,
        "license_url": None,
        "article_type": None,
    }
    for aid in root.iter():
        if _tag(aid) == "article-id":
            kind = (aid.get("pub-id-type") or "").lower()
            value = norm_ws("".join(aid.itertext()))
            if kind == "doi" and value:
                meta["doi"] = value
    title = root.find(".//title-group/article-title")
    if title is None:
        title = root.find(".//article-title")
    if title is not None:
        meta["title"] = _text_of(title)
    for contrib in root.findall(".//contrib-group/contrib"):
        if (contrib.get("contrib-type") or "author") not in ("author", ""):
            continue
        surname = contrib.find(".//surname")
        given = contrib.find(".//given-names")
        name = " ".join(
            x for x in [
                norm_ws("".join(given.itertext())) if given is not None else "",
                norm_ws("".join(surname.itertext())) if surname is not None else "",
            ] if x
        )
        if name:
            meta["authors"].append(name)
    for pubdate in root.findall(".//article-meta/pub-date"):
        year = pubdate.find("year")
        if year is not None and norm_ws("".join(year.itertext())):
            meta["year"] = norm_ws("".join(year.itertext()))
            break
    journal = root.find(".//journal-title")
    if journal is not None:
        meta["journal"] = norm_ws("".join(journal.itertext()))
    license_el = root.find(".//permissions/license")
    if license_el is not None:
        href = license_el.get("{http://www.w3.org/1999/xlink}href") or license_el.get("xlink:href")
        text_val = _text_of(license_el)
        meta["license_url"] = href
        lowered = (text_val or "").lower()
        if "creativecommons" in (href or "").lower() or "creative commons" in lowered:
            match = re.search(r"(cc[- ]by[- ]?(?:nc[- ]?)?(?:sa)?[- ]?[0-9.]+)", lowered)
            meta["license"] = (match.group(1).replace("-", " ").upper().replace(" ", "-")
                               if match else "CC-BY")
        elif text_val:
            meta["license"] = text_val[:200]
    art_type = root.get("article-type")
    if art_type:
        meta["article_type"] = art_type
    return meta


def _section_label(sec) -> str:
    title = sec.find("title")
    if title is not None:
        value = _text_of(title)
        if value:
            return value
    return ""


def parse_jats(path: str) -> dict:
    """Parse a JATS article into paragraph records with stable IDs."""
    raw = read_text(path)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise KGError("JATS parse error in %s: %s" % (path, exc), code="bad_xml")

    meta = _front_meta(root)
    paragraphs: list[dict] = []
    order = 0

    def add(kind: str, text: str, section: str, section_id: str, pid: str | None,
            jats_path: str, extra: dict | None = None) -> None:
        nonlocal order
        text = norm_ws(text)
        if not text:
            return
        origin = "jats_p_id" if pid else "synthesized_section_ordinal"
        if not pid:
            slug = section_id or re.sub(r"[^a-z0-9]+", "-", section.lower()).strip("-")[:40] or "body"
            pid = "%s-p%03d" % (slug, order + 1)
        record = {
            "paragraph_id": pid,
            "paragraph_id_origin": origin,
            "kind": kind,
            "section": section,
            "section_id": section_id or None,
            "order": order,
            "jats_path": jats_path,
            "text": text,
            "sentence_count": text.count(". ") + text.count("? ") + 1,
        }
        if extra:
            record.update(extra)
        paragraphs.append(record)
        order += 1

    # abstract
    abstract = root.find(".//article-meta/abstract")
    if abstract is not None:
        for idx, p in enumerate(abstract.findall(".//p")):
            add("abstract", _text_of(p), "Abstract", "abstract", p.get("id"),
                "/article-meta/abstract/p[%d]" % (idx + 1))

    seen_ids: set[str] = set()
    body = root.find(".//body")
    if body is not None:
        def walk_sec(sec, prefix: str, depth: int):
            label = _section_label(sec)
            sec_id = sec.get("id") or ""
            path_label = ("%s > %s" % (prefix, label)).strip(" >") if prefix else label
            if not sec_id:
                sec_id = re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-").lower()[:32] or "sec"
            local_order = 0
            for child in list(sec):
                name = _tag(child)
                if name == "p":
                    local_order += 1
                    pid = child.get("id")
                    if pid and pid in seen_ids:
                        pid = None
                    if pid:
                        seen_ids.add(pid)
                    add("body", _text_of(child), path_label, sec_id, pid,
                        "/body/sec[%s]/p[%d]" % (sec_id, local_order))
                elif name == "sec":
                    walk_sec(child, path_label, depth + 1)
                elif name in ("fig", "table-wrap"):
                    cap = child.find("caption")
                    if cap is None:
                        cap = child.find("label")
                    if cap is not None:
                        add("caption", _text_of(cap), path_label, sec_id, child.get("id"),
                            "/body/%s[%s]" % (name, child.get("id") or "?"))

        for idx, child in enumerate(list(body)):
            name = _tag(child)
            if name == "sec":
                walk_sec(child, "", 1)
            elif name == "p":
                pid = child.get("id")
                add("body", _text_of(child), "", "body", pid, "/body/p[%d]" % (idx + 1))

    # figure/table captions outside body (floats-group)
    for caption in root.findall(".//floats-group/fig/caption"):
        add("caption", _text_of(caption), "Floats", "floats", None, "/floats-group/fig/caption")

    if not paragraphs:
        raise KGError("no paragraph text found in %s" % path, code="no_paragraphs")

    return {
        "kind": "jats",
        "path": path,
        "meta": meta,
        "paragraphs": paragraphs,
        "sha256": sha256_text(raw),
        "byte_size": len(raw.encode("utf-8")),
        "notes": [],
    }


# --------------------------------------------------------------------------- #
# paragraph JSON
# --------------------------------------------------------------------------- #
def _paragraph_records(obj, default_section: str = "Body") -> list[dict]:
    """Pull paragraph records out of an arbitrary JSON shape, keeping IDs."""
    records: list[dict] = []

    def add(text: str, pid: str | None, section: str, origin: str, extra: dict | None = None):
        text = norm_ws(text)
        if not text:
            return
        rec = {
            "paragraph_id": pid or "p%03d" % (len(records) + 1),
            "paragraph_id_origin": origin if pid else "synthesized_sequence",
            "kind": "body",
            "section": norm_ws(section) or default_section,
            "section_id": None,
            "order": len(records),
            "jats_path": None,
            "text": text,
            "sentence_count": text.count(". ") + 1,
        }
        if extra:
            rec.update(extra)
        records.append(rec)

    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, str):
                add(item, None, default_section, "synthesized_sequence")
            elif isinstance(item, dict):
                text_val = item.get("text") or item.get("paragraph") or item.get("content") or ""
                pid = item.get("paragraph_id") or item.get("pid") or item.get("id")
                add(text_val, pid, item.get("section") or default_section,
                    "material_json_id" if pid else "synthesized_sequence",
                    {k: v for k, v in item.items() if k in ("table", "figure", "label", "caption")})
        return records

    if isinstance(obj, dict):
        for key in PARAGRAPH_CONTAINERS:
            if isinstance(obj.get(key), list):
                inner = obj[key]
                for item in inner:
                    if isinstance(item, str):
                        add(item, None, default_section, "synthesized_sequence")
                    elif isinstance(item, dict):
                        text_val = item.get("text") or item.get("paragraph") or item.get("content") or ""
                        pid = item.get("paragraph_id") or item.get("pid") or item.get("id")
                        add(text_val, pid,
                            item.get("section") or item.get("section_title") or default_section,
                            "material_json_id" if pid else "synthesized_sequence")
                if records:
                    return records
        # sections mapping: {section: [paragraphs]}
        for key, value in obj.items():
            if isinstance(value, list) and value and all(
                isinstance(v, (str, dict)) for v in value
            ):
                for item in value:
                    if isinstance(item, str):
                        add(item, None, key, "synthesized_sequence")
                    else:
                        add(item.get("text") or item.get("content") or "", item.get("id"), key,
                            "material_json_id" if item.get("id") else "synthesized_sequence")
            elif isinstance(value, str) and len(value) > 80:
                add(value, None, key, "synthesized_sequence")
    return records


def parse_material_json(path: str, obj=None) -> dict:
    if obj is None:
        obj = read_json(path)
    meta = {}
    if isinstance(obj, dict):
        for key in ("doi", "title", "authors", "year", "journal", "license", "source_id", "id"):
            if key in obj and not isinstance(obj[key], (list, dict)):
                meta[key] = obj[key]
        for key in ("metadata", "meta", "paper", "source"):
            if isinstance(obj.get(key), dict):
                for k2 in ("doi", "title", "authors", "year", "journal", "license"):
                    if k2 in obj[key] and k2 not in meta:
                        meta[k2] = obj[key][k2]
    paragraphs = _paragraph_records(obj)
    if not paragraphs:
        raise KGError("no paragraph records in %s" % path, code="no_paragraphs")
    return {
        "kind": "text-material",
        "path": path,
        "meta": meta,
        "paragraphs": paragraphs,
        "sha256": sha256_file(path),
        "byte_size": os.path.getsize(path),
        "notes": [],
    }


# --------------------------------------------------------------------------- #
# corpus assembly
# --------------------------------------------------------------------------- #
def _manifest_entries(manifest: dict | None) -> list[dict]:
    if not manifest:
        return []
    for key in ("papers", "sources", "corpus", "documents", "items"):
        value = manifest.get(key)
        if isinstance(value, list):
            return [v for v in value if isinstance(v, dict)]
    if isinstance(manifest, list):
        return [v for v in manifest if isinstance(v, dict)]
    return []


def _match_manifest_entry(entry: dict, path: str, index: int) -> bool:
    base = os.path.basename(path).lower()
    for key in ("path", "file", "filename", "material", "source_file"):
        value = entry.get(key)
        if isinstance(value, str) and value and os.path.basename(value).lower() == base:
            return True
    if entry.get("index") == index:
        return True
    return False


def build_sources(discovery: dict) -> tuple[list[dict], list[str]]:
    """Turn discovered files into ordered source records (primary first)."""
    notes: list[str] = []
    manifest = None
    if discovery.get("corpus_manifest"):
        try:
            manifest = read_json(discovery["corpus_manifest"])
        except KGError as exc:
            notes.append("corpus-manifest unreadable: %s" % exc)
    entries = _manifest_entries(manifest)

    candidates: list[dict] = []
    # 1) JATS XML first: it carries the authoritative paragraph inventory.
    preferred = []
    for path in discovery["xml_sources"]:
        base = os.path.basename(path).lower()
        if any(h in base for h in PRIMARY_HINTS):
            preferred.append((0, path))
        elif any(h in base for h in SECONDARY_HINTS):
            preferred.append((2, path))
        else:
            preferred.append((1, path))
    preferred.sort(key=lambda item: (item[0], item[1]))
    for rank, path in preferred:
        try:
            parsed = parse_jats(path)
            parsed["_rank"] = rank
            candidates.append(parsed)
        except KGError as exc:
            notes.append("unparsed XML %s: %s" % (os.path.basename(path), exc))
            candidates.append({
                "kind": "unparsed",
                "path": path,
                "meta": {},
                "paragraphs": [],
                "sha256": sha256_file(path),
                "byte_size": os.path.getsize(path),
                "notes": [str(exc)],
                "_rank": rank,
            })

    # 2) paragraph JSON when no XML (or as an additional source)
    parsed_ranks = {candidate.get("_rank") for candidate in candidates if candidate.get("paragraphs")}
    for key, rank in (("primary_json", 0), ("secondary_json", 2), ("material_index", 1)):
        path = discovery.get(key)
        if not path:
            continue
        if candidates and key == "material_index":
            # material.json is an aggregate index; keep it for cross-check only
            continue
        if rank in parsed_ranks:
            notes.append("%s skipped: the same paper is already parsed from JATS"
                         % os.path.basename(path))
            continue
        try:
            parsed = parse_material_json(path)
            parsed["_rank"] = rank
            candidates.append(parsed)
            parsed_ranks.add(rank)
        except KGError as exc:
            notes.append("unparsed material %s: %s" % (os.path.basename(path), exc))

    # 3) any other *material*.json the case ships under a different name
    parsed_dois = {(c.get("meta") or {}).get("doi") for c in candidates if c.get("paragraphs")}
    for path in discovery.get("material_json_extra") or []:
        try:
            parsed = parse_material_json(path)
        except KGError as exc:
            notes.append("unparsed material %s: %s" % (os.path.basename(path), exc))
            continue
        doi = (parsed.get("meta") or {}).get("doi")
        if doi and doi in parsed_dois:
            notes.append("%s skipped: the same paper is already parsed" % os.path.basename(path))
            continue
        parsed["_rank"] = 1
        candidates.append(parsed)
        if doi:
            parsed_dois.add(doi)

    if not candidates:
        if discovery["files"]["pdf"]:
            notes.append("only PDF input present; PDF text extraction is out of scope for this skill "
                         "(use pdf-text-tool / OCR first and pass paragraph JSON)")
        return [], notes

    sources: list[dict] = []
    used_ids: set[str] = set()
    for index, cand in enumerate(candidates):
        meta = dict(cand.get("meta") or {})
        entry = None
        for ent in entries:
            if _match_manifest_entry(ent, cand["path"], index):
                entry = ent
                break
        if entry is None and entries and index < len(entries):
            entry = entries[index]
        entry = entry or {}
        doi = meta.get("doi") or entry.get("doi")
        title = meta.get("title") or entry.get("title")
        authors = meta.get("authors") or entry.get("authors")
        license_val = meta.get("license") or entry.get("license")
        year = meta.get("year") or entry.get("year")
        journal = meta.get("journal") or entry.get("journal")

        source_id = doi or entry.get("source_id") or entry.get("id") or (
            "src-" + (cand.get("sha256") or sha256_file(cand["path"]))[:12]
        )
        if source_id in used_ids:
            source_id = source_id + "#%d" % (len(used_ids) + 1)
        used_ids.add(source_id)

        role = "primary" if cand.get("_rank") == 0 else ("secondary" if cand.get("_rank") == 2 else "other")
        sources.append({
            "source_id": source_id,
            "role": role,
            "kind": cand["kind"],
            "path": cand["path"],
            "file_name": os.path.basename(cand["path"]),
            "title": title,
            "authors": authors if isinstance(authors, list) else ([authors] if authors else []),
            "doi": doi,
            "year": year,
            "journal": journal,
            "license": license_val,
            "license_url": meta.get("license_url"),
            "sha256": cand.get("sha256"),
            "byte_size": cand.get("byte_size"),
            "paragraphs": cand.get("paragraphs") or [],
            "notes": cand.get("notes") or [],
            "status": "parsed" if cand.get("paragraphs") else "unparsed",
        })

    sources.sort(key=lambda s: (0 if s["role"] == "primary" else 1 if s["role"] == "secondary" else 2))
    return sources, notes

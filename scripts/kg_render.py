"""Figure rendering with graceful degradation.

Three renderers are attempted in order: matplotlib, Pillow, then a pure-stdlib
SVG.  Whichever runs is recorded next to the figure, so a reviewer knows what
produced the image.  The layout is deterministic (columns by node type, sorted
labels) so two runs on the same graph produce the same picture.
"""

from __future__ import annotations

import os
from collections import defaultdict

from kg_common import norm_label

TYPE_ORDER = ["researcher", "method", "dataset", "task", "metric", "result", "condition", "venue"]
TYPE_COLORS = {
    "researcher": (255, 237, 213),
    "method": (219, 234, 254),
    "dataset": (220, 252, 231),
    "task": (254, 249, 195),
    "metric": (250, 232, 255),
    "result": (255, 228, 230),
    "condition": (224, 231, 255),
    "venue": (241, 245, 249),
}
TYPE_EDGE_COLORS = {
    "researcher": "#f59e0b", "method": "#2563eb", "dataset": "#16a34a", "task": "#ca8a04",
    "metric": "#c026d3", "result": "#e11d48", "condition": "#4f46e5", "venue": "#64748b",
}


def layout(graph: dict, max_nodes: int = 44) -> dict:
    nodes = list(graph.get("nodes") or [])
    degree = defaultdict(int)
    for edge in graph.get("edges") or []:
        degree[edge.get("subject")] += 1
        degree[edge.get("object")] += 1
    nodes.sort(key=lambda n: (TYPE_ORDER.index(n["type"]) if n.get("type") in TYPE_ORDER else 99,
                              -degree.get(n.get("id"), 0), str(n.get("label"))))
    kept = nodes[:max_nodes]
    truncated = len(nodes) - len(kept)
    columns: dict[str, list[dict]] = defaultdict(list)
    for node in kept:
        columns[node.get("type") or "unknown"].append(node)
    order = [t for t in TYPE_ORDER if t in columns] + [t for t in columns if t not in TYPE_ORDER]
    positions: dict[str, tuple[float, float]] = {}
    width = 1.0 / max(len(order), 1)
    for col_index, node_type in enumerate(order):
        members = columns[node_type]
        for row_index, node in enumerate(members):
            x = (col_index + 0.5) * width
            y = (row_index + 1.0) / (len(members) + 1.0)
            positions[node["id"]] = (x, y)
    return {"positions": positions, "columns": order, "nodes": kept, "truncated": truncated,
            "degree": dict(degree)}


def _caption(graph: dict, info: dict, renderer: str) -> str:
    stats = graph.get("stats") or {}
    lines = [
        "Figure 1 - evidence-bound literature knowledge graph",
        "renderer: %s" % renderer,
        "nodes: %d (%d drawn)  edges: %d" % (stats.get("nodes", len(info["nodes"])),
                                             len(info["nodes"]), stats.get("edges", 0)),
        "columns (node types): %s" % ", ".join(info["columns"]),
        "edge style: solid = asserted (direct/indirect), dashed = inferred only",
        "node border: thick = concept shared by both papers, thin = single paper",
    ]
    if info["truncated"]:
        lines.append("truncated: %d low-degree nodes not drawn (present in graph.json)" % info["truncated"])
    return "\n".join(lines) + "\n"


def render_graph(graph: dict, outdir: str) -> dict:
    os.makedirs(outdir, exist_ok=True)
    info = layout(graph)
    result = {"figure": None, "renderer": None, "caption": None, "attempts": []}
    caption = _caption(graph, info, "pending")
    attempts = []

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import FancyBboxPatch

        fig, ax = plt.subplots(figsize=(16, 10), dpi=110)
        ax.set_axis_off()
        ax.set_xlim(-0.02, 1.02)
        ax.set_ylim(0, 1.02)
        for edge in graph.get("edges") or []:
            if edge.get("subject") not in info["positions"] or edge.get("object") not in info["positions"]:
                continue
            x1, y1 = info["positions"][edge["subject"]]
            x2, y2 = info["positions"][edge["object"]]
            asserted = edge.get("asserted")
            ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                        arrowprops=dict(arrowstyle="->", lw=1.1,
                                        color="#94a3b8" if not asserted else "#475569",
                                        linestyle="-" if asserted else (0, (4, 3)),
                                        shrinkA=34, shrinkB=34))
            if len(graph.get("edges") or []) <= 30:
                ax.text((x1 + x2) / 2, (y1 + y2) / 2 + 0.012, edge.get("type"),
                        fontsize=6.5, color="#334155", ha="center")
        for node in info["nodes"]:
            x, y = info["positions"][node["id"]]
            color = tuple(c / 255 for c in TYPE_COLORS.get(node.get("type"), (241, 245, 249)))
            box = FancyBboxPatch((x - 0.075, y - 0.022), 0.15, 0.044,
                                 boxstyle="round,pad=0.006", linewidth=2.0 if len(node.get("sources") or []) > 1 else 0.8,
                                 edgecolor="#0f172a" if len(node.get("sources") or []) > 1 else "#64748b",
                                 facecolor=color, zorder=3)
            ax.add_patch(box)
            label = str(node.get("label"))[:34]
            ax.text(x, y + 0.004, label, fontsize=7.2, ha="center", va="center", zorder=4)
            ax.text(x, y - 0.013, node.get("type"), fontsize=5.6, color="#475569",
                    ha="center", va="center", zorder=4)
        for index, node_type in enumerate(info["columns"]):
            x = (index + 0.5) / max(len(info["columns"]), 1)
            ax.text(x, 0.995, node_type, fontsize=9, weight="bold", ha="center", va="top",
                    color=TYPE_EDGE_COLORS.get(node_type, "#334155"))
        ax.set_title("Evidence-bound literature knowledge graph  (solid = asserted, dashed = inferred)",
                     fontsize=11, loc="left")
        path = os.path.join(outdir, "graph.png")
        fig.savefig(path, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        attempts.append({"renderer": "matplotlib", "ok": True})
        result.update({"figure": path, "renderer": "matplotlib"})
        caption = _caption(graph, info, "matplotlib")
        from kg_common import write_text
        result["caption"] = write_text(os.path.join(outdir, "graph.caption.txt"), caption)
        return result
    except Exception as exc:  # pragma: no cover - depends on the image
        attempts.append({"renderer": "matplotlib", "ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})

    try:
        from PIL import Image, ImageDraw, ImageFont

        width, height = 1800, 1100
        image = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(image)

        def font(size):
            try:
                return ImageFont.truetype("DejaVuSans.ttf", size)
            except Exception:
                return ImageFont.load_default()

        def px(x, y):
            margin = 60
            return margin + x * (width - 2 * margin), margin + (1 - y) * (height - 2 * margin)

        for edge in graph.get("edges") or []:
            if edge.get("subject") not in info["positions"] or edge.get("object") not in info["positions"]:
                continue
            x1, y1 = px(*info["positions"][edge["subject"]])
            x2, y2 = px(*info["positions"][edge["object"]])
            color = (71, 85, 105) if edge.get("asserted") else (203, 213, 225)
            draw.line([(x1, y1), (x2, y2)], fill=color, width=2)
            if len(graph.get("edges") or []) <= 30:
                draw.text(((x1 + x2) / 2, (y1 + y2) / 2 - 14), str(edge.get("type")),
                          fill=(51, 65, 85), font=font(12))
        for node in info["nodes"]:
            x, y = px(*info["positions"][node["id"]])
            color = TYPE_COLORS.get(node.get("type"), (241, 245, 249))
            box = [x - 95, y - 22, x + 95, y + 22]
            draw.rounded_rectangle(box, radius=8, fill=color,
                                   outline=(15, 23, 42) if len(node.get("sources") or []) > 1 else (100, 116, 139),
                                   width=3 if len(node.get("sources") or []) > 1 else 1)
            label = str(node.get("label"))[:34]
            tw = draw.textlength(label, font=font(13))
            draw.text((x - tw / 2, y - 15), label, fill=(15, 23, 42), font=font(13))
            sub = str(node.get("type"))
            tw2 = draw.textlength(sub, font=font(10))
            draw.text((x - tw2 / 2, y + 2), sub, fill=(71, 85, 105), font=font(10))
        for index, node_type in enumerate(info["columns"]):
            x = 60 + (index + 0.5) / max(len(info["columns"]), 1) * (width - 120)
            draw.text((x - 30, 20), node_type, fill=(51, 65, 85), font=font(20))
        draw.text((60, 60), "Evidence-bound literature knowledge graph "
                            "(solid = asserted, dashed = inferred)", fill=(15, 23, 42), font=font(20))
        path = os.path.join(outdir, "graph.png")
        image.save(path)
        attempts.append({"renderer": "pillow", "ok": True})
        result.update({"figure": path, "renderer": "pillow"})
        caption = _caption(graph, info, "pillow")
        from kg_common import write_text
        result["caption"] = write_text(os.path.join(outdir, "graph.caption.txt"), caption)
        return result
    except Exception as exc:  # pragma: no cover
        attempts.append({"renderer": "pillow", "ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})

    # stdlib SVG fallback
    from kg_common import write_text
    width, height = 1400, 900

    def px(x, y):
        margin = 80
        return margin + x * (width - 2 * margin), margin + (1 - y) * (height - 2 * margin)

    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
             % (width, height, width, height),
             '<rect width="100%" height="100%" fill="white"/>']
    for edge in graph.get("edges") or []:
        if edge.get("subject") not in info["positions"] or edge.get("object") not in info["positions"]:
            continue
        x1, y1 = px(*info["positions"][edge["subject"]])
        x2, y2 = px(*info["positions"][edge["object"]])
        dash = "" if edge.get("asserted") else ' stroke-dasharray="6,4"'
        parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#94a3b8" stroke-width="1.4"%s/>'
                     % (x1, y1, x2, y2, dash))
    for node in info["nodes"]:
        x, y = px(*info["positions"][node["id"]])
        color = TYPE_COLORS.get(node.get("type"), (241, 245, 249))
        parts.append('<rect x="%.1f" y="%.1f" width="170" height="40" rx="8" fill="#%02x%02x%02x" stroke="#64748b"/>'
                     % (x - 85, y - 20, *color))
        parts.append('<text x="%.1f" y="%.1f" font-family="Helvetica" font-size="12" text-anchor="middle">%s</text>'
                     % (x, y + 4, str(node.get("label")).replace("&", "&amp;").replace("<", "&lt;")[:34]))
    parts.append("</svg>")
    path = os.path.join(outdir, "graph.svg")
    write_text(path, "\n".join(parts))
    attempts.append({"renderer": "svg", "ok": True})
    result.update({"figure": path, "renderer": "svg"})
    result["caption"] = write_text(os.path.join(outdir, "graph.caption.txt"),
                                   _caption(graph, info, "svg"))
    result["attempts"] = attempts
    return result


def render_evidence_panel(graph: dict, queries: list[dict], outdir: str) -> dict:
    """A second figure: evidence strength per source and query outcome."""
    os.makedirs(outdir, exist_ok=True)
    edges = graph.get("edges") or []
    per_source = defaultdict(lambda: {"direct": 0, "indirect": 0, "inferred": 0})
    for edge in edges:
        source = (edge.get("evidence") or {}).get("source_id") or "unknown"
        strength = (edge.get("evidence") or {}).get("strength") or "indirect"
        per_source[source][strength] = per_source[source].get(strength, 0) + 1
    sources = sorted(per_source)
    query_status = defaultdict(int)
    for query in queries or []:
        query_status[query.get("status") or "unknown"] += 1

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.6), dpi=120)
        colors = {"direct": "#0f766e", "indirect": "#f59e0b", "inferred": "#e11d48"}
        bottoms = [0] * len(sources)
        for strength in ("direct", "indirect", "inferred"):
            values = [per_source[s][strength] for s in sources]
            ax1.bar(range(len(sources)), values, bottom=bottoms, label=strength, color=colors[strength])
            bottoms = [b + v for b, v in zip(bottoms, values)]
        ax1.set_xticks(range(len(sources)))
        ax1.set_xticklabels([s[:18] for s in sources], rotation=20, ha="right", fontsize=7)
        ax1.set_ylabel("edges")
        ax1.set_title("Evidence strength per source")
        ax1.legend(fontsize=7)
        ax2.bar(list(query_status), list(query_status.values()), color="#2563eb")
        ax2.set_title("Query outcomes")
        ax2.set_ylabel("queries")
        fig.tight_layout()
        path = os.path.join(outdir, "evidence-panel.png")
        fig.savefig(path, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        return {"figure": path, "renderer": "matplotlib"}
    except Exception:
        pass

    try:
        from PIL import Image, ImageDraw, ImageFont

        def font(size):
            try:
                return ImageFont.truetype("DejaVuSans.ttf", size)
            except Exception:
                return ImageFont.load_default()

        width, height = 1200, 460
        image = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(image)
        colors = {"direct": (15, 118, 110), "indirect": (245, 158, 11), "inferred": (225, 29, 72)}
        left, top, bar_w, gap = 60, 60, 40, 20
        maximum = max([sum(per_source[s].values()) for s in sources] + [1])
        for index, source in enumerate(sources):
            x = left + index * (bar_w + gap)
            y = 360
            for strength in ("direct", "indirect", "inferred"):
                value = per_source[source][strength]
                h = int(value / maximum * 260)
                if h:
                    draw.rectangle([x, y - h, x + bar_w, y], fill=colors[strength])
                    y -= h
            draw.text((x - 10, 370), source[:14], fill=(30, 41, 59), font=font(11))
        draw.text((left, 20), "Evidence strength per source (direct / indirect / inferred)",
                  fill=(15, 23, 42), font=font(18))
        path = os.path.join(outdir, "evidence-panel.png")
        image.save(path)
        return {"figure": path, "renderer": "pillow"}
    except Exception:
        return {"figure": None, "renderer": None}

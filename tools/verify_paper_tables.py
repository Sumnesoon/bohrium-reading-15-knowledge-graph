"""Verify two demo JATS tables and plot their reported values."""
import argparse
import csv
import json
import re
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree


def content(element):
    return " ".join("".join(element.itertext()).split())


def table_rows(article, table_id):
    table = article.find(f".//table-wrap[@id='{table_id}']")
    if table is None:
        raise ValueError(f"Missing table {table_id}")
    return [[content(cell) for cell in row] for row in table.findall(".//tr")]


def read_edt(article):
    heading, conditions, *rows = table_rows(article, "table-2")
    if heading[-1] != "F1 (%)" or conditions != ["", "w/o EDT", "w/ EDT"]:
        raise ValueError("Unexpected EDT Table 2 columns")
    return [(model, Decimal(before), Decimal(after)) for model, before, after in rows]


def read_pcre(article):
    panels = {}
    for dataset, table_id in (
        ("FewRel", "entropy-28-00069-t001"),
        ("TACRED", "entropy-28-00069-t002"),
    ):
        heading, metrics, *rows = table_rows(article, table_id)
        counts = [int(re.fullmatch(r"m\s*=\s*(\d+)", label)[1]) for label in heading[1:]]
        if metrics != ["F1", "NMI", "ARI"] * len(counts):
            raise ValueError(f"Unexpected columns in {table_id}")
        f1 = {}
        for model, *numbers in rows:
            if len(numbers) != len(metrics):
                raise ValueError(f"Malformed row in {table_id}: {model}")
            f1[model] = [Decimal(value) for value in numbers[::3]]
        panels[dataset] = (table_id, counts, f1)
    return panels


def verify(edt, panels):
    gains = {name: after - before for name, before, after in edt}
    if gains != {"BERT": Decimal("0.6"), "ELECTRA": Decimal("0.4"), "RoBERTa": Decimal("1.7")}:
        raise ValueError(f"EDT gains differ from the published Table 2 values: {gains}")
    for dataset, (table_id, counts, f1) in panels.items():
        expected_counts = {"FewRel": [15, 20, 30, 40], "TACRED": [10, 15, 20]}[dataset]
        expected_anchor = {"FewRel": Decimal("71.91"), "TACRED": Decimal("66.72")}[dataset]
        if counts != expected_counts or f1["PCRE"][-1] != expected_anchor:
            raise ValueError(f"Published F1 anchor or test settings changed in {table_id}")
        if not f1["PCRE"][-1] > f1["MultiPrompt"][-1] > f1["MTB"][-1]:
            raise ValueError(f"Reported endpoint order differs from Figure 4 in {table_id}")
        for method, scores in f1.items():
            if method != "PCRE" and any(a <= b for a, b in zip(f1["PCRE"], scores)):
                raise ValueError(f"PCRE does not lead {method} at every setting in {table_id}")



def extract_parameters(article, doi, patterns):
    paragraphs = [content(p) for p in article.findall(".//body//p")]
    parameters = {}
    for label, pattern in patterns.items():
        matches = [match.groups() for paragraph in paragraphs
                   if (match := re.search(pattern, paragraph))]
        if len(matches) != 1:
            raise ValueError(f"{doi}: expected one source match for {label}, found {len(matches)}")
        values = matches[0]
        parameters[label] = values[0] if len(values) == 1 else values
    return {"doi": doi, "parameters_as_reported": parameters}


def save_csv(path, edt, panels):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["doi", "table_id", "dataset", "model", "condition", "f1_percent"])
        for model, before, after in edt:
            writer.writerow(["10.7717/peerj-cs.2311", "table-2", "TACRED", model, "w/o EDT", before])
            writer.writerow(["10.7717/peerj-cs.2311", "table-2", "TACRED", model, "w/ EDT", after])
        for dataset, (table_id, counts, f1) in panels.items():
            for model, scores in f1.items():
                for count, score in zip(counts, scores):
                    writer.writerow(["10.3390/e28010069", table_id, dataset, model, f"m={count}", score])



def plot(path, edt, panels):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1290, 480), "white")
    draw = ImageDraw.Draw(image)
    ink, muted, grid = "#152337", "#536477", "#dce4ec"
    colors = ("#146d8c", "#aa4b18", "#367051")
    title = ImageFont.load_default(size=25)
    label = ImageFont.load_default(size=16)
    small = ImageFont.load_default(size=14)
    draw.text((38, 22), "Reported relation extraction results", font=title, fill=ink)
    draw.text((38, 59), "F1 (%)  |  EDT Table 2 and PCRE Tables 1 and 2", font=label, fill=muted)

    def panel(index, name, labels, limits, ticks, series, x_label, connect):
        left = 62 + 420 * index
        right = left + 344
        top, bottom = 145, 344
        low, high = limits
        margin = 12
        positions = labels if connect else range(len(labels))
        first, last = positions[0], positions[-1]
        points = [left + margin + (position - first) * (right - left - 2 * margin) / (last - first)
                  for position in positions]

        def y(value):
            return bottom - (float(value) - low) * (bottom - top) / (high - low)

        draw.text((left, 112), name, font=label, fill=ink)
        for tick in ticks:
            ordinate = y(tick)
            draw.line((left, ordinate, right, ordinate), fill=grid, width=1)
            draw.text((left - 9, ordinate), str(tick), font=small, fill=muted, anchor="rm")
        for x, tick in zip(points, labels):
            draw.text((x, bottom + 13), str(tick), font=small, fill=muted, anchor="mt")
        for i, (name, values) in enumerate(series):
            color = colors[i]
            coords = [(x, y(value)) for x, value in zip(points, values)]
            if connect:
                draw.line(coords, fill=color, width=3)
            for x, ordinate in coords:
                draw.ellipse((x - 4, ordinate - 4, x + 4, ordinate + 4), fill=color)
            lx = left + i * 113
            draw.ellipse((lx, 432, lx + 8, 440), fill=color)
            draw.text((lx + 13, 429), name, font=small, fill=ink)
        draw.text(((left + right) / 2, 391), x_label, font=small, fill=muted, anchor="mt")

    names, before, after = zip(*edt)
    panel(0, "EDT on TACRED", names, (68, 74), range(68, 75, 2),
          [("Without EDT", before), ("With EDT", after)], "Encoder", False)
    for index, (dataset, (_, counts, scores)) in enumerate(panels.items(), 1):
        series = [(method, scores[method]) for method in ("PCRE", "MTB", "MultiPrompt")]
        panel(index, f"PCRE on {dataset}", counts, (54, 86), range(55, 86, 5),
              series, "Unseen test relations (m)", True)
    image.save(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    primary = ElementTree.parse(args.input / "primary-publisher.xml")
    secondary = ElementTree.parse(args.input / "secondary-publisher.xml")
    edt, panels = read_edt(primary), read_pcre(secondary)
    verify(edt, panels)
    settings = [
        extract_parameters(primary, "10.7717/peerj-cs.2311", {
            "base_layers_hidden_size_parameters": r"base-scaled model consists of (\d+) transformer layers, with a hidden size of (\d+) and (\d+M) trainable parameters",
            "large_layers_hidden_size_parameters": r"large-scaled model consists of (\d+) transformer layers, with a hidden size of ([\d,]+) and (\d+ M) trainable parameters",
            "dropout": r"dropout of ([\d.]+) to all the transformer and FNN layers",
            "learning_rate_transformer_and_other_layers": r"learning rate of (\S+) for the transformer layers and (\S+) for the other layers",
            "optimizer": r"We use (AdamW) \(",
        }),
        extract_parameters(secondary, "10.3390/e28010069", {
            "bert_learning_rate_and_optimizer": r"set the learning rate for it to (.*?) with an (Adam) optimizer",
            "contrastive_temperature": r"temperature for contrastive objectives is selected as ([\d.]+) across",
            "loss_weights_lambda1_lambda2_lambda3": r"set to ([\d.]+), ([\d.]+), and ([\d.]+), respectively",
            "epochs_batch_size_max_tokens": r"train them for (\d+) epochs\. During training, each mini-batch contains (\d+) pieces of instances and each instance is restricted to (\d+) word tokens",
            "figure_4_shots_per_training_relation": r"varying the number of training instances of each relation in \[([^\]]+)\] shots",
        }),
    ]
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "parameters.json").write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    save_csv(args.output / "reported-f1.csv", edt, panels)
    plot(args.output / "reported-f1.png", edt, panels)
    print("Published F1 values verified for EDT Table 2 and PCRE Tables 1 and 2.")


if __name__ == "__main__":
    main()

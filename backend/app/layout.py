"""Turn positioned words into visual lines, keeping columns apart.

A line is {"t": text, "s": [{"t", "b", "c"}]} where each segment is a run of words with no
column gap, "b" is its box as fractions of the page (x0, y0, x1, y1) and "c" its confidence 0-1.
Boxes are what lets the interface show a reviewer where a value came from.
"""


def build_lines(words: list[dict], width: float, height: float) -> list[dict]:
    """words: {"t", "x0", "y0", "x1", "y1", "c"} in page units, y growing downwards."""
    words = [w for w in words if w["t"].strip()]
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["y0"] + w["y1"]) / 2):
        mid = (w["y0"] + w["y1"]) / 2
        # Compare with the last few rows only: rows arrive top to bottom.
        for row in reversed(rows[-3:]):
            top, bottom = min(r["y0"] for r in row), max(r["y1"] for r in row)
            ref = (sum(r["y0"] + r["y1"] for r in row)) / (2 * len(row))
            if abs(mid - ref) < 0.5 * min(bottom - top, w["y1"] - w["y0"]) + 0.5:
                row.append(w)
                break
        else:
            rows.append([w])
    lines = []
    for row in sorted(rows, key=lambda r: min(w["y0"] for w in r)):
        row.sort(key=lambda w: w["x0"])
        size = sorted(w["y1"] - w["y0"] for w in row)[len(row) // 2] or 1
        runs = [[row[0]]]
        for w in row[1:]:
            (runs.append([w]) if w["x0"] - runs[-1][-1]["x1"] > 1.1 * size else runs[-1].append(w))
        segs = [{"t": " ".join(w["t"] for w in run),
                 "b": [round(min(w["x0"] for w in run) / width, 4), round(min(w["y0"] for w in run) / height, 4),
                       round(max(w["x1"] for w in run) / width, 4), round(max(w["y1"] for w in run) / height, 4)],
                 "c": round(min(w.get("c", 1.0) for w in run), 2)} for run in runs]
        lines.append({"t": " | ".join(s["t"] for s in segs), "s": segs})
    return lines


def text_of(lines: list[dict]) -> str:
    return "\n".join(line["t"] for line in lines)

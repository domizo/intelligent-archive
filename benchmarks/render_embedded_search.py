"""Render the two README charts from the recorded Codex MCP samples, offline."""

import argparse
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from statistics import median
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks/results/desktop-read/codex-embedded.json"
ASSETS = ROOT / "docs/assets/readme"
CASES = [
    ("logs", "logs16m", "128 logs · 16 MiB", "ログ128件・計16 MiB"),
    ("catalog", "notes991", "991 small files", "小ファイル991件"),
    ("catalog", "notes100", "100 small files", "小ファイル100件"),
    ("catalog", "current_en", "6 files · English query", "6件・英語で検索"),
    ("catalog", "current_ja", "6 files · Japanese query", "6件・日本語で検索"),
]


def milliseconds(run, case, method):
    values = run["samples_ns"][case][method]
    summary = run["summary_ms"][case][method]
    if len(values) != 30 or summary["n"] != len(values) or min(values) <= 0:
        raise ValueError(f"{case}/{method}: expected 30 positive search durations")
    result = Decimal(median(values)) / 1_000_000
    if result != summary["p50"]:
        raise ValueError(f"{case}/{method}: inconsistent p50")
    return result


def rounded(value, digits):
    return value.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)


def render(report, language):
    ja = language == "ja"
    title = "Codexでの再検索と原本照合" if ja else "Repeat search and source verification in Codex"
    note = ("同じ接続で同じ語を検索   ·   各30回の中央値   ·   Apple M3 Max" if ja else
            "Same query and MCP connection   ·   Median of 30 runs   ·   Apple M3 Max")
    headers = (["対象", "索引なし", "内蔵索引", "所要時間の短縮率", "速度比"] if ja else
               ["Scope", "No index", "Embedded", "Time saved", "Speedup"])
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1060" height="474" viewBox="0 0 1060 474" '
        f'lang="{language}" role="img" aria-labelledby="title desc">',
        f'<title id="title">{title}</title>',
        f'<desc id="desc">{note}</desc>',
        '<rect width="1060" height="474" rx="16" fill="#faf7f1"/>',
        '<g font-family="Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica Neue, Hiragino Sans, Noto Sans JP, sans-serif" '
        'style="font-variant-numeric:tabular-nums">',
    ]

    def text(x, y, value, size=21, weight=500, color="#192f38", anchor="start"):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                   f'font-weight="{weight}" fill="{color}">{escape(value)}</text>')

    text(36, 51, title, 31, 700)
    text(37, 85, note, 19, 400, "#48585f")
    for x, key, anchor in zip((37, 407, 568, 610, 1023), headers,
                              ("start", "end", "end", "start", "end")):
        text(x, 137, key, 18, 600, "#465962", anchor)
    for i, (dataset, case, en_name, ja_name) in enumerate(CASES):
        run = report[dataset]
        base = milliseconds(run, case, "baseline")
        embedded = milliseconds(run, case, "embedded")
        saved = 1 - embedded / base
        if not 0 <= saved <= 1:
            raise ValueError(f"{case}: change chart scale before drawing a regression")
        y = 193 + 60 * i
        svg.append(f'<path d="M36 {y-38} H1024" stroke="#d6d4cc"/>')
        text(37, y, ja_name if ja else en_name, 20, 600)
        text(407, y, f"{rounded(base, 3)} ms", color="#49585f", anchor="end")
        text(568, y, f"{rounded(embedded, 3)} ms", weight=650, anchor="end")
        # The same 0–100% scale in every row. Time saved uses unrounded medians.
        svg.append(f'<rect x="610" y="{y-15}" width="212" height="14" fill="#e4e1da"/>')
        svg.append(f'<rect x="610" y="{y-15}" width="{saved * 212:.3f}" height="14" fill="#376888"/>')
        text(903, y, f"{rounded(saved * 100, 1)}%", 19, 500, "#375166", "end")
        text(1023, y, f"{rounded(base / embedded, 2)}×", 23, 700, "#214e69", "end")
    return "\n".join([*svg, "</g>", "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check existing SVGs without writing")
    args = parser.parse_args()
    records = json.loads(REPORT.read_text(encoding="utf-8"), parse_float=Decimal)
    for lang in ("en", "ja"):
        path = ASSETS / f"codex-embedded-search-{lang}.svg"
        svg = render(records, lang)
        if args.check:
            if path.read_text(encoding="utf-8") != svg:
                raise SystemExit(f"Outdated chart: {path.name}")
        else:
            path.write_text(svg, encoding="utf-8")

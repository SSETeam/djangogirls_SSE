#!/usr/bin/env python3
"""Turn pyperf result JSONs (benchmark/results/*.json) into a summary report.

Usage:
    .venv/bin/python benchmark/summarize_results.py benchmark/results/*.json
    .venv/bin/python benchmark/summarize_results.py results/server-i3-*.json --cards-list 1,100,468

For each result file, writes into benchmark/summary/ (default, gitignored):
  <name>.md   metadata + per-scenario timing table + embedded graph + reading
  <name>.png  scaling graph: bytes/page (bandwidth) and app CPU/page,
              raw template vs thumbnail template, x-axis = number of photo cards
"""

import argparse
import glob
import json
import statistics
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless
import matplotlib.pyplot as plt

ORDER = ["raw_url", "raw_read_bytes", "card_raw", "thumb_warm", "card_thumb_warm", "thumb_cold"]


def fmt_time(seconds):
    if seconds >= 1:
        return f"{seconds:.3f} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.2f} ms"
    return f"{seconds * 1e6:.2f} us"


def bench_stats(bench):
    # partial files (downloaded while the run is still going) can contain runs
    # that only have "warmups" so far -- collect "values" defensively
    values = [v for run in bench.get("runs", []) for v in run.get("values", [])]
    name = bench.get("metadata", {}).get("name", "?")
    if not values:
        return {"name": name, "n": 0, "mean": 0.0, "ci95": 0.0, "median": 0.0, "min": 0.0, "max": 0.0}
    n = len(values)
    mean = statistics.mean(values)
    sd = statistics.stdev(values) if n > 1 else 0.0
    return {
        "name": name,
        "n": n,
        "mean": mean,
        "ci95": 1.96 * sd / (n**0.5) if n > 1 else 0.0,
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
    }


def plot_scaling(png_path, cards_list, *, raw_bytes, thumb_bytes, card_raw, card_thumb, cold):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5))
    ax1.plot(cards_list, [max(raw_bytes * c / 1e6, 1e-9) for c in cards_list], "o-", label="raw photo")
    ax1.plot(cards_list, [max(thumb_bytes * c / 1e6, 1e-9) for c in cards_list], "s-", label="356x210 thumbnail")
    ax1.set_xscale("log")
    ax1.set_yscale("log")
    ax1.set_xlabel("photo cards on /en/events")
    ax1.set_ylabel("bytes per page (MB)")
    ax1.set_title("Bandwidth per page (EcoIndex page weight)")
    ax1.legend()
    ax1.grid(True, which="both", alpha=0.3)
    ax2.plot(cards_list, [max(card_raw * c * 1e3, 1e-9) for c in cards_list], "o-", label="raw card render")
    ax2.plot(
        cards_list, [max(card_thumb * c * 1e3, 1e-9) for c in cards_list], "s-", label="thumbnail card (warm cache)"
    )
    ax2.plot(
        cards_list,
        [max((cold + card_thumb * c) * 1e3, 1e-9) for c in cards_list],
        ":",
        label="thumbnail incl. one-time cold",
    )
    ax2.set_xscale("log")
    ax2.set_yscale("log")
    ax2.set_xlabel("photo cards on /en/events")
    ax2.set_ylabel("app CPU per page (ms)")
    ax2.set_title("Server CPU per page (pyperf)")
    ax2.legend()
    ax2.grid(True, which="both", alpha=0.3)
    fig.tight_layout()
    fig.savefig(png_path, dpi=150)
    plt.close(fig)


def report(path, cards_list, outdir):
    with open(path) as fh:
        data = json.load(fh)
    meta = data.get("metadata", {})
    benches = {b.get("metadata", {}).get("name", "?"): bench_stats(b) for b in data["benchmarks"]}

    raw_bytes = meta.get("raw_bytes") or 0
    thumb_bytes = meta.get("thumb_bytes") or 0
    card_raw = benches.get("card_raw", {}).get("mean", 0.0)
    card_thumb = benches.get("card_thumb_warm", {}).get("mean", 0.0)
    warm = benches.get("thumb_warm", {}).get("mean", 0.0)
    cold = benches.get("thumb_cold", {}).get("mean", 0.0)

    stem = Path(path).stem
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    png_path = outdir / f"{stem}.png"
    md_path = outdir / f"{stem}.md"
    plot_scaling(
        png_path,
        cards_list,
        raw_bytes=raw_bytes,
        thumb_bytes=thumb_bytes,
        card_raw=card_raw,
        card_thumb=card_thumb,
        cold=cold,
    )

    lines = [
        f"# Benchmark summary: {stem}",
        "",
        f"- file: `{path}`",
        f"- host: `{meta.get('hostname')}` | cpu: `{meta.get('cpu_model_name')}` "
        f"| python: {meta.get('python_version')} | db: `{meta.get('db')}` | pyperf: {meta.get('perf_version')}",
        f"- cpu config: `{str(meta.get('cpu_config'))[:100]}` | aslr: {meta.get('aslr')}",
        f"- image: `{meta.get('image')}` raw={raw_bytes} B, thumb={thumb_bytes} B ({meta.get('thumb_options')})",
        "",
        "## Timing per scenario",
        "",
        "| scenario | mean | 95% CI | CI % of mean | median | min | max | values |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name in ORDER:
        if name not in benches:
            continue
        s = benches[name]
        if s["n"] == 0:
            lines.append(f"| `{name}` | in progress (partial file) | | | | | 0 |")
            continue
        ci_pct = s["ci95"] / s["mean"] * 100 if s["mean"] else 0.0
        lines.append(
            f"| `{name}` | {fmt_time(s['mean'])} | ±{fmt_time(s['ci95'])} | {ci_pct:.2f}% "
            f"| {fmt_time(s['median'])} | {fmt_time(s['min'])} | {fmt_time(s['max'])} | {s['n']} |"
        )
    lines += [
        "",
        "## Scaling with the number of photo cards on /en/events",
        "",
        f"![raw vs thumbnail scaling]({png_path.name})",
        "",
        f"Per-request costs: raw card render `{fmt_time(card_raw)}`, thumbnail card render `{fmt_time(card_thumb)}` "
        f"(cached hit `{fmt_time(warm)}`), one-time cold compression `{fmt_time(cold)}` per unique image; "
        f"bytes/card: raw {raw_bytes} B vs thumb {thumb_bytes} B ({(1 - thumb_bytes / raw_bytes) * 100:.0f}% less).",
        "",
        "Reading: in production nginx serves /uploads/, so the raw path costs the app ~`card_raw` per request and "
        "the real raw cost is bandwidth (left panel, EcoIndex page weight). The thumbnail path adds `cold` once per "
        "image plus ~`card_thumb_warm` per request (right panel); bandwidth drops by the % above while server CPU "
        "stays flat per request after the first hit.",
    ]
    md_path.write_text("\n".join(lines) + "\n")
    print(f"wrote {md_path} and {png_path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("json_files", nargs="+", help="pyperf result files or globs")
    ap.add_argument(
        "--cards-list",
        default="1,10,100,468,1233",
        help="comma-separated photo-card counts for the x-axis (default: 1,10,100,468,1233)",
    )
    ap.add_argument(
        "--outdir", default="benchmark/summary", help="output dir for .md/.png (default: benchmark/summary)"
    )
    args = ap.parse_args()

    cards_list = [int(x) for x in args.cards_list.split(",") if x.strip()]
    paths = []
    for pattern in args.json_files:
        paths.extend(sorted(glob.glob(pattern)))
    if not paths:
        sys.exit("no result files matched")
    for path in paths:
        report(path, cards_list, args.outdir)


if __name__ == "__main__":
    main()

"""Static figures for the documentation, drawn only from published result files."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import matplotlib as mpl

mpl.use("svg")
import matplotlib.pyplot as plt  # noqa: E402

INK, SOFT, GRID = "#191919", "#666666", "#e4e4e4"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
SHORT = {"A0": "Playbook, no model", "A1": "Model, first observations", "A2": "A1 + runbooks",
         "A3": "Playbook tools + model", "A4": "Model picks tools", "A5": "A4 + evidence gate"}  # fmt: skip
STYLE = {"font.family": "sans-serif", "font.sans-serif": ["DejaVu Sans"], "font.size": 9, "text.color": INK,
         "axes.edgecolor": GRID, "axes.labelcolor": SOFT, "xtick.color": SOFT, "ytick.color": INK,
         "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
         "grid.linewidth": 0.8, "axes.axisbelow": True, "svg.hashsalt": "opspilot", "svg.fonttype": "path"}  # fmt: skip


def save(fig: Any, path: Path) -> None:
    fig.savefig(path, facecolor="white", bbox_inches="tight", metadata={"Date": None})
    plt.close(fig)


def quality(m: dict[str, Any], path: Path) -> None:
    v = m["variants"]
    fig, axes = plt.subplots(1, 2, figsize=(8, 2.9), sharey=True)
    for ax, key, title in zip(
        axes, ("top1", "false_confident"),
        ("Correct first cause (higher is better)", "Claimed a cause without grounds (lower is better)"), strict=True,
    ):  # fmt: skip
        for y, s in enumerate(v.values()):
            x, (lo, hi) = s[key]["value"], s[key]["ci95"]
            ax.plot([lo, hi], [y, y], color=BLUE, linewidth=2, alpha=0.45, solid_capstyle="round")
            ax.plot(x, y, "o", color=BLUE, markersize=8, markeredgecolor="white", markeredgewidth=1.5, clip_on=False)  # fmt: skip
            ax.text(1.06, y, f"{s[key]['k']:g}/{s[key]['n']}", va="center", color=INK)
        ax.set_title(title, loc="left", fontsize=9.5)
        ax.set_xlim(0, 1)
        ax.xaxis.set_major_formatter(mpl.ticker.PercentFormatter(1))
        ax.grid(axis="y", visible=False)
        ax.tick_params(length=0)
    axes[0].set_yticks(range(len(v)), [f"{k}  {SHORT[k]}" for k in v])
    axes[0].invert_yaxis()
    fig.subplots_adjust(wspace=0.28)
    save(fig, path)


def latency(m: dict[str, Any], path: Path) -> None:
    fig, ax = plt.subplots(figsize=(6, 3.1))
    # A1 to A4 sit close together, so their labels go to alternating sides
    side = {"A0": (9, -3), "A1": (-6, 10), "A2": (-4, -16), "A3": (-6, 10), "A4": (9, -3), "A5": (9, -3)}  # fmt: skip
    for k, s in m["variants"].items():
        ax.plot(s["seconds_p50"], s["top1"]["value"], "o", color=BLUE, markersize=8, markeredgecolor="white", markeredgewidth=1.5, clip_on=False)  # fmt: skip
        ax.annotate(k, (s["seconds_p50"], s["top1"]["value"]), side[k], textcoords="offset points")
    ax.set_xscale("log")
    ax.set_xticks([0.3, 1, 3, 10, 30, 100], ["0.3", "1", "3", "10", "30", "100"])
    ax.minorticks_off()
    ax.set_ylim(0, 1.08)
    ax.yaxis.set_major_formatter(mpl.ticker.PercentFormatter(1))
    ax.set_xlabel("Median seconds per investigation (log scale)")
    ax.set_ylabel("Correct first cause")
    ax.tick_params(length=0)
    save(fig, path)


def precision_recall(d: dict[str, Any], path: Path) -> None:
    fig, ax = plt.subplots(figsize=(6, 3.3))
    names = {"D1_rules": ("Rules", BLUE), "D2_robust": ("Median/MAD", ORANGE), "D3_isolation_forest": ("Isolation Forest", AQUA)}  # fmt: skip
    # the first two curves nearly coincide, so the wider one goes underneath
    for k, (name, color) in names.items():
        rank = {"D1_rules": 3, "D2_robust": 2}.get(k, 2)
        s = d["detectors"][k]
        recall, precision = zip(*s["curve"], strict=True)
        ax.step([0, *recall], [precision[0], *precision], where="pre", color=color, linewidth=5 if k == "D2_robust" else 2, zorder=rank, label=f"{name} (area {s['pr_auc']:.3f})")  # fmt: skip
        ax.plot(s["window"]["recall"], s["window"]["precision"], "o", color=color, markersize=9, markeredgecolor="white", markeredgewidth=1.5, clip_on=False)  # fmt: skip
    ax.set_xlim(0, 1.01)
    ax.set_ylim(0, 1.04)
    ax.set_xlabel("Recall over one-minute windows")
    ax.set_ylabel("Precision")
    ax.legend(frameon=False, loc="lower left")
    ax.tick_params(length=0)
    save(fig, path)


def draw(results: Path, out: Path, split: str = "test") -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    bench = json.loads((results / f"benchmark_{split}.json").read_text(encoding="utf-8"))
    detection = json.loads((results / f"detection_{split}.json").read_text(encoding="utf-8"))
    paths = [
        out / n for n in ("quality.svg", "quality-vs-latency.svg", "detector-precision-recall.svg")
    ]
    with plt.rc_context(STYLE):
        quality(bench, paths[0])
        latency(bench, paths[1])
        precision_recall(detection, paths[2])
    return paths


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=Path("evaluation/results"))
    ap.add_argument("--out", type=Path, default=Path("docs/images/evaluation"))
    a = ap.parse_args()
    for p in draw(a.results, a.out):
        print(p)

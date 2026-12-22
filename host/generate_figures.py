"""Generate 300-DPI Media Gallery figures for the Kaggle PLE writeup."""

import json
from pathlib import Path
import sys

try:
    import matplotlib.pyplot as plt
    import matplotlib.patches as patches
except ImportError:
    print("matplotlib not installed; install with: pip install matplotlib")
    sys.exit(1)

OUT_DIR = Path(__file__).resolve().parent.parent / "media_gallery"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def make_cover():
    fig, ax = plt.subplots(figsize=(12, 6.75), dpi=300)
    fig.patch.set_facecolor("#0B1120")
    ax.set_facecolor("#0B1120")
    ax.axis("off")

    ax.text(
        0.06, 0.72, "VERITAS-ENG HARNESS",
        fontsize=34, fontweight="bold", color="#F8FAFC", family="sans-serif"
    )
    ax.text(
        0.06, 0.58,
        "Constraint-First Planning & Deterministic Binary/Runtime Verification\n"
        "for Physical-Engineering's Last Exam (PLE-Bench)",
        fontsize=15, color="#94A3B8", linespacing=1.5
    )

    stages = [
        ("0. RECON", "Inventory + Template\nSheet Probe + SHA-256", "#1E293B", "#38BDF8"),
        ("1. PLAN", "Hard Constraints +\nUnits & Standards", "#1E293B", "#818CF8"),
        ("2. SOLVE", "Python-First + Binary\nTool Guards", "#1E293B", "#34D399"),
        ("3. VERIFY", "Stub/ZIP/Py Gates +\nAdversarial Reviewer", "#1E293B", "#FBBF24"),
    ]
    for i, (title, desc, bg, edge) in enumerate(stages):
        x = 0.06 + i * 0.23
        rect = patches.FancyBboxPatch(
            (x, 0.16), 0.20, 0.28,
            boxstyle="round,pad=0.015,rounding_size=0.02",
            facecolor=bg, edgecolor=edge, linewidth=2
        )
        ax.add_patch(rect)
        ax.text(x + 0.10, 0.36, title, ha="center", va="center",
                fontsize=12, fontweight="bold", color=edge)
        ax.text(x + 0.10, 0.24, desc, ha="center", va="center",
                fontsize=9.5, color="#E2E8F0", linespacing=1.35)

    ax.text(0.06, 0.05, "Apache-2.0  |  Model-Agnostic OpenAI Chat Completions  |  Target: google-cloud/gemini-4-hydrogen",
            fontsize=10, color="#64748B")
    out = OUT_DIR / "00_cover_veritas_eng.png"
    fig.savefig(out, dpi=300, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved {out}")


def make_cross_model_chart(scores_json: Path | None = None):
    data = {
        "qwen2.5-coder:14b": 0.0,
        "qwen3:8b": 0.0,
        "llama3.1:8b": 0.0,
    }
    if scores_json and scores_json.exists():
        data.update(json.loads(scores_json.read_text()))

    models = list(data.keys())
    vals = [float(data[m]) for m in models]

    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=300)
    fig.patch.set_facecolor("#FFFFFF")
    bars = ax.bar(models, vals, color=["#0284C7", "#4F46E5", "#059669"], width=0.5)
    ax.set_ylim(0, max(1.0, max(vals) * 1.2))
    ax.set_ylabel("Mean PLE Score (0 - 1)", fontsize=11)
    ax.set_title("Cross-Model Generalizability (Veritas-Eng v14)", fontsize=13, fontweight="bold")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for bar, v in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, v + 0.02, f"{v:.3f}",
                ha="center", va="bottom", fontsize=10, fontweight="bold")

    out = OUT_DIR / "01_cross_model_generalizability.png"
    fig.savefig(out, dpi=300, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved {out}")


if __name__ == "__main__":
    make_cover()
    scores_arg = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    make_cross_model_chart(scores_arg)

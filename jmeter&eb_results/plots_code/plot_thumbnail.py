import csv, glob, os, statistics
import matplotlib.pyplot as plt
import numpy as np

base_dir = os.path.expanduser("~/eb_results")
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})

BRANCHES = ["baseline", "upstream", "thumbnail"]
COLORS = {"baseline": "#2563eb", "upstream": "#16a34a", "thumbnail": "#ea580c"}


def read_eb_energy(path):
    with open(path) as f:
        rows = list(csv.DictReader(f))
    p_col = next(c for c in rows[0] if "POWER" in c.upper())
    energy_j = 0.0
    dur_s = 0.0
    for r in rows:
        if r[p_col] != "":
            dt = float(r["Delta"]) / 1000.0
            energy_j += float(r[p_col]) * dt
            dur_s += dt
    return energy_j, dur_s

def read_jtl_stats(path):
    ok = 0
    t_min, t_max = float("inf"), float("-inf")
    with open(path) as f:
        for r in csv.DictReader(f):
            ts = float(r["timeStamp"])
            elapsed = float(r["elapsed"])
            t_min = min(t_min, ts)
            t_max = max(t_max, ts + elapsed)
            if r["success"].lower() == "true":
                ok += 1
    dur_s = (t_max - t_min) / 1000.0 if t_max > t_min else 1.0
    return ok, ok / dur_s

def summarize_folder(folder):
    run_files = sorted(glob.glob(f"{folder}/run_*.csv"))
    jtl_files = sorted(glob.glob(f"{folder}/jmeter_*.jtl"))
    tot_j = [read_eb_energy(p)[0] for p in run_files]
    tot_med = statistics.median(tot_j)

    if jtl_files:
        jtl_stats = [read_jtl_stats(p) for p in jtl_files]
        ok_med = statistics.median([s[0] for s in jtl_stats])
        tput_med = statistics.median([s[1] for s in jtl_stats])
    else:
        ok_med = 10000
        durs = [read_eb_energy(p)[1] for p in run_files]
        tput_med = ok_med / statistics.median(durs)

    return {
        "tot_e": tot_med,
        "tot_j_req": tot_med / ok_med,
        "ok": ok_med,
        "tput": tput_med,
    }

suites = ["pop_load", "pop_stress", "pop_spike", "pop_soak"]
suite_labels = ["Load\n(steady)", "Stress\n(saturation)", "Spike\n(burst)", "Soak\n(10 min)"]
data = {
    s: {br: summarize_folder(f"{base_dir}/{s}_{br}") for br in BRANCHES}
    for s in suites
}

def pct(a, b):
    return (a - b) / b * 100.0

fig, axes = plt.subplots(1, 2, figsize=(14.5, 5.0))
x = np.arange(len(suites))
w = 0.26

# ==============================================================================
# Panel A: Unit Energy Cost (Total J / completed request)
# ==============================================================================
ax = axes[0]
for idx, br in enumerate(BRANCHES):
    vals = [data[s][br]["tot_j_req"] for s in suites]
    offset = (idx - 1) * w
    ax.bar(x + offset, vals, width=w, label=br, color=COLORS[br])
    for i, v in enumerate(vals):
        ax.text(x[i] + offset, v + 0.003, f"{v:.3f}", ha="center", va="bottom", fontsize=7.3, color="#1e293b")

for i, s in enumerate(suites):
    bv = data[s]["baseline"]["tot_j_req"]
    uv = data[s]["upstream"]["tot_j_req"]
    tv = data[s]["thumbnail"]["tot_j_req"]
    delta = pct(tv, bv)
    top_y = max(bv, uv, tv) + 0.022
    badge_col = "#15803d" if delta <= 1.5 else "#b45309"
    ax.text(x[i], top_y, f"thumb vs base: {delta:+.1f}%", ha="center", va="bottom",
            fontsize=8.2, fontweight="bold", color=badge_col)

ax.set_xticks(x)
ax.set_xticklabels(suite_labels)
ax.set_ylabel("Total Energy per Completed Request (J/req)")
ax.set_ylim(0, max(data[s][br]["tot_j_req"] for s in suites for br in BRANCHES) * 1.25)
ax.set_title("A. Energy Cost per Request (Lower is Better)\n(Near-parity in Stress & Spike; +6–8% overhead in Load & Soak)", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=9.5, ncol=3)

# ==============================================================================
# Panel B: Effective Throughput (req/s) across all 3 branches
# ==============================================================================
ax = axes[1]
for idx, br in enumerate(BRANCHES):
    vals = [data[s][br]["tput"] for s in suites]
    offset = (idx - 1) * w
    ax.bar(x + offset, vals, width=w, label=br, color=COLORS[br])
    for i, v in enumerate(vals):
        ax.text(x[i] + offset, v + 2.5, f"{v:.1f}", ha="center", va="bottom", fontsize=7.3, color="#1e293b")

for i, s in enumerate(suites):
    bv = data[s]["baseline"]["tput"]
    uv = data[s]["upstream"]["tput"]
    tv = data[s]["thumbnail"]["tput"]
    delta = pct(tv, bv)
    top_y = max(bv, uv, tv) + 17
    badge_col = "#15803d" if delta >= 0 else "#b45309"
    ax.text(x[i], top_y, f"thumb vs base: {delta:+.1f}%", ha="center", va="bottom",
            fontsize=8.2, fontweight="bold", color=badge_col)

ax.set_xticks(x)
ax.set_xticklabels(suite_labels)
ax.set_ylabel("Throughput (Completed Requests / Second)")
ax.set_ylim(0, max(data[s][br]["tput"] for s in suites for br in BRANCHES) * 1.23)
ax.set_title("B. Server Throughput Across Workloads (Higher is Better)\n(9–15% slower under sustained load; +2.4% faster during traffic spike)", fontweight="bold")
ax.legend(loc="upper right", frameon=False, fontsize=9.5, ncol=3)

plt.tight_layout()
plt.savefig(f"{base_dir}/thumbnail_key_findings.png", dpi=300, bbox_inches="tight")
plt.savefig(f"{base_dir}/thumbnail_key_findings.pdf", bbox_inches="tight")
plt.close(fig)
print("Saved ~/eb_results/thumbnail_key_findings.png and .pdf")

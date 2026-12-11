import csv, glob, math, os, re, statistics
import matplotlib.pyplot as plt

def natural_key(path):
    return [int(s) if s.isdigit() else s for s in re.split(r"(\d+)", os.path.basename(path))]

def mann_whitney_u(x, y):
    """Calcola U di Mann-Whitney e p-value a due code senza dipendenze esterne."""
    n1, n2 = len(x), len(y)
    combined = [(v, 0) for v in x] + [(v, 1) for v in y]
    combined.sort(key=lambda item: item[0])
    ranks = [0.0] * len(combined)
    i = 0
    tie_correction = 0.0
    while i < len(combined):
        j = i
        while j < len(combined) and combined[j][0] == combined[i][0]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[k] = avg_rank
        t = j - i
        if t > 1:
            tie_correction += t**3 - t
        i = j

    r1 = sum(ranks[idx] for idx, (_, grp) in enumerate(combined) if grp == 0)
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    u = min(u1, u2)

    n = n1 + n2
    mean_u = n1 * n2 / 2.0
    sd_u = math.sqrt((n1 * n2 / 12.0) * ((n + 1) - tie_correction / (n * (n - 1))))
    if sd_u == 0:
        return u, 1.0
    z = max(0.0, abs(u - mean_u) - 0.5) / sd_u
    p = math.erfc(z / math.sqrt(2.0))
    return u, p

def load_branch(folder, fallback_idle_w=5.82):
    def read_csv(path):
        with open(path) as f:
            rows = list(csv.DictReader(f))
        power_col = next(c for c in rows[0] if "POWER" in c.upper())
        times, powers = [], []
        t = 0.0
        energy_j = 0.0
        for r in rows:
            if r[power_col] != "":
                dt = float(r["Delta"]) / 1000.0
                p = float(r[power_col])
                t += dt
                energy_j += p * dt
                times.append(t)
                powers.append(p)
        return energy_j, times, powers

    run_files = sorted(glob.glob(f"{folder}/run_*.csv"), key=natural_key)
    runs = [read_csv(p) for p in run_files]
    total_j = [r[0] for r in runs]
    durations = [r[1][-1] for r in runs]
    med_dur = statistics.median(durations)

    # Usa idle*.csv se presente nella cartella; altrimenti scala la potenza idle misurata
    idle_files = glob.glob(f"{folder}/idle*.csv")
    if idle_files:
        raw_idle_j, idle_times, _ = read_csv(idle_files[0])
        idle_w = raw_idle_j / idle_times[-1]
        idle_j = idle_w * med_dur
    else:
        idle_j = fallback_idle_w * med_dur

    inc_j = [e - idle_j for e in total_j]
    inc_med = statistics.median(inc_j)
    med_idx = min(range(len(inc_j)), key=lambda i: abs(inc_j[i] - inc_med))
    return {
        "idle_j": idle_j,
        "total_j": total_j,
        "inc_j": inc_j,
        "tot_med": statistics.median(total_j),
        "inc_med": inc_med,
        "med_dur": med_dur,
        "med_trace": (runs[med_idx][1], runs[med_idx][2]),
    }

base = load_branch("/Users/noemiehungerbuhler/eb_results/pop_load_baseline", fallback_idle_w=6.12)
up = load_branch("/Users/noemiehungerbuhler/eb_results/pop_load_upstream", fallback_idle_w=6.60)
thumb = load_branch("/Users/noemiehungerbuhler/eb_results/pop_load_thumbnail", fallback_idle_w=5.89)

N_REQUESTS = 10000
base_j_req = base["inc_med"] / N_REQUESTS
up_j_req = up["inc_med"] / N_REQUESTS
thumb_j_req = thumb["inc_med"] / N_REQUESTS
pct_diff = ((thumb["inc_med"] - base["inc_med"]) / base["inc_med"]) * 100.0
u_stat, p_val = mann_whitney_u(thumb["inc_j"], base["inc_j"])

plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
fig, axes = plt.subplots(1, 3, figsize=(16, 4.8))

# Panel 1: Stacked Bar Chart (Idle vs. Incremental Energy)
ax = axes[0]
labels = [
    f"baseline\n({base_j_req:.4f} J/req)",
    f"upstream\n({up_j_req:.4f} J/req)",
    f"thumbnail\n({thumb_j_req:.4f} J/req)",
]
idles = [base["idle_j"], up["idle_j"], thumb["idle_j"]]
incs = [base["inc_med"], up["inc_med"], thumb["inc_med"]]
x = [0, 1, 2]

ax.bar(x, idles, width=0.52, label=f"Idle Baseline ({base['med_dur']:.0f} s)", color="#cbd5e1")
ax.bar(x, incs, width=0.52, bottom=idles, label="Incremental Workload", color=["#2563eb", "#ea580c", "#16a34a"])
for i, (idle_v, inc_v) in enumerate(zip(idles, incs)):
    ax.text(i, idle_v / 2, f"{idle_v:.1f} J", ha="center", va="center", color="#1e293b", fontweight="bold", fontsize=8.5)
    ax.text(i, idle_v + inc_v / 2, f"{inc_v:.2f} J", ha="center", va="center", color="white", fontweight="bold", fontsize=8.5)
    ax.text(i, idle_v + inc_v + 3, f"Total:\n{idle_v + inc_v:.2f} J", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

ax.set_xticks(x)
ax.set_xticklabels(labels)
ax.set_ylabel("Median Energy (Joules)")
ax.set_ylim(0, max(idle_v + inc_v for idle_v, inc_v in zip(idles, incs)) * 1.30)
ax.set_title(f"A. Median Energy Breakdown", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)

# Panel 2: Boxplot + Individual Runs (Incremental Energy)
ax = axes[1]
bp = ax.boxplot(
    [base["inc_j"], up["inc_j"], thumb["inc_j"]],
    positions=[0, 1, 2],
    widths=0.42,
    patch_artist=True,
    showfliers=False,
    medianprops={"color": "#0f172a", "linewidth": 2},
)
for patch, color in zip(bp["boxes"], ["#93c5fd", "#fdba74", "#86efac"]):
    patch.set_facecolor(color)
    patch.set_edgecolor("#475569")

offsets = [-0.08, -0.04, 0.0, 0.04, 0.08, -0.06, -0.02, 0.02, 0.06, 0.0]
for idx, (vals, color) in enumerate([
    (base["inc_j"], "#1d4ed8"),
    (up["inc_j"], "#c2410c"),
    (thumb["inc_j"], "#15803d"),
]):
    xs = [idx + offsets[i % len(offsets)] for i in range(len(vals))]
    ax.scatter(xs, vals, color=color, alpha=0.85, s=34, zorder=3)

ax.set_xticks([0, 1, 2])
ax.set_xticklabels([
    f"baseline\n(n = {len(base['inc_j'])})",
    f"upstream\n(n = {len(up['inc_j'])})",
    f"thumbnail\n(n = {len(thumb['inc_j'])})",
])
ax.set_ylabel("Incremental Energy per 10,000 Requests (J)")
ax.set_title(f"B. Run-to-Run Distribution", fontweight="bold")

# Panel 3: Power Trace Over Time (Median Run)
ax = axes[2]
max_t = max(base["med_trace"][0][-1], up["med_trace"][0][-1], thumb["med_trace"][0][-1])
ax.plot(base["med_trace"][0], base["med_trace"][1], label="baseline (median run)", color="#2563eb", linewidth=1.8)
ax.plot(up["med_trace"][0], up["med_trace"][1], label="upstream (median run)", color="#ea580c", linewidth=1.8)
ax.plot(thumb["med_trace"][0], thumb["med_trace"][1], label="thumbnail (median run)", color="#16a34a", linewidth=1.8)
ax.axvspan(0, max_t, color="#f1f5f9", alpha=0.9, label=f"JMeter load (~{max_t:.0f} s)")
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("System Power (Watts)")
ax.set_title("C. Power Profile Over Time", fontweight="bold")
ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), frameon=False, fontsize=8.5)

plt.tight_layout()
plt.savefig("/Users/noemiehungerbuhler/eb_results/pop_load_comparison.png", dpi=300, bbox_inches="tight")
plt.savefig("/Users/noemiehungerbuhler/eb_results/pop_load_comparison.pdf", bbox_inches="tight")
print("Saved ~/eb_results/pop_load_comparison.png and ~/eb_results/pop_load_comparison.pdf")

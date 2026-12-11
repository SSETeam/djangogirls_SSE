import csv, glob, os, statistics
import matplotlib.pyplot as plt

base_dir = os.path.expanduser("~/eb_results")
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})

BRANCHES = ["baseline", "upstream", "thumbnail"]
COLORS = {"baseline": "#2563eb", "upstream": "#ea580c", "thumbnail": "#16a34a"}
DARK_COLORS = {"baseline": "#1d4ed8", "upstream": "#c2410c", "thumbnail": "#15803d"}
LIGHT_COLORS = {"baseline": "#93c5fd", "upstream": "#fdba74", "thumbnail": "#86efac"}

def read_eb(path):
    with open(path) as f:
        rows = list(csv.DictReader(f))
    p_col = next(c for c in rows[0] if "POWER" in c.upper())
    has_temp = "CPU_TEMP_0" in rows[0]
    times, powers, temps = [], [], []
    t = 0.0
    energy_j = 0.0
    for r in rows:
        if r[p_col] != "":
            dt = float(r["Delta"]) / 1000.0
            p = float(r[p_col])
            t += dt
            energy_j += p * dt
            times.append(t)
            powers.append(p)
            if has_temp and r["CPU_TEMP_0"] not in ("", "NaN"):
                temps.append(float(r["CPU_TEMP_0"]))
            else:
                temps.append(None)
    return {"energy": energy_j, "dur": t, "times": times, "powers": powers, "temps": temps}

def read_jtl(path):
    rows_out = []
    ok, err = 0, 0
    with open(path) as f:
        for r in csv.DictReader(f):
            ts = float(r["timeStamp"])
            lat = float(r["elapsed"])
            succ = r["success"].lower() == "true"
            if succ:
                ok += 1
            else:
                err += 1
            rows_out.append((ts, lat, succ))
    t0 = rows_out[0][0] if rows_out else 0.0
    rel = [((ts - t0) / 1000.0, lat, succ) for ts, lat, succ in rows_out]
    return {"ok": ok, "err": err, "records": rel}

def rolling_series(xs, ys, window_s=15.0):
    if not xs:
        return [], []
    max_t = max(xs)
    bins_t, bins_y = [], []
    t = 0.0
    idx = 0
    n = len(xs)
    while t < max_t:
        vals = []
        while idx < n and xs[idx] < t + window_s:
            if ys[idx] is not None:
                vals.append(ys[idx])
            idx += 1
        if vals:
            bins_t.append(t + window_s / 2.0)
            bins_y.append(statistics.mean(vals))
        t += window_s
    return bins_t, bins_y

def place_point_labels(ax, xs, ys, color, dx=0.09):
    """Evita sovrapposizioni verticali quando due run hanno energie quasi identiche."""
    ymin, ymax = ax.get_ylim()
    min_gap = (ymax - ymin) * 0.048
    pts = sorted(zip(xs, ys), key=lambda p: p[1])
    placed_y = []
    for xv, yv in pts:
        ly = yv
        if placed_y and ly - placed_y[-1] < min_gap:
            ly = placed_y[-1] + min_gap
        placed_y.append(ly)
        ax.text(xv + dx, ly, f"{yv:.1f}", fontsize=8, va="center", color=color)

def load_suite(test_name):
    data = {}
    for branch in BRANCHES:
        folder = f"{base_dir}/{test_name}_{branch}"
        idle_file = sorted(glob.glob(f"{folder}/idle*.csv"))[0]
        idle = read_eb(idle_file)
        runs = [read_eb(p) for p in sorted(glob.glob(f"{folder}/run_*.csv"))]
        jtls = [read_jtl(p) for p in sorted(glob.glob(f"{folder}/jmeter_*.jtl"))]
        tot_j = [r["energy"] for r in runs]
        scaled_idles = [(idle["energy"] / idle["dur"]) * r["dur"] for r in runs]
        inc_j = [e - si for e, si in zip(tot_j, scaled_idles)]
        med_idx = sorted(range(len(tot_j)), key=lambda i: tot_j[i])[len(tot_j) // 2]
        tot_ok = sum(j["ok"] for j in jtls)
        tot_err = sum(j["err"] for j in jtls)
        data[branch] = {
            "runs": runs,
            "jtls": jtls,
            "tot_j": tot_j,
            "inc_j": inc_j,
            "scaled_idle_med": statistics.median(scaled_idles),
            "tot_med": statistics.median(tot_j),
            "inc_med": statistics.median(inc_j),
            "med_run": runs[med_idx],
            "ok_per_run": tot_ok / len(jtls),
            "err_pct": (tot_err / (tot_ok + tot_err) * 100.0) if (tot_ok + tot_err) else 0.0,
        }
    return data

# ==============================================================================
# 1. STRESS TEST FIGURE (pop_stress_comparison.png / .pdf)
# ==============================================================================
stress = load_suite("pop_stress")
fig, axes = plt.subplots(1, 3, figsize=(16.5, 4.8))

# Panel A: Stacked Energy Breakdown + Efficiency
ax = axes[0]
j_reqs = {br: stress[br]["inc_med"] / stress[br]["ok_per_run"] for br in BRANCHES}
labels = [
    f"{br}\n({j_reqs[br]:.4f} J/req\n{stress[br]['err_pct']:.1f}% err)"
    for br in BRANCHES
]
idles = [stress[br]["scaled_idle_med"] for br in BRANCHES]
incs = [stress[br]["inc_med"] for br in BRANCHES]
x = [0, 1, 2]

ax.bar(x, idles, width=0.5, label="Scaled Idle (32 s)", color="#cbd5e1")
ax.bar(x, incs, width=0.5, bottom=idles, label="Incremental Workload", color=[COLORS[br] for br in BRANCHES])
for i, (iv, incv) in enumerate(zip(idles, incs)):
    ax.text(i, iv / 2, f"{iv:.1f} J", ha="center", va="center", color="#1e293b", fontweight="bold", fontsize=8.5)
    ax.text(i, iv + incv / 2, f"{incv:.1f} J", ha="center", va="center", color="white", fontweight="bold", fontsize=8.5)
    ax.text(i, iv + incv + 12, f"Total:\n{iv + incv:.1f} J", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

pct_stress_jreq = ((j_reqs["thumbnail"] - j_reqs["baseline"]) / j_reqs["baseline"]) * 100.0
ax.set_xticks(x)
ax.set_xticklabels(labels, fontsize=9)
ax.set_ylabel("Median Energy (Joules)")
ax.set_ylim(0, 1020)
ax.set_title(f"A. Stress Energy & Goodput Efficiency", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)

# Panel B: Run-to-Run Incremental Energy (n = 3)
ax = axes[1]
all_stress_inc = [v for br in BRANCHES for v in stress[br]["inc_j"]]
ax.set_ylim(min(all_stress_inc) * 0.94, max(all_stress_inc) * 1.07)
for idx, br in enumerate(BRANCHES):
    vals = stress[br]["inc_j"]
    med = stress[br]["inc_med"]
    ax.bar(idx, med, width=0.45, color=LIGHT_COLORS[br], edgecolor="#475569", alpha=0.65)
    ax.hlines(med, idx - 0.225, idx + 0.225, color="#0f172a", linewidth=2.2, zorder=4)
    xs = [idx - 0.08, idx, idx + 0.08][:len(vals)]
    ax.scatter(xs, vals, color=DARK_COLORS[br], s=55, zorder=5)
    place_point_labels(ax, xs, vals, DARK_COLORS[br])

ax.set_xticks([0, 1, 2])
ax.set_xticklabels([f"{br}\n({int(round(stress[br]['ok_per_run'])):,} ok reqs)" for br in BRANCHES], fontsize=9)
ax.set_ylabel("Incremental Energy per 30 s Run (J)")
ax.set_title("B. Run-to-Run Dispersion (n = 3)\n(median bar + individual runs)", fontweight="bold")

# Panel C: Power Profile Over Time (Median Run)
ax = axes[2]
for br in BRANCHES:
    ax.plot(stress[br]["med_run"]["times"], stress[br]["med_run"]["powers"], label=f"{br} (median run)", color=COLORS[br], linewidth=1.7)
ax.axvspan(0, 10.0, color="#e2e8f0", alpha=0.6, label="Ramp-up (0-10 s)")
ax.axvspan(10.0, 30.0, color="#fef3c7", alpha=0.5, label="Peak stress (150 threads)")
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("System Power (Watts)")
ax.set_title("C. Stress Power Profile Over Time\n(150 concurrent threads)", fontweight="bold")
ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), frameon=False, fontsize=8.5)

plt.tight_layout()
plt.savefig(f"{base_dir}/pop_stress_comparison.png", dpi=300, bbox_inches="tight")
plt.savefig(f"{base_dir}/pop_stress_comparison.pdf", bbox_inches="tight")
plt.close(fig)

# ==============================================================================
# 2. SPIKE TEST FIGURE (pop_spike_comparison.png / .pdf)
# ==============================================================================
spike = load_suite("pop_spike")
fig, axes = plt.subplots(1, 3, figsize=(16.5, 4.8))

# Panel A: Stacked Energy Breakdown + Surge Survival
ax = axes[0]
spike_jreqs = {br: spike[br]["inc_med"] / spike[br]["ok_per_run"] for br in BRANCHES}
labels = [
    f"{br}\n({int(round(spike[br]['ok_per_run'])):,} ok reqs\n{spike_jreqs[br]:.4f} J/req)"
    for br in BRANCHES
]
idles = [spike[br]["scaled_idle_med"] for br in BRANCHES]
incs = [spike[br]["inc_med"] for br in BRANCHES]
x = [0, 1, 2]

ax.bar(x, idles, width=0.5, label="Scaled Idle (42 s)", color="#cbd5e1")
ax.bar(x, incs, width=0.5, bottom=idles, label="Incremental Workload", color=[COLORS[br] for br in BRANCHES])
for i, (iv, incv) in enumerate(zip(idles, incs)):
    ax.text(i, iv / 2, f"{iv:.1f} J", ha="center", va="center", color="#1e293b", fontweight="bold", fontsize=8.5)
    ax.text(i, iv + incv / 2, f"{incv:.1f} J", ha="center", va="center", color="white", fontweight="bold", fontsize=8.5)
    ax.text(i, iv + incv + 12, f"Total:\n{iv + incv:.1f} J", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

ax.set_xticks(x)
ax.set_xticklabels(labels, fontsize=9)
ax.set_ylabel("Median Energy (Joules)")
ax.set_ylim(0, 1050)
diff_ok = int(round(spike["thumbnail"]["ok_per_run"] - spike["baseline"]["ok_per_run"]))
ax.set_title(f"A. Spike Energy Breakdown & Surge Survival\n({diff_ok:+d} more completed reqs in thumbnail vs baseline)", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)


# Panel B: Run-to-Run Total Energy (n = 3)
ax = axes[1]
all_spike_tot = [v for br in BRANCHES for v in spike[br]["tot_j"]]
ax.set_ylim(min(all_spike_tot) - 20, max(all_spike_tot) + 15)
for idx, br in enumerate(BRANCHES):
    vals = spike[br]["tot_j"]
    med = spike[br]["tot_med"]
    ax.bar(idx, med, width=0.45, color=LIGHT_COLORS[br], edgecolor="#475569", alpha=0.65)
    ax.hlines(med, idx - 0.225, idx + 0.225, color="#0f172a", linewidth=2.2, zorder=4)
    xs = [idx - 0.08, idx, idx + 0.08][:len(vals)]
    ax.scatter(xs, vals, color=DARK_COLORS[br], s=55, zorder=5)
    place_point_labels(ax, xs, vals, DARK_COLORS[br])

ax.set_xticks([0, 1, 2])
ax.set_xticklabels([f"{br}\n(n = {len(spike[br]['tot_j'])})" for br in BRANCHES], fontsize=9)
ax.set_ylabel("Total Energy per 40 s Run (J)")
ax.set_title("B. Run-to-Run Total Energy (n = 3)\n(median bar + individual runs)", fontweight="bold")

# Panel C: Power Profile & Recovery Over Time (Median Run)
ax = axes[2]
for br in BRANCHES:
    ax.plot(spike[br]["med_run"]["times"], spike[br]["med_run"]["powers"], label=f"{br} (median run)", color=COLORS[br], linewidth=1.7)
ax.axvspan(0, 15.0, color="#f1f5f9", alpha=0.8, label="Baseline (10 threads)")
ax.axvspan(15.0, 25.0, color="#fee2e2", alpha=0.65, label="Sudden Spike (+150 threads)")
ax.axvspan(25.0, 40.0, color="#dcfce7", alpha=0.55, label="Recovery (10 threads)")
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("System Power (Watts)")
ax.set_title("C. Spike Power & Recovery Profile\n(abrupt surge at t = 15-25 s)", fontweight="bold")
ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), frameon=False, fontsize=8.5)

plt.tight_layout()
plt.savefig(f"{base_dir}/pop_spike_comparison.png", dpi=300, bbox_inches="tight")
plt.savefig(f"{base_dir}/pop_spike_comparison.pdf", bbox_inches="tight")
plt.close(fig)

# ==============================================================================
# 3. SOAK TEST FIGURE (pop_soak_comparison.png / .pdf)
# ==============================================================================
soak = load_suite("pop_soak")
fig, axes = plt.subplots(1, 3, figsize=(16.5, 4.8))

# Panel A: 10-Minute Energy Breakdown
ax = axes[0]
soak_jreqs = {br: soak[br]["inc_med"] / soak[br]["ok_per_run"] for br in BRANCHES}
labels = [
    f"{br}\n({int(round(soak[br]['ok_per_run'])):,} reqs\n{soak_jreqs[br]:.4f} J/req)"
    for br in BRANCHES
]
idles = [soak[br]["scaled_idle_med"] for br in BRANCHES]
incs = [soak[br]["inc_med"] for br in BRANCHES]
x = [0, 1, 2]

ax.bar(x, idles, width=0.5, label="Scaled Idle (603 s)", color="#cbd5e1")
ax.bar(x, incs, width=0.5, bottom=idles, label="Incremental Workload", color=[COLORS[br] for br in BRANCHES])
for i, (iv, incv) in enumerate(zip(idles, incs)):
    ax.text(i, iv / 2, f"{iv:,.0f} J", ha="center", va="center", color="#1e293b", fontweight="bold", fontsize=8.5)
    ax.text(i, iv + incv / 2, f"{incv:,.0f} J", ha="center", va="center", color="white", fontweight="bold", fontsize=8.5)
    ax.text(i, iv + incv + 250, f"Total:\n{iv + incv:,.0f} J", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

pct_soak_tot = ((soak["thumbnail"]["tot_med"] - soak["baseline"]["tot_med"]) / soak["baseline"]["tot_med"]) * 100.0
ax.set_xticks(x)
ax.set_xticklabels(labels, fontsize=9)
ax.set_ylabel("Total Energy over 600 s (Joules)")
ax.set_ylim(0, 19800)
ax.set_title(f"A. 10-Minute Soak Energy Breakdown", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)

# Panel B: Rolling Power Stability Across 10 Minutes (15 s bins)
ax = axes[1]
for br in BRANCHES:
    bt_p, by_p = rolling_series(soak[br]["med_run"]["times"], soak[br]["med_run"]["powers"], 15.0)
    avg_w = statistics.mean(soak[br]["med_run"]["powers"])
    ax.plot(bt_p, by_p, label=f"{br} ({avg_w:.2f} W avg)", color=COLORS[br], linewidth=1.8)
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("15 s Rolling Power (Watts)")
ax.set_ylim(20, 32)
ax.set_title("B. Power Stability Over 10 Minutes", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)

# Panel C: Rolling HTTP Latency Stability Across 10 Minutes (15 s bins)
ax = axes[2]
for br in BRANCHES:
    recs = soak[br]["jtls"][0]["records"]
    r_t = [r[0] for r in recs]
    r_l = [r[1] for r in recs]
    avg_ms = statistics.mean(r_l)
    lt, ly = rolling_series(r_t, r_l, 15.0)
    ax.plot(lt, ly, label=f"{br} ({avg_ms:.1f} ms avg)", color=COLORS[br], linewidth=1.8)

tot_reqs = int(sum(soak[br]["ok_per_run"] for br in BRANCHES))
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("15 s Rolling Mean Latency (ms)")
ax.set_ylim(25, 135)
ax.set_title(f"C. Latency Stability Over 10 Minutes)", fontweight="bold")
ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), frameon=False, fontsize=8.5)

plt.tight_layout()
plt.savefig(f"{base_dir}/pop_soak_comparison.png", dpi=300, bbox_inches="tight")
plt.savefig(f"{base_dir}/pop_soak_comparison.pdf", bbox_inches="tight")
plt.close(fig)

print("Generated pop_stress_comparison, pop_spike_comparison, and pop_soak_comparison (.png and .pdf) in ~/eb_results/")

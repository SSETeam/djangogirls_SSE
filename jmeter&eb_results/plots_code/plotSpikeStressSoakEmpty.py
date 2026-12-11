
import csv, glob, os, statistics
import matplotlib.pyplot as plt

base_dir = os.path.expanduser("~/eb_results")
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})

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

def load_suite(test_name):
    data = {}
    for branch in ["baseline", "upstream"]:
        folder = f"{base_dir}/{test_name}_{branch}"
        idle = read_eb(f"{folder}/idle_baseline.csv")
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
# 1. STRESS TEST FIGURE (stress_comparison.png / .pdf)
# ==============================================================================
stress = load_suite("pop_stress")
fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.8))

# Panel A: Stacked Energy Breakdown + Efficiency
ax = axes[0]
b_j_req = stress["baseline"]["inc_med"] / stress["baseline"]["ok_per_run"]
u_j_req = stress["upstream"]["inc_med"] / stress["upstream"]["ok_per_run"]
labels = [
    f"baseline\n({b_j_req:.4f} J/ok_req\n{stress['baseline']['err_pct']:.1f}% err)",
    f"upstream\n({u_j_req:.4f} J/ok_req\n{stress['upstream']['err_pct']:.1f}% err)",
]
idles = [stress["baseline"]["scaled_idle_med"], stress["upstream"]["scaled_idle_med"]]
incs = [stress["baseline"]["inc_med"], stress["upstream"]["inc_med"]]
x = [0, 1]

ax.bar(x, idles, width=0.48, label="Scaled Idle (32 s)", color="#cbd5e1")
ax.bar(x, incs, width=0.48, bottom=idles, label="Incremental Workload", color=["#2563eb", "#ea580c"])
for i, (iv, incv) in enumerate(zip(idles, incs)):
    ax.text(i, iv / 2, f"{iv:.1f} J", ha="center", va="center", color="#1e293b", fontweight="bold")
    ax.text(i, iv + incv / 2, f"{incv:.1f} J", ha="center", va="center", color="white", fontweight="bold")
    ax.text(i, iv + incv + 12, f"Total: {iv + incv:.1f} J", ha="center", va="bottom", fontsize=9, fontweight="bold")

ax.set_xticks(x)
ax.set_xticklabels(labels)
ax.set_ylabel("Median Energy (Joules)")
ax.set_ylim(0, 980)
ax.set_title("A. Stress Energy & Goodput Efficiency\n(-2.83% J/ok_req in baseline)", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)

# Panel B: Run-to-Run Incremental Energy (n = 3)
ax = axes[1]
for idx, (br, col, box_col) in enumerate([("baseline", "#1d4ed8", "#93c5fd"), ("upstream", "#c2410c", "#fdba74")]):
    vals = stress[br]["inc_j"]
    med = stress[br]["inc_med"]
    ax.bar(idx, med, width=0.42, color=box_col, edgecolor="#475569", alpha=0.65)
    ax.hlines(med, idx - 0.21, idx + 0.21, color="#0f172a", linewidth=2.2, zorder=4)
    xs = [idx - 0.06, idx, idx + 0.06]
    ax.scatter(xs, vals, color=col, s=55, zorder=5)
    for xv, yv in zip(xs, vals):
        ax.text(xv + 0.08, yv, f"{yv:.1f}", fontsize=8, va="center", color=col)

ax.set_xticks([0, 1])
ax.set_xticklabels(["baseline\n(11,918 ok reqs)", "upstream\n(11,311 ok reqs)"])
ax.set_ylabel("Incremental Energy per 30 s Run (J)")
ax.set_ylim(540, 670)
ax.set_title("B. Run-to-Run Dispersion (n = 3)\n(Median bar + individual runs)", fontweight="bold")

# Panel C: Power Profile Over Time (Median Run)
ax = axes[2]
ax.plot(stress["baseline"]["med_run"]["times"], stress["baseline"]["med_run"]["powers"], label="baseline (median run)", color="#2563eb", linewidth=1.7)
ax.plot(stress["upstream"]["med_run"]["times"], stress["upstream"]["med_run"]["powers"], label="upstream (median run)", color="#ea580c", linewidth=1.7)
ax.axvspan(0, 10.0, color="#e2e8f0", alpha=0.6, label="Ramp-up (0-10 s)")
ax.axvspan(10.0, 30.0, color="#fef3c7", alpha=0.5, label="Peak stress (150 threads)")
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("System Power (Watts)")
ax.set_title("C. Stress Power Profile Over Time\n(150 concurrent threads, 0 ms think)", fontweight="bold")
ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), frameon=False, fontsize=8.5)

plt.tight_layout()
plt.savefig(f"{base_dir}/stress_comparison.png", dpi=300, bbox_inches="tight")
plt.savefig(f"{base_dir}/stress_comparison.pdf", bbox_inches="tight")
plt.close(fig)

# ==============================================================================
# 2. SPIKE TEST FIGURE (spike_comparison.png / .pdf)
# ==============================================================================
spike = load_suite("pop_spike")
fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.8))

# Panel A: Total Energy + Completed Requests & Error Rate
ax = axes[0]
tots = [spike["baseline"]["tot_med"], spike["upstream"]["tot_med"]]
# Replace lines 168–171 with:
labels = [
    f"baseline\n({int(round(spike['baseline']['ok_per_run'])):,} ok reqs\n{spike['baseline']['err_pct']:.2f}% err)",
    f"upstream\n({int(round(spike['upstream']['ok_per_run'])):,} ok reqs\n{spike['upstream']['err_pct']:.2f}% err)",
]

bars = ax.bar([0, 1], tots, width=0.48, color=["#2563eb", "#ea580c"])
for i, tv in enumerate(tots):
    ax.text(i, tv / 2, f"{tv:.2f} J", ha="center", va="center", color="white", fontweight="bold")
    ax.text(i, tv + 12, f"Avg: {statistics.mean(spike['baseline' if i==0 else 'upstream']['med_run']['powers']):.2f} W", ha="center", va="bottom", fontsize=9, fontweight="bold")

ax.set_xticks([0, 1])
ax.set_xticklabels(labels)
ax.set_ylabel("Median Total Energy (Joules)")
ax.set_ylim(0, 980)
diff_ok = int(round(spike["baseline"]["ok_per_run"] - spike["upstream"]["ok_per_run"]))
ax.set_title(f"A. Spike Total Energy & Surge Survival\n({diff_ok:+d} more completed reqs in baseline)", fontweight="bold")


# Panel B: Run-to-Run Total Energy (n = 3)
ax = axes[1]
for idx, (br, col, box_col) in enumerate([("baseline", "#1d4ed8", "#93c5fd"), ("upstream", "#c2410c", "#fdba74")]):
    vals = spike[br]["tot_j"]
    med = spike[br]["tot_med"]
    ax.bar(idx, med, width=0.42, color=box_col, edgecolor="#475569", alpha=0.65)
    ax.hlines(med, idx - 0.21, idx + 0.21, color="#0f172a", linewidth=2.2, zorder=4)
    xs = [idx - 0.06, idx, idx + 0.06]
    ax.scatter(xs, vals, color=col, s=55, zorder=5)
    for xv, yv in zip(xs, vals):
        ax.text(xv + 0.08, yv, f"{yv:.1f}", fontsize=8, va="center", color=col)

ax.set_xticks([0, 1])
ax.set_xticklabels(["baseline\n(n = 3)", "upstream\n(n = 3)"])
ax.set_ylabel("Total Energy per 40 s Run (J)")
ax.set_ylim(800, 865)
ax.set_title("B. Run-to-Run Total Energy (n = 3)\n(Median bar + individual runs)", fontweight="bold")

# Panel C: Power Profile & Recovery Over Time (Median Run)
ax = axes[2]
ax.plot(spike["baseline"]["med_run"]["times"], spike["baseline"]["med_run"]["powers"], label="baseline (median run)", color="#2563eb", linewidth=1.7)
ax.plot(spike["upstream"]["med_run"]["times"], spike["upstream"]["med_run"]["powers"], label="upstream (median run)", color="#ea580c", linewidth=1.7)
ax.axvspan(0, 15.0, color="#f1f5f9", alpha=0.8, label="Baseline (10 threads)")
ax.axvspan(15.0, 25.0, color="#fee2e2", alpha=0.65, label="Sudden Spike (+150 threads)")
ax.axvspan(25.0, 40.0, color="#dcfce7", alpha=0.55, label="Recovery (10 threads)")
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("System Power (Watts)")
ax.set_title("C. Spike Power & Recovery Profile\n(Abrupt surge at t = 15-25 s)", fontweight="bold")
ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), frameon=False, fontsize=8.5)

plt.tight_layout()
plt.savefig(f"{base_dir}/spike_comparison.png", dpi=300, bbox_inches="tight")
plt.savefig(f"{base_dir}/spike_comparison.pdf", bbox_inches="tight")
plt.close(fig)

# ==============================================================================
# 3. SOAK TEST FIGURE (soak_comparison.png / .pdf)
# ==============================================================================
soak = load_suite("pop_soak")
fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.8))

# Panel A: 10-Minute Energy Breakdown
ax = axes[0]
b_soak_jreq = soak["baseline"]["inc_med"] / soak["baseline"]["ok_per_run"]
u_soak_jreq = soak["upstream"]["inc_med"] / soak["upstream"]["ok_per_run"]
labels = [
    f"baseline\n(134,890 reqs\n{b_soak_jreq:.4f} J/req)",
    f"upstream\n(139,586 reqs\n{u_soak_jreq:.4f} J/req)",
]
idles = [soak["baseline"]["scaled_idle_med"], soak["upstream"]["scaled_idle_med"]]
incs = [soak["baseline"]["inc_med"], soak["upstream"]["inc_med"]]
x = [0, 1]

ax.bar(x, idles, width=0.48, label="Scaled Idle (605 s)", color="#cbd5e1")
ax.bar(x, incs, width=0.48, bottom=idles, label="Incremental Workload", color=["#2563eb", "#ea580c"])
for i, (iv, incv) in enumerate(zip(idles, incs)):
    ax.text(i, iv / 2, f"{iv:,.0f} J", ha="center", va="center", color="#1e293b", fontweight="bold")
    ax.text(i, iv + incv / 2, f"{incv:,.0f} J", ha="center", va="center", color="white", fontweight="bold")
    ax.text(i, iv + incv + 250, f"Total: {iv + incv:,.0f} J", ha="center", va="bottom", fontsize=9, fontweight="bold")

ax.set_xticks(x)
ax.set_xticklabels(labels)
ax.set_ylabel("Total Energy over 600 s (Joules)")
ax.set_ylim(0, 19200)
ax.set_title("A. 10-Minute Soak Energy Breakdown\n(-1.48% total energy in baseline, 0% err)", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)

# Panel B: Rolling Power Stability Across 10 Minutes (15 s bins)
ax = axes[1]
bt_p, by_p = rolling_series(soak["baseline"]["med_run"]["times"], soak["baseline"]["med_run"]["powers"], 15.0)
ut_p, uy_p = rolling_series(soak["upstream"]["med_run"]["times"], soak["upstream"]["med_run"]["powers"], 15.0)
ax.plot(bt_p, by_p, label="baseline (26.42 W avg)", color="#2563eb", linewidth=1.8)
ax.plot(ut_p, uy_p, label="upstream (26.82 W avg)", color="#ea580c", linewidth=1.8)
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("15 s Rolling Power (Watts)")
ax.set_ylim(20, 34)
ax.set_title("B. Power Stability Over 10 Minutes\n(No thermal throttling or power drift)", fontweight="bold")
ax.legend(loc="upper left", frameon=False, fontsize=8.5)

# Panel C: Rolling HTTP Latency Stability Across 10 Minutes (15 s bins)
# Replace lines 263–274 with:
ax = axes[2]
for br, col in [("baseline", "#2563eb"), ("upstream", "#ea580c")]:
    recs = soak[br]["jtls"][0]["records"]
    r_t = [r[0] for r in recs]
    r_l = [r[1] for r in recs]
    avg_ms = statistics.mean(r_l)
    lt, ly = rolling_series(r_t, r_l, 15.0)
    ax.plot(lt, ly, label=f"{br} ({avg_ms:.1f} ms avg)", color=col, linewidth=1.8)

tot_reqs = int(soak["baseline"]["ok_per_run"] + soak["upstream"]["ok_per_run"])
ax.set_xlabel("Time (seconds)")
ax.set_ylabel("15 s Rolling Mean Latency (ms)")
ax.set_ylim(25, 115)
ax.set_title(f"C. Latency Stability Over 10 Minutes\n(0.00% HTTP errors across {tot_reqs:,} reqs)", fontweight="bold")

ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), frameon=False, fontsize=8.5)

plt.tight_layout()
plt.savefig(f"{base_dir}/soak_comparison.png", dpi=300, bbox_inches="tight")
plt.savefig(f"{base_dir}/soak_comparison.pdf", bbox_inches="tight")
plt.close(fig)

print("Generated stress_comparison, spike_comparison, and soak_comparison (.png and .pdf) in ~/eb_results/")

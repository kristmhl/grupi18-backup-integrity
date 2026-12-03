"""Hapi 17: analiza statistikore nga CSV-te e rezultateve (pa Docker).

Perdorimi (nga rrenja e projektit):
    python analysis/stats.py            # tabelat + figurat ne data/results/analysis/
    python analysis/stats.py --check    # + verifikon numrat kryesore (ddështon nese ndryshojne)

Hyrja : data/results/verify_{hash,native,restore}.csv, objectlock.csv
Dalja : data/results/analysis/*.csv dhe fig_*.png

Metoda:
  - Zbulimi vleresohet per backup nga rep 1 (zbulimi eshte deterministik; 8 rreshta te rep 4
    jane crash te Docker dhe raportohen veçmas ne detection_all_reps_raw_vs_adjusted.csv).
  - Intervale 95% Wilson per TPR/FPR; McNemar i sakte (binomial) per çifte metodash mbi te njejtat
    backup te korruptuara, korrigjim Holm brenda familjes.
  - Koha: mesatare per rep mbi backup-et e shendosha, pastaj mesatare + interval t 95% mbi reps.
    Wilcoxon i çiftuar mbi backup (mesatare mbi reps), Holm, rank-biserial.
Varet nga: pandas, numpy, scipy, matplotlib.
"""
import argparse
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "data" / "results"
OUT = RES / "analysis"

TOOLS = ["pgdump", "pgbackrest", "mariabackup"]
NAMES = {"sha256": "SHA-256", "sha256_gpg": "SHA-256 + GPG", "native": "native",
         "native_toc": "native (TOC)", "native_read": "native (full read)",
         "restore_basic": "restore", "restore_compare": "restore + compare"}
ORDER = {"pgdump": ["sha256", "sha256_gpg", "native_toc", "native_read", "restore_basic", "restore_compare"],
         "pgbackrest": ["sha256", "sha256_gpg", "native", "restore_basic", "restore_compare"],
         "mariabackup": ["sha256", "sha256_gpg", "native", "restore_basic", "restore_compare"]}
TCOL = {"pgdump": "#0072B2", "pgbackrest": "#D55E00", "mariabackup": "#009E73"}
MARK = {"sha256": "s", "sha256_gpg": "D", "native": "^", "native_toc": "^", "native_read": "^",
        "restore_basic": "o", "restore_compare": "P"}
# Dy rreshta te rep 4 (mariabackup native, backup te shendosha) me gabim te pashpjegueshem, jo te perseritur ne rep 1-3,5
ANOMALY = {(4, "mariabackup", "native", "mariabackup_069"), (4, "mariabackup", "native", "mariabackup_070")}


def wilson(k, n, z=1.959964):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def holm(p):
    p = np.asarray(p, dtype=float)
    order = np.argsort(p)
    m = len(p)
    adj = np.empty(m)
    run = 0.0
    for i, j in enumerate(order):
        run = max(run, (m - i) * p[j])
        adj[j] = min(1.0, run)
    return adj


def mcnemar_exact(x, y):
    b = int(((x == 1) & (y == 0)).sum())
    c = int(((x == 0) & (y == 1)).sum())
    p = 1.0 if b + c == 0 else min(1.0, 2 * stats.binom.cdf(min(b, c), b + c, 0.5))
    return b, c, p


def load():
    V = pd.concat([pd.read_csv(RES / f) for f in ("verify_hash.csv", "verify_native.csv", "verify_restore.csv")],
                  ignore_index=True)
    V["crash"] = V["reason"].fillna("").str.contains("/usr/local/go/src/runtime/")
    key = list(zip(V.rep, V.tool, V.approach, V.backup_id))
    V["anomaly"] = [k in ANOMALY for k in key]
    return V


def detection(V):
    D = V[V.rep == 1]
    rows = []
    for (t, a), g in D.groupby(["tool", "approach"]):
        c, cl = g[g.label == "corrupted"], g[g.label == "clean"]
        k, n, fp, m = int(c.detected.sum()), len(c), int(cl.detected.sum()), len(cl)
        lo, hi = wilson(k, n)
        flo, fhi = wilson(fp, m)
        rows.append(dict(tool=t, approach=a, tp=k, n_corrupted=n, tpr=k / n, tpr_lo=lo, tpr_hi=hi,
                         fp=fp, n_clean=m, fpr=fp / m, fpr_lo=flo, fpr_hi=fhi))
    DT = pd.DataFrame(rows)
    DT.to_csv(OUT / "detection_summary.csv", index=False)

    bt = (D[D.label == "corrupted"].groupby(["tool", "approach", "corruption_type"]).detected
          .agg(["sum", "count"]).reset_index())
    bt.columns = ["tool", "approach", "corruption_type", "detected", "n"]
    bt.to_csv(OUT / "detection_by_type.csv", index=False)

    def rate(df):
        out = []
        for (t, a), g in df.groupby(["tool", "approach"]):
            c, cl = g[g.label == "corrupted"], g[g.label == "clean"]
            out.append(dict(tool=t, approach=a, tp=int(c.detected.sum()), n_c=len(c),
                            fp=int(cl.detected.sum()), n_cl=len(cl)))
        return pd.DataFrame(out)
    bad = V.crash | V.anomaly
    R = rate(V).merge(rate(V[~bad]), on=["tool", "approach"], suffixes=("_raw", "_adj"))
    R["tpr_raw"], R["tpr_adj"] = R.tp_raw / R.n_c_raw, R.tp_adj / R.n_c_adj
    R["fpr_raw"], R["fpr_adj"] = R.fp_raw / R.n_cl_raw, R.fp_adj / R.n_cl_adj
    R.to_csv(OUT / "detection_all_reps_raw_vs_adjusted.csv", index=False)
    return D, DT


def mcnemar_table(D):
    pairs = [("sha256", "sha256_gpg"), ("sha256", "native"), ("sha256", "native_read"),
             ("sha256_gpg", "restore_compare"), ("native", "restore_compare"),
             ("native_read", "restore_compare"), ("restore_basic", "restore_compare"), ("sha256_gpg", "native")]
    rows = []
    for t, g in D[D.label == "corrupted"].groupby("tool"):
        P = g.pivot(index="backup_id", columns="approach", values="detected")
        for a, b in pairs:
            if a in P and b in P:
                n10, n01, p = mcnemar_exact(P[a], P[b])
                rows.append(dict(tool=t, A=a, B=b, A_only=n10, B_only=n01, p_exact=p))
    MC = pd.DataFrame(rows)
    MC["p_holm"] = holm(MC.p_exact)
    # Pooled over tools (same attack classes in each tool): sha256 vs sha256_gpg on all altered backups
    g = D[(D.label == "corrupted") & D.approach.isin(["sha256", "sha256_gpg"])]
    P = g.pivot(index="backup_id", columns="approach", values="detected")
    n10, n01, p = mcnemar_exact(P["sha256"], P["sha256_gpg"])
    MC = pd.concat([MC, pd.DataFrame([dict(tool="pooled", A="sha256", B="sha256_gpg", A_only=n10,
                                           B_only=n01, p_exact=p, p_holm=p)])], ignore_index=True)
    MC.to_csv(OUT / "mcnemar.csv", index=False)
    return MC


def timing(V):
    clean = V[(V.label == "clean") & ~V.anomaly]
    pr = clean.groupby(["tool", "approach", "rep"]).time_s.mean().reset_index()
    rows = []
    for (t, a), g in pr.groupby(["tool", "approach"]):
        x = g.time_s.values
        m, s = x.mean(), x.std(ddof=1)
        h = stats.t.ppf(0.975, len(x) - 1) * s / np.sqrt(len(x))
        rows.append(dict(tool=t, approach=a, reps=len(x), mean_s=m, sd_between_reps=s, ci_lo=m - h, ci_hi=m + h))
    TT = pd.DataFrame(rows)
    TT.to_csv(OUT / "timing_summary.csv", index=False)

    pb = clean.groupby(["tool", "approach", "backup_id"]).time_s.mean().reset_index()
    tpairs = [("sha256", "sha256_gpg"), ("sha256_gpg", "native"), ("sha256_gpg", "native_read"),
              ("native", "restore_compare"), ("native_read", "restore_compare"),
              ("restore_basic", "restore_compare"), ("sha256_gpg", "restore_compare")]
    rows = []
    for t, g in pb.groupby("tool"):
        P = g.pivot(index="backup_id", columns="approach", values="time_s")
        for a, b in tpairs:
            if a in P and b in P:
                d = (P[b] - P[a]).dropna()
                w = stats.wilcoxon(d) if (d != 0).any() else None
                r = stats.rankdata(np.abs(d))
                rb = (r[d > 0].sum() - r[d < 0].sum()) / r.sum()
                rows.append(dict(tool=t, A=a, B=b, n=len(d), median_A=P[a].median(), median_B=P[b].median(),
                                 median_diff=d.median(), p=w.pvalue if w else np.nan, rank_biserial=rb))
    TW = pd.DataFrame(rows)
    TW["p_holm"] = holm(TW.p.fillna(1))
    TW.to_csv(OUT / "wilcoxon_time.csv", index=False)
    return TT


SCEN = [("none", "backup", "none / backup"), ("versioning", "backup", "versioning / backup"),
        ("governance", "backup", "governance / backup"),
        ("governance", "backup_bypass", "governance / backup + bypass perm."),
        ("governance", "root", "governance / root"), ("compliance", "backup", "compliance / backup"),
        ("compliance", "root", "compliance / root")]
OPS = ["delete_current", "delete_version", "overwrite", "shorten_retention", "shorten_delete_plain",
       "shorten_delete_hdr"]
OPLAB = ["delete\n(current)", "delete\n(version)", "overwrite", "shorten\nretention", "shorten +\ndelete",
         "shorten + delete\n+ bypass header"]


def objectlock():
    O = pd.read_csv(RES / "objectlock.csv")
    S = (O.groupby(["bucket_mode", "actor", "op"])
         .agg(trials=("rep", "size"), reps=("rep", "nunique"), destroyed=("data_destroyed", "sum"),
              intact=("original_intact", "sum"), latest_orig=("latest_is_original", "sum")).reset_index())
    S.to_csv(OUT / "objectlock_summary.csv", index=False)
    return O


def style():
    plt.rcParams.update({"font.size": 9, "axes.labelsize": 9, "xtick.labelsize": 7, "ytick.labelsize": 7,
                         "legend.fontsize": 7, "axes.spines.top": False, "axes.spines.right": False,
                         "xtick.direction": "out", "ytick.direction": "out", "legend.frameon": False,
                         "savefig.dpi": 400, "savefig.bbox": "tight", "pdf.fonttype": 42})


def clip(a):
    return max(0.0, float(a))


def figures(DT, TT, O):
    style()
    # Fig 1: detection
    fig, ax = plt.subplots(figsize=(3.5, 4.2))
    y, yt, yl, grp = 0, [], [], []
    for t in TOOLS:
        start = y
        for a in ORDER[t]:
            r = DT[(DT.tool == t) & (DT.approach == a)].iloc[0]
            ax.errorbar(r.tpr, y, xerr=[[clip(r.tpr - r.tpr_lo)], [clip(r.tpr_hi - r.tpr)]], fmt="o",
                        color=TCOL[t], ms=4, capsize=2, lw=1, clip_on=False)
            ax.text(1.06, y, f"{int(r.tp)}/{int(r.n_corrupted)}", va="center", ha="left", fontsize=7)
            yt.append(y)
            yl.append(NAMES[a])
            y += 1
        grp.append((t, start, y - 1))
        y += 0.8
    ax.set_yticks(yt)
    ax.set_yticklabels(yl)
    ax.invert_yaxis()
    ax.set_xlim(-0.03, 1.03)
    ax.set_xticks([0, .25, .5, .75, 1])
    ax.set_xticklabels(["0", "0.25", "0.5", "0.75", "1"])
    ax.set_xlabel("Detection rate of altered backups\n(95% Wilson CI)")
    for t, s, e in grp:
        ax.text(-0.66, (s + e) / 2, t, rotation=90, va="center", ha="center", fontsize=8, color=TCOL[t],
                transform=ax.get_yaxis_transform())
    fig.subplots_adjust(left=0.42, right=0.88, bottom=0.14)
    fig.savefig(OUT / "fig_detection.png")
    plt.close(fig)

    # Fig 2: cost vs detection
    fig, ax = plt.subplots(figsize=(3.5, 3.0))
    for t in TOOLS:
        for a in ORDER[t]:
            r = DT[(DT.tool == t) & (DT.approach == a)].iloc[0]
            q = TT[(TT.tool == t) & (TT.approach == a)].iloc[0]
            ax.errorbar(q.mean_s, r.tpr, xerr=[[clip(q.mean_s - q.ci_lo)], [clip(q.ci_hi - q.mean_s)]],
                        fmt=MARK[a], color=TCOL[t], ms=4.5, lw=0.8, capsize=1.5,
                        mfc=TCOL[t] if a != "sha256" else "white", clip_on=False)
    ax.set_xscale("log")
    ax.set_ylim(-0.05, 1.12)
    ax.set_xlim(0.05, 60)
    ax.set_xlabel("Verification time per backup (s, log scale)")
    ax.set_ylabel("Detection rate")
    h = [Line2D([], [], marker="o", ls="", color=TCOL[t], label=t, ms=4.5) for t in TOOLS]
    h += [Line2D([], [], marker=MARK[a], ls="", color="#555", label=l, ms=4.5,
                 mfc="#555" if a != "sha256" else "white")
          for a, l in [("sha256", "SHA-256"), ("sha256_gpg", "SHA-256 + GPG"), ("native", "native"),
                       ("restore_basic", "restore"), ("restore_compare", "restore + compare")]]
    ax.legend(handles=h, loc="lower right", ncol=2, columnspacing=0.8, handletextpad=0.3, borderaxespad=0.2)
    fig.savefig(OUT / "fig_cost_detection.png")
    plt.close(fig)

    # Fig 3: object lock heatmap
    M = np.full((len(SCEN), len(OPS)), np.nan)
    T = {}
    for i, (m, a, _) in enumerate(SCEN):
        for j, o in enumerate(OPS):
            g = O[(O.bucket_mode == m) & (O.actor == a) & (O.op == o)]
            if len(g):
                M[i, j] = g.data_destroyed.sum() / len(g)
                T[(i, j)] = f"{int(g.data_destroyed.sum())}/{len(g)}"
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    im = ax.imshow(M, cmap=plt.cm.Oranges, vmin=0, vmax=1, aspect="auto")
    for (i, j), s in T.items():
        ax.text(j, i, s, ha="center", va="center", fontsize=7, color="white" if M[i, j] > 0.6 else "black")
    ax.set_xticks(range(len(OPS)))
    ax.set_xticklabels(OPLAB)
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(SCEN)))
    ax.set_yticklabels([s[2] for s in SCEN])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.tick_params(length=0)
    cb = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.02)
    cb.set_label("Fraction of trials with data destroyed")
    cb.outline.set_visible(False)
    fig.subplots_adjust(left=0.27, right=0.93, top=0.80, bottom=0.04)
    fig.savefig(OUT / "fig_objectlock.png")
    plt.close(fig)


def check(DT, TT, O):
    """Numrat kryesore te raportuar ne paper; dështon nese te dhenat ose analiza ndryshojne."""
    def tp(t, a):
        r = DT[(DT.tool == t) & (DT.approach == a)].iloc[0]
        return int(r.tp), int(r.n_corrupted), int(r.fp)
    exp = {("pgdump", "sha256"): (24, 30), ("pgbackrest", "sha256"): (18, 24), ("mariabackup", "sha256"): (18, 24),
           ("pgdump", "native_toc"): (0, 30), ("pgdump", "native_read"): (18, 30),
           ("pgdump", "restore_basic"): (18, 30), ("pgbackrest", "native"): (24, 24),
           ("mariabackup", "native"): (24, 24)}
    for t in TOOLS:
        for a in ("sha256_gpg", "restore_compare"):
            exp[(t, a)] = (int(DT[(DT.tool == t) & (DT.approach == a)].n_corrupted.iloc[0]),) * 2
    errs = []
    for (t, a), (k, n) in exp.items():
        got = tp(t, a)
        if got[:2] != (k, n):
            errs.append(f"{t}/{a}: {got[:2]} != {(k, n)}")
        if got[2] != 0:
            errs.append(f"{t}/{a}: fp {got[2]} != 0")
    tot = {a: sum(tp(t, a)[0] for t in TOOLS) for a in ("sha256", "sha256_gpg", "restore_compare")}
    if tot != {"sha256": 60, "sha256_gpg": 78, "restore_compare": 78}:
        errs.append(f"totals {tot}")
    comp = O[(O.bucket_mode == "compliance")].data_destroyed.sum()
    if comp != 0:
        errs.append(f"compliance destroyed {comp}")
    gov = O[(O.bucket_mode == "governance") & (O.actor == "backup") & (O.op == "shorten_delete_hdr")]
    if not (len(gov) == 4 and gov.data_destroyed.sum() == 4):
        errs.append("governance two-step attack != 4/4")
    if errs:
        print("CHECK FAILED:\n  " + "\n  ".join(errs))
        sys.exit(1)
    print("check OK: sha256 60/78, sha256_gpg 78/78, restore_compare 78/78, compliance 0 destroyed, governance two-step 4/4")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    V = load()
    D, DT = detection(V)
    mcnemar_table(D)
    TT = timing(V)
    O = objectlock()
    figures(DT, TT, O)
    print(f"written to {OUT}")
    if args.check:
        check(DT, TT, O)


if __name__ == "__main__":
    main()

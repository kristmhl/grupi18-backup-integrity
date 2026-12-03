"""Hapi 13: kosto dhe koha-deri-ne-zbulim nga CSV ekzistuese (rep 1..N). Vetem stdlib."""
import csv, statistics as st, collections
from pathlib import Path

R = Path(__file__).resolve().parent.parent / "data"
res = R / "results"
man = {r["backup_id"]: r for r in csv.DictReader((R / "backups" / "manifest.csv").open(encoding="utf-8"))}

rows = []
for f in ("verify_hash", "verify_native", "verify_restore"):
    p = res / f"{f}.csv"
    if p.exists():
        rows += list(csv.DictReader(p.open(encoding="utf-8")))

def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None

g = collections.defaultdict(list)
for r in rows:
    g[(r["tool"], r["approach"])].append(r)

out = []
for (tool, ap), rs in sorted(g.items()):
    t_all = [num(r["time_s"]) for r in rs if num(r["time_s"]) is not None]
    t_bad = [num(r["time_s"]) for r in rs if r["label"] == "corrupted" and num(r["time_s"]) is not None]
    t_ok = [num(r["time_s"]) for r in rs if r["label"] == "clean" and num(r["time_s"]) is not None]
    det = [int(r["detected"]) for r in rs if r["label"] == "corrupted"]
    fp = [int(r["detected"]) for r in rs if r["label"] == "clean"]
    # sekonda per GB (vetem per backup-et me madhesi ne manifest)
    gb = sum(float(man[r["backup_id"]]["bytes"]) for r in rs if r["backup_id"] in man and r["label"] == "clean") / 1e9
    tc = sum(num(r["time_s"]) or 0 for r in rs if r["label"] == "clean")
    bk = [float(man[r["backup_id"]]["duration_s"]) for r in rs if r["backup_id"] in man and r["label"] == "clean"]
    mean_bk = st.mean(bk) if bk else None
    out.append({
        "tool": tool, "approach": ap,
        "n_corrupted": len(det), "tpr": round(sum(det) / len(det), 4) if det else "",
        "n_clean": len(fp), "fpr": round(sum(fp) / len(fp), 4) if fp else "",
        "mean_s_all": round(st.mean(t_all), 3), "mean_s_corrupted": round(st.mean(t_bad), 3) if t_bad else "",
        "mean_s_clean": round(st.mean(t_ok), 3) if t_ok else "",
        "sd_s_clean": round(st.stdev(t_ok), 3) if len(t_ok) > 1 else "",
        "s_per_GB_clean": round(tc / gb, 2) if gb else "",
        "mean_backup_s": round(mean_bk, 2) if mean_bk else "",
        "verify_over_backup": round(st.mean(t_ok) / mean_bk, 2) if t_ok and mean_bk else "",
    })

dest = res / "cost_summary.csv"
with dest.open("w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0].keys())); w.writeheader(); w.writerows(out)
print(f"{'tool':12}{'approach':16}{'TPR':>6}{'FPR':>6}{'s/clean':>9}{'s/GB':>8}{'ver/bkp':>9}")
for o in out:
    print(f"{o['tool']:12}{o['approach']:16}{o['tpr']!s:>6}{o['fpr']!s:>6}{o['mean_s_clean']!s:>9}{o['s_per_GB_clean']!s:>8}{o['verify_over_backup']!s:>9}")
print("->", dest)

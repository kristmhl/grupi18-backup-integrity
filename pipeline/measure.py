"""Hapi 14: kosto e burimeve per metoda: koha, CPU i hostit (sekonda), hapesira shtese.
Ekzekutim: pip install psutil ; python measure.py [--n 5]
Kompjuteri duhet te jete i lire (mos e perdor gjate matjes). CPU = delta e sekondave CPU te
gjithe hostit (user+system, te gjitha bërthamat, perfshin VM-ne e Docker/WSL2) minus baza e boshe."""
import argparse, csv, statistics as st, sys, time
from pathlib import Path
import psutil

import integrity, native, restore

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "data" / "results"


def cpu_total():
    t = psutil.cpu_times()
    return t.user + t.system


def timed(fn, base_rate):
    c0, t0 = cpu_total(), time.perf_counter()
    fn()
    wall = time.perf_counter() - t0
    cpu = max(0.0, (cpu_total() - c0) - base_rate * wall)
    return wall, cpu


def idle_rate(secs=10):
    c0, t0 = cpu_total(), time.perf_counter()
    time.sleep(secs)
    return (cpu_total() - c0) / (time.perf_counter() - t0)


def pick(rows, tool, n):
    clean = [r for r in rows if r["tool"] == tool and r["label"] == "clean"]
    step = max(1, len(clean) // n)
    return clean[::step][:n]


def hash_fns(r):
    d = integrity.ref_dir(r)
    p = ROOT / r["path"]
    return {"sha256": lambda: integrity.check_hashes(p, integrity.parse_manifest(d / integrity.SUMS)),
            "sha256_gpg": lambda: (integrity.check_hashes(p, integrity.parse_manifest(d / integrity.SUMS)),
                                   integrity.gpg(["--verify", integrity.SIG, integrity.SUMS], cwd=d))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    a = ap.parse_args()
    rows = integrity.read_labels()
    env = restore.load_env()
    print("Matje e CPU-se boshe (10 s)... mos e perdor kompjuterin.")
    base = idle_rate()
    print(f"  baza: {base:.3f} CPU-sekonda per sekonde (host me {psutil.cpu_count()} nenprocesore)")
    out = []
    for tool in ("pgdump", "pgbackrest", "mariabackup"):
        for r in pick(rows, tool, a.n):
            fns = {**hash_fns(r), **native.approaches(r)}
            fns["restore_compare"] = lambda r=r: restore.restore_one(r, env)
            for name, fn in fns.items():
                wall, cpu = timed(fn, base)
                out.append({"tool": tool, "approach": name, "backup_id": r["backup_id"],
                            "wall_s": round(wall, 3), "cpu_s": round(cpu, 3)})
                print(f"  {r['backup_id']:14s} {name:16s} wall={wall:6.1f}s cpu={cpu:6.1f}s")
    dest = RES / "overhead_cpu.csv"
    with dest.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["tool", "approach", "backup_id", "wall_s", "cpu_s"])
        w.writeheader(); w.writerows(out)

    # hapesira: backup vs metadata e integritetit
    man = {r["backup_id"]: r for r in csv.DictReader((ROOT / "data" / "backups" / "manifest.csv").open(encoding="utf-8"))}
    sto = []
    for tool in ("pgdump", "pgbackrest", "mariabackup"):
        ids = [r["backup_id"] for r in rows if r["tool"] == tool and r["label"] == "clean"]
        bk = [float(man[i]["bytes"]) for i in ids if i in man]
        ov = []
        for i in ids:
            d = integrity.INTEG / i
            if d.exists():
                ov.append(sum(f.stat().st_size for f in d.iterdir() if f.is_file()))
        sto.append({"tool": tool, "n": len(bk), "mean_backup_bytes": int(st.mean(bk)) if bk else "",
                    "mean_integrity_bytes": int(st.mean(ov)) if ov else "",
                    "overhead_pct": round(100 * st.mean(ov) / st.mean(bk), 5) if ov and bk else ""})
    with (RES / "overhead_storage.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(sto[0].keys())); w.writeheader(); w.writerows(sto)

    g = {}
    for o in out:
        g.setdefault((o["tool"], o["approach"]), []).append(o)
    print(f"\n{'tool':12}{'approach':17}{'wall_s':>8}{'cpu_s':>8}{'cpu/wall':>9}")
    for (t, ap_), v in g.items():
        w_, c_ = st.mean(x["wall_s"] for x in v), st.mean(x["cpu_s"] for x in v)
        print(f"{t:12}{ap_:17}{w_:8.2f}{c_:8.2f}{c_ / w_ if w_ else 0:9.2f}")
    print()
    for s in sto:
        print(s)
    print("->", dest)


if __name__ == "__main__":
    main()

"""Hapi 10: verifikimi nativ i tool-it (qasja 2).

Perdorimi (nga folderi pipeline, ne cmd):
    python native.py --smoke     # prove e shpejte: 2 te shendoshe + 2 te korruptuar per tool
    python native.py --rep 1     # te gjitha backup-et (rifillon aty ku mbeti nese nderpritet)

Cfare ekzekutohet (brenda containerit te DB-se, backup-et i ushqehen nga hosti):
  pg_dump     : native_toc  = pg_restore --list          (lexon vetem TOC)
                native_read = pg_restore -f /dev/null    (lexon dhe dekompreson te gjitha te dhenat)
  pgBackRest  : native      = pgbackrest verify          (checksum e cdo skedari kunder manifestit)
  mariadb-bkp : native      = mbstream -x + mariadb-backup --prepare
Detektim = kod dalje jo-zero (pgbackrest verify: "status: error" ne dalje, pasi kodi mbetet 0). Rezultati: data/results/verify_native.csv
"""
import argparse
import csv
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "data" / "labels.csv"
RESULTS = ROOT / "data" / "results" / "verify_native.csv"
PG, MA = "g18-postgres", "g18-mariadb"
FIELDS = ["rep", "backup_id", "tool", "approach", "label", "corruption_type", "detected", "time_s", "reason"]
MB_SCRIPT = ('D=$(mktemp -d); mbstream -x -C "$D" && mariadb-backup --prepare --target-dir="$D"; '
             'rc=$?; rm -rf "$D"; exit $rc')


def dexec(args, stdin_path=None, bad_text=None):
    """Kthen (alarm, arsyeja). Alarm = kod jo-zero, ose bad_text ne dalje
    (pgbackrest verify e kthen kodin 0 edhe kur gjen skedare te prishur)."""
    f = open(stdin_path, "rb") if stdin_path else None
    try:
        r = subprocess.run(["docker", "exec", *(["-i"] if f else []), *args], stdin=f,
                           capture_output=True, text=True, errors="replace")
    finally:
        if f:
            f.close()
    lines = [l.strip() for l in (r.stderr + r.stdout).strip().splitlines() if l.strip()]
    if bad_text and any(bad_text in l.lower() for l in lines):
        hit = [l for l in lines if "invalid" in l.lower() or "missing" in l.lower() or "size" in l.lower()]
        return True, (hit[0] if hit else "status: error")[:160]
    return r.returncode != 0, (lines[-1][:160] if lines and r.returncode != 0 else "")


def cpath(row):
    return "/hostdata/" + row["path"].split("/", 1)[1]


def approaches(row):
    p = ROOT / row["path"]
    t = row["tool"]
    if t == "pgdump":
        return {"native_toc": lambda: dexec([PG, "pg_restore", "--list"], p),
                "native_read": lambda: dexec([PG, "pg_restore", "-f", "/dev/null"], p)}
    if t == "pgbackrest":
        return {"native": lambda: dexec(["-u", "postgres", PG, "pgbackrest", "--stanza=sds",
                                         f"--repo1-path={cpath(row)}", "--log-level-console=detail",
                                         "verify"], bad_text="status: error")}
    return {"native": lambda: dexec([MA, "sh", "-c", MB_SCRIPT], p)}


def read_csv(p):
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def select(rows, smoke):
    if not smoke:
        return rows
    out = []
    for t in ("pgdump", "pgbackrest", "mariabackup"):
        out += [r for r in rows if r["tool"] == t and r["label"] == "clean"][:2]
        out += [r for r in rows if r["tool"] == t and r["label"] == "corrupted"][:2]
    return out


def run(rep, smoke):
    rows = select(read_csv(LABELS), smoke)
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["rep"], r["backup_id"], r["approach"]) for r in read_csv(RESULTS)}
    new = not RESULTS.exists()
    with RESULTS.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for i, r in enumerate(rows, 1):
            for name, fn in approaches(r).items():
                if (str(rep), r["backup_id"], name) in done:
                    continue
                t0 = time.perf_counter()
                bad, why = fn()
                dt = time.perf_counter() - t0
                w.writerow({"rep": rep, "backup_id": r["backup_id"], "tool": r["tool"], "approach": name,
                            "label": r["label"], "corruption_type": r["corruption_type"],
                            "detected": int(bad), "time_s": round(dt, 3), "reason": why})
                f.flush()
                print(f"  [{i}/{len(rows)}] {r['backup_id']:34s} {name:12s} "
                      f"{'ALARM' if bad else 'ok   '} {dt:6.1f}s {why[:60]}")
    summary(rep)


def summary(rep):
    data = [r for r in read_csv(RESULTS) if r["rep"] == str(rep)]
    for key in sorted({(r["tool"], r["approach"]) for r in data}):
        sel = [r for r in data if (r["tool"], r["approach"]) == key]
        clean = [r for r in sel if r["label"] == "clean"]
        print(f"\n[{key[0]} / {key[1]}] false positives: {sum(int(r['detected']) for r in clean)}/{len(clean)}")
        for t in sorted({r["corruption_type"] for r in sel if r["label"] == "corrupted"}):
            g = [r for r in sel if r["corruption_type"] == t]
            print(f"  {t:22s} zbuluar {sum(int(r['detected']) for r in g)}/{len(g)}")
        print(f"  koha mesatare: {sum(float(r['time_s']) for r in sel) / len(sel):.2f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rep", type=int, default=1)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    run(a.rep, a.smoke)

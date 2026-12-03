"""Hapi 6: backup me tre tool (pg_dump, pgBackRest, mariadb-backup).

Perdorimi (nga folderi pipeline, ne cmd):
    python backup.py init                    # nje here: krijon stanza e pgBackRest
    python backup.py run --tool all --n 5    # 5 backup per cdo tool
    python backup.py run --tool pgdump --n 2
    python backup.py batch --total 70        # plotëson 70 per tool, me workload mes tyre
    python backup.py labels                  # sinkronizon data/labels.csv

Rezultati: data/backups/<tool>/... dhe data/backups/manifest.csv
Vetem biblioteka standarde; kerkon vetem Docker + lab/.env.
"""
import argparse
import csv
import subprocess
import shutil
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "backups"
MANIFEST = OUT / "manifest.csv"
PG = "g18-postgres"
MA = "g18-mariadb"
LABELS = ROOT / "data" / "labels.csv"
LABEL_FIELDS = ["backup_id", "tool", "db", "label", "corruption_type", "target_file", "path", "detail", "source_id"]
TOOL_DB = {"pgdump": "pg", "pgbackrest": "pg", "mariabackup": "maria"}
FIELDS = ["backup_id", "tool", "db", "path", "files", "bytes", "started_utc", "duration_s"]


def load_env():
    env = {}
    for line in (ROOT / "lab" / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


ENV = load_env()


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def next_id(tool):
    d = OUT / tool
    d.mkdir(parents=True, exist_ok=True)
    return f"{tool}_{len(list(d.iterdir())) + 1:03d}"


def size_of(path):
    if path.is_file():
        return 1, path.stat().st_size
    files = [p for p in path.rglob("*") if p.is_file()]
    return len(files), sum(p.stat().st_size for p in files)


def log_manifest(row):
    OUT.mkdir(parents=True, exist_ok=True)
    new = not MANIFEST.exists()
    with MANIFEST.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def record(bid, tool, db, path, started, t0):
    files, size = size_of(path)
    log_manifest({
        "backup_id": bid, "tool": tool, "db": db,
        "path": str(path.relative_to(ROOT)).replace("\\", "/"),
        "files": files, "bytes": size,
        "started_utc": started, "duration_s": round(time.perf_counter() - t0, 2),
    })
    print(f"  {bid}: {files} skedar, {size / 1e6:.1f} MB, {time.perf_counter() - t0:.1f}s")


def backup_pgdump():
    bid = next_id("pgdump")
    path = OUT / "pgdump" / f"{bid}.dump"
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.perf_counter()
    with path.open("wb") as f:
        run(["docker", "exec", PG, "pg_dump", "-U", ENV["PG_USER"], "-Fc", ENV["PG_DB"]], stdout=f)
    record(bid, "pgdump", "pg", path, started, t0)


def backup_pgbackrest():
    bid = next_id("pgbackrest")
    path = OUT / "pgbackrest" / bid
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.perf_counter()
    run(["docker", "exec", "-u", "postgres", PG, "pgbackrest", "--stanza=sds", "backup", "--type=full"])
    path.mkdir(parents=True)
    # snapshot i gjithe repo-s (retention-full=1: nje full + WAL qe i duhet).
    # tar ne stream; simlinket (backup/sds/latest) anashkalohen: Windows s'i lejon.
    p = subprocess.Popen(
        ["docker", "exec", "-u", "postgres", PG, "tar", "-C", "/var/lib/pgbackrest", "-cf", "-", "."],
        stdout=subprocess.PIPE)
    with tarfile.open(fileobj=p.stdout, mode="r|") as tf:
        for m in tf:
            if m.issym() or m.islnk():
                continue
            tf.extract(m, path)
    p.stdout.read()  # shter padding-un e tar; pa kete wait() mund te ngecet
    if p.wait() != 0:
        shutil.rmtree(path, ignore_errors=True)
        sys.exit("tar nga container dështoi")
    record(bid, "pgbackrest", "pg", path, started, t0)


MB_SCRIPT = (
    'T=$(mktemp -d); mariadb-backup --backup --stream={fmt} --target-dir=$T '
    '-uroot -p"$MARIADB_ROOT_PASSWORD"; rc=$?; rm -rf $T; exit $rc'
)


def backup_mariabackup():
    bid = next_id("mariabackup")
    path = OUT / "mariabackup" / f"{bid}.mbstream"
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.perf_counter()
    for fmt in ("mbstream", "xbstream"):
        with path.open("wb") as f:
            r = subprocess.run(["docker", "exec", MA, "sh", "-c", MB_SCRIPT.format(fmt=fmt)], stdout=f)
        if r.returncode == 0:
            break
        print(f"  format {fmt} dështoi, provoj tjetrin")
    else:
        sys.exit("mariadb-backup dështoi")
    record(bid, "mariabackup", "maria", path, started, t0)


TOOLS = {"pgdump": backup_pgdump, "pgbackrest": backup_pgbackrest, "mariabackup": backup_mariabackup}


def read_csv(p):
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sync_labels():
    """Shton ne labels.csv cdo backup nga manifesti qe s'ka etikete (label=clean)."""
    have = {r["backup_id"] for r in read_csv(LABELS)}
    new = [m for m in read_csv(MANIFEST) if m["backup_id"] not in have]
    if not new:
        return
    first = not LABELS.exists()
    with LABELS.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LABEL_FIELDS)
        if first:
            w.writeheader()
        for m in new:
            w.writerow({"backup_id": m["backup_id"], "tool": m["tool"], "db": m["db"],
                        "label": "clean", "corruption_type": "", "target_file": "", "path": m["path"]})


def cleanup_orphans(tool):
    """Fshin skedaret e mbetur nga backup i nderprere (jo ne manifest)."""
    known = {m["path"] for m in read_csv(MANIFEST)}
    d = OUT / tool
    if not d.exists():
        return
    for p in d.iterdir():
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        if rel not in known:
            print(f"  fshij mbetje e pjesshme: {rel}")
            shutil.rmtree(p) if p.is_dir() else p.unlink()


def workload(db, secs, seed):
    subprocess.run([sys.executable, str(ROOT / "data" / "workload.py"), "--db", db,
                    "--rate", "50", "--duration", str(secs), "--seed", str(seed)],
                   cwd=ROOT / "data", check=True, stdout=subprocess.DEVNULL)


def batch(tools, total, wsecs):
    for t in tools:
        cleanup_orphans(t)
        have = sum(1 for m in read_csv(MANIFEST) if m["tool"] == t)
        print(f"== {t}: {have}/{total}")
        while have < total:
            if shutil.disk_usage(OUT).free < 15e9:
                sys.exit("Pak hapesire (<15 GB). Ndalova.")
            if wsecs:
                workload(TOOL_DB[t], wsecs, 1000 + have)
            TOOLS[t]()
            have += 1
            sync_labels()


def init():
    run(["docker", "exec", "-u", "postgres", PG, "pgbackrest", "--stanza=sds", "stanza-create"])
    run(["docker", "exec", "-u", "postgres", PG, "pgbackrest", "--stanza=sds", "check"])
    print("pgBackRest gati.")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    r = sub.add_parser("run")
    r.add_argument("--tool", choices=["all", *TOOLS], default="all")
    r.add_argument("--n", type=int, default=5)
    b = sub.add_parser("batch")
    b.add_argument("--tool", choices=["all", *TOOLS], default="all")
    b.add_argument("--total", type=int, default=70, help="backup gjithsej per tool")
    b.add_argument("--workload-secs", type=int, default=3)
    sub.add_parser("labels")
    a = ap.parse_args()
    if a.cmd == "labels":
        sync_labels()
        return
    if a.cmd == "batch":
        batch(list(TOOLS) if a.tool == "all" else [a.tool], a.total, a.workload_secs)
        return
    if a.cmd == "init":
        init()
        return
    tools = list(TOOLS) if a.tool == "all" else [a.tool]
    for t in tools:
        print(f"== {t} x{a.n}")
        for _ in range(a.n):
            TOOLS[t]()


if __name__ == "__main__":
    main()

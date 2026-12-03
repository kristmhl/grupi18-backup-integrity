"""Hapi 8: harness-i i korruptimit.

Nga backup-et e shendosha (labels.csv, label=clean) krijon kopje te ndryshuara ne data/corrupted/
dhe i etiketon ne labels.csv (label=corrupted, lloji, skedari i prekur). Origjinalet nuk preken.

Perdorimi (nga folderi harness, ne cmd):
    python corrupt.py run      # krijon 78 backup te korruptuar (idempotent)
    python corrupt.py reset    # fshin data/corrupted dhe etiketat e korruptuara

Llojet: truncate, bitflip, delete_segment, tampered_consistent (te gjitha tool-et) dhe modified_rows (vetem pg_dump:
restore -> UPDATE rreshta -> dump i ri, pra backup strukturalisht i vlefshem me te dhena te ndryshuara).
Seed fiks (18): rezultati eshte i riprodhueshem.
"""
import argparse
import csv
import hashlib
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "data" / "labels.csv"
OUT = ROOT / "data" / "corrupted"
SEED = 18
PER_CLASS = 6
PG = "g18-postgres"
BASIC = ["truncate", "bitflip", "delete_segment"]
TAMPER = "tampered_consistent"  # si bitflip/modified_rows; hash-i i rillogaritur ndertohet te integrity.py
PLAN = {
    "pgdump": BASIC + ["modified_rows", TAMPER],
    "pgbackrest": BASIC + [TAMPER],
    "mariabackup": BASIC + [TAMPER],
}
FIELDS = ["backup_id", "tool", "db", "label", "corruption_type", "target_file", "path", "detail", "source_id"]


def load_env():
    env = {}
    for line in (ROOT / "lab" / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def read_labels():
    with LABELS.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_labels(rows):
    tmp = LABELS.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, restval="")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, LABELS)


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p):
    return str(p.relative_to(ROOT)).replace("\\", "/")


# ---------- korruptimet ne nivel skedari ----------

def truncate(f, rng):
    size = f.stat().st_size
    new = max(1, int(size * rng.uniform(0.1, 0.9)))
    with open(f, "r+b") as fh:
        fh.truncate(new)
    return f"{size}->{new} bytes"


def bitflip(f, rng):
    size = f.stat().st_size
    off, bit = rng.randrange(size), rng.randrange(8)
    with open(f, "r+b") as fh:
        fh.seek(off)
        b = fh.read(1)[0]
        fh.seek(off)
        fh.write(bytes([b ^ (1 << bit)]))
    return f"offset={off} bit={bit}"


def cut_segment(f, rng):
    size = f.stat().st_size
    seg = min(rng.choice([64 << 10, 256 << 10, 1 << 20]), size // 2)
    start = rng.randrange(0, size - seg)
    tmp = f.with_name(f.name + ".tmp")
    with open(f, "rb") as src, open(tmp, "wb") as dst:
        left = start
        while left:
            chunk = src.read(min(left, 1 << 20))
            dst.write(chunk)
            left -= len(chunk)
        src.seek(start + seg)
        shutil.copyfileobj(src, dst, 1 << 20)
    os.replace(tmp, f)
    return f"removed {seg} bytes at offset {start}"


def pick_target(root, rng):
    """Ne repo te pgBackRest: nje skedar te dhenash (pg_data/base/*, >=64KB), me peshe sipas madhesise."""
    cands = [p for p in root.rglob("*") if p.is_file() and "pg_data" in p.parts
             and "base" in p.parts and p.stat().st_size >= 65536]
    cands.sort()
    return rng.choices(cands, weights=[p.stat().st_size for p in cands])[0]


def modified_rows(src, dst, rng, env):
    u = env["PG_USER"]

    def dk(*a, **kw):
        return subprocess.run(["docker", "exec", *a], check=True, **kw)

    dk(PG, "dropdb", "-U", u, "--if-exists", "tamper")
    dk(PG, "createdb", "-U", u, "tamper")
    try:
        with open(src, "rb") as f:
            dk("-i", PG, "pg_restore", "-U", u, "-d", "tamper", "--no-owner", stdin=f)
        k = rng.choice([50, 200, 500])
        table, col, total = rng.choice([("orders", "total = total + 1", 240000),
                                        ("order_items", "qty = qty + 1", 720000)])
        mod = max(1, total // k)
        r = rng.randrange(mod)
        sql = (f"WITH u AS (UPDATE {table} SET {col} WHERE id % {mod} = {r} RETURNING 1) "
               f"SELECT count(*) FROM u")
        out = dk(PG, "psql", "-U", u, "-d", "tamper", "-tA", "-c", sql,
                 capture_output=True, text=True).stdout.strip()
        with open(dst, "wb") as f:
            dk(PG, "pg_dump", "-U", u, "-Fc", "tamper", stdout=f)
        return f"table={table} rows_modified={out}"
    finally:
        subprocess.run(["docker", "exec", PG, "dropdb", "-U", u, "--if-exists", "tamper"])


def make_one(tool, ctype, src, dst, rng, env):
    """Kthen (skedari_i_prekur, detaji)."""
    if ctype == TAMPER:
        # pg_dump: rreshta te modifikuar (backup i vlefshem); te tjerat: nje bit i kthyer
        return make_one(tool, "modified_rows" if src.suffix == ".dump" else "bitflip", src, dst, rng, env)
    if ctype == "modified_rows":
        detail = modified_rows(src, dst, rng, env)
        return rel(dst), detail
    if src.is_dir():
        shutil.copytree(src, dst)
        t = pick_target(dst, rng)
        name = rel(t)
        if ctype == "delete_segment":
            t.unlink()
            return name, "file removed"
        fn = truncate if ctype == "truncate" else bitflip
        return name, fn(t, rng)
    shutil.copyfile(src, dst)
    fn = {"truncate": truncate, "bitflip": bitflip, "delete_segment": cut_segment}[ctype]
    return rel(dst), fn(dst, rng)


def run():
    env = load_env()
    rows = read_labels()
    have = {r["backup_id"] for r in rows}
    clean = [r for r in rows if r["label"] == "clean"]
    made = 0
    for tool, classes in PLAN.items():
        ids = sorted(r["backup_id"] for r in clean if r["tool"] == tool)
        random.Random(f"{SEED}:{tool}").shuffle(ids)
        byid = {r["backup_id"]: r for r in clean}
        for i, sid in enumerate(ids[:len(classes) * PER_CLASS]):
            ctype = classes[i // PER_CLASS]
            cid = f"{sid}__{ctype}"
            if cid in have:
                continue
            src = ROOT / byid[sid]["path"]
            dst = OUT / tool / (cid + (src.suffix if src.is_file() else ""))
            dst.parent.mkdir(parents=True, exist_ok=True)
            rng = random.Random(f"{SEED}:{cid}")
            try:
                target, detail = make_one(tool, ctype, src, dst, rng, env)
                if src.is_file() and sha256(src) == sha256(dst):
                    raise RuntimeError("kopja nuk ndryshoi")
            except Exception:
                shutil.rmtree(dst) if dst.is_dir() else dst.unlink(missing_ok=True)
                raise
            rows.append({"backup_id": cid, "tool": tool, "db": byid[sid]["db"], "label": "corrupted",
                         "corruption_type": ctype, "target_file": target, "path": rel(dst),
                         "detail": detail, "source_id": sid})
            write_labels(rows)
            made += 1
            print(f"  {cid}: {detail}")
    print(f"U krijuan {made} backup te korruptuar. Gjithsej te korruptuar: "
          f"{sum(1 for r in rows if r['label'] == 'corrupted')}")


def reset():
    if OUT.exists():
        shutil.rmtree(OUT)
    write_labels([r for r in read_labels() if r["label"] == "clean"])
    print("Reset: u fshine te korruptuarit.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "reset"])
    a = ap.parse_args()
    run() if a.cmd == "run" else reset()

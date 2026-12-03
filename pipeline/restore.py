"""Hapi 11: test restore automatik me krahasim te dhenash (qasja 3).

Perdorimi (nga folderi pipeline, ne cmd):
    python restore.py --id pgdump_001      # nje backup, me dalje te detajuar (per diagnostikim)
    python restore.py --smoke              # prove e shpejte per te tre tool-et
    python restore.py --rep 1              # te gjitha (rifillon aty ku mbeti); --tool pgdump|pgbackrest|mariabackup

Cdo backup rikthehet ne nje instance te perkohshme (scratch), pastaj krahasohet:
  restore_basic   : rikthimi + ngritja e instances kryhen pa gabim (cfare bejne shumica e skripteve)
  restore_compare : + numri i rreshtave per tabele (i pritur nga logjet e workload-it)
                    + hash i permbajtjes per tabele (kunder rikthimit te backup-it te shendoshe burim)
Per backup-et e shendosha hash-i krahasohet me rikthimin e tyre te pare (rep 1: vetreferuese,
rep 2+: kunder rep 1), pra false positives te hash-it vlejne vetem per rep >= 2; numrat e rreshtave
dhe gabimet e rikthimit jane gjithmone te pavarura.
Rezultatet: data/results/verify_restore.csv, referenca: data/results/restore_reference.csv
"""
import argparse
import bisect
import csv
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "data" / "labels.csv"
MANIFEST = ROOT / "data" / "backups" / "manifest.csv"
LOGS = ROOT / "data" / "logs"
RESULTS = ROOT / "data" / "results" / "verify_restore.csv"
REF = ROOT / "data" / "results" / "restore_reference.csv"
PG, MA = "g18-postgres", "g18-mariadb"
FIELDS = ["rep", "backup_id", "tool", "approach", "label", "corruption_type", "detected", "time_s", "reason"]
TABLES = ("customers", "orders", "order_items")
INITIAL = {"customers": 60000, "orders": 240000, "order_items": 720000}
# logjet e workload-it para ricarkimit te te dhenave (18:10 UTC, 29.11.2026) injorohen
CUTOFF = datetime(2026, 11, 29, 18, 10)

SQL_PG = " UNION ALL ".join(
    f"SELECT '{t}', count(*), coalesce(sum(hashtextextended(x::text, 0)::numeric), 0) FROM {t} x" for t in TABLES)
_MA_COLS = {"customers": "id,name,email,country,created_at,notes",
            "orders": "id,customer_id,status,total,created_at,note",
            "order_items": "id,order_id,sku,qty,unit_price,description"}
SQL_MA = " UNION ALL ".join(
    f"SELECT '{t}', COUNT(*), COALESCE(SUM(CAST(CONV(LEFT(MD5(CONCAT_WS('|',{c})),15),16,10) AS UNSIGNED)),0) "
    f"FROM sds.{t}" for t, c in _MA_COLS.items())

PGBR_SCRIPT = r'''
REPO="$1"; SQL="$2"; U="$3"; DB="$4"
D=/tmp/rst_$$
cleanup() { pg_ctl -D "$D" -m immediate stop >/dev/null 2>&1; rm -rf "$D" "$D.log" "$D.srv" "$D.q"; }
trap cleanup EXIT
mkdir -p "$D" && chmod 700 "$D"
T0=$(date +%s%N)
pgbackrest --stanza=sds --repo1-path="$REPO" --pg1-path="$D" --type=immediate --target-action=promote \
  --log-level-console=warn restore >"$D.log" 2>&1 || { echo "STAGE restore_fail"; tail -n 1 "$D.log"; exit 0; }
pg_ctl -D "$D" -o "-p 5440 -c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp" -w -t 180 \
  -l "$D.srv" start >/dev/null 2>&1 || { echo "STAGE start_fail"; tail -n 2 "$D.srv" 2>/dev/null; exit 0; }
T1=$(date +%s%N); echo "T_RESTORE $(( (T1-T0)/1000000 ))"; echo "STAGE restore_ok"
psql -h /tmp -p 5440 -U "$U" -d "$DB" -tA -F'|' -c "$SQL" 2>"$D.q" || { echo "STAGE query_fail"; tail -n 1 "$D.q"; exit 0; }
T2=$(date +%s%N); echo "T_QUERY $(( (T2-T1)/1000000 ))"
'''

MB_SCRIPT = r'''
SQL="$1"
D=$(mktemp -d /tmp/rst.XXXXXX)
cleanup() { mariadb-admin --no-defaults -S "$D/s.sock" shutdown >/dev/null 2>&1; sleep 1; rm -rf "$D" "$D.err"; }
trap cleanup EXIT
T0=$(date +%s%N)
mbstream -x -C "$D" 2>"$D.err" || { echo "STAGE restore_fail"; tail -n 1 "$D.err"; exit 0; }
mariadb-backup --prepare --target-dir="$D" >"$D.err" 2>&1 || { echo "STAGE restore_fail"; tail -n 1 "$D.err"; exit 0; }
chown -R mysql:mysql "$D"
mariadbd --no-defaults --user=mysql --datadir="$D" --socket="$D/s.sock" --skip-grant-tables --skip-networking \
  --pid-file="$D/p.pid" --innodb-buffer-pool-size=256M >"$D.err" 2>&1 &
P=$!
i=0
until mariadb-admin --no-defaults -S "$D/s.sock" ping >/dev/null 2>&1; do
  i=$((i+1))
  if [ $i -gt 240 ] || ! kill -0 $P 2>/dev/null; then echo "STAGE start_fail"; tail -n 2 "$D.err"; exit 0; fi
  sleep 0.5
done
T1=$(date +%s%N); echo "T_RESTORE $(( (T1-T0)/1000000 ))"; echo "STAGE restore_ok"
mariadb --no-defaults -S "$D/s.sock" -N -B -e "$SQL" 2>"$D.err" || { echo "STAGE query_fail"; tail -n 1 "$D.err"; exit 0; }
T2=$(date +%s%N); echo "T_QUERY $(( (T2-T1)/1000000 ))"
'''


def load_env():
    env = {}
    for line in (ROOT / "lab" / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def read_csv(p):
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---------- numri i pritur i rreshtave nga logjet e workload-it ----------

def load_workload(db):
    pts = []
    for f in sorted(LOGS.glob(f"workload_{db}_*.csv")):
        for r in read_csv(f):
            t = datetime.fromisoformat(r["commit_time_utc"])
            if t >= CUTOFF:
                pts.append((t, int(r["customers_max_id"]), int(r["orders_max_id"]), int(r["items_max_id"])))
    pts.sort()
    return [p[0] for p in pts], pts


WL = {}


def expected_counts(db, started_utc):
    if db not in WL:
        WL[db] = load_workload(db)
    times, pts = WL[db]
    # started_utc ne manifest eshte i prere ne sekonde; workload-i mbaron para backup-it,
    # prandaj +1s i perfshin te gjitha transaksionet e kryera para fillimit real.
    t = datetime.fromisoformat(started_utc).astimezone(timezone.utc).replace(tzinfo=None) + timedelta(seconds=1)
    i = bisect.bisect_right(times, t)
    if i == 0:
        return dict(INITIAL)
    _, c, o, it = pts[i - 1]
    return {"customers": c, "orders": o, "order_items": it}


# ---------- docker ----------

def dx(args, stdin_path=None):
    f = open(stdin_path, "rb") if stdin_path else None
    try:
        return subprocess.run(["docker", "exec", *(["-i"] if f else []), *args], stdin=f,
                              capture_output=True, text=True, errors="replace")
    finally:
        if f:
            f.close()


def last_line(r):
    lines = [l.strip() for l in (r.stderr + r.stdout).splitlines() if l.strip()]
    return lines[-1][:140] if lines else ""


def parse_rows(text):
    out = {}
    for line in text.splitlines():
        p = line.replace("\t", "|").split("|")
        if len(p) == 3 and p[0] in TABLES:
            out[p[0]] = (int(p[1]), p[2].strip())
    return out


def parse_script(r):
    """Nga dalja e skripteve te containerit: stage, kohet (s), rreshtat, arsyeja."""
    info = {"stage": "", "t_restore": 0.0, "t_query": 0.0, "reason": ""}
    for line in r.stdout.splitlines():
        if line.startswith("STAGE "):
            info["stage"] = line.split(" ", 1)[1].strip()
        elif line.startswith("T_RESTORE "):
            info["t_restore"] = int(line.split()[1]) / 1000
        elif line.startswith("T_QUERY "):
            info["t_query"] = int(line.split()[1]) / 1000
        elif info["stage"] in ("restore_fail", "start_fail", "query_fail") and line.strip():
            info["reason"] = line.strip()[:140]
    info["rows"] = parse_rows(r.stdout)
    return info


def restore_one(row, env):
    """Kthen dict: basic_ok, query_ok, rows, t_restore, t_query, reason."""
    p, tool = ROOT / row["path"], row["tool"]
    if tool == "pgdump":
        u = env["PG_USER"]
        t0 = time.perf_counter()
        dx([PG, "dropdb", "-U", u, "--if-exists", "restore_test"])
        dx([PG, "createdb", "-U", u, "restore_test"])
        try:
            r = dx([PG, "pg_restore", "-U", u, "-d", "restore_test", "--no-owner", "--exit-on-error"], p)
            t1 = time.perf_counter()
            if r.returncode != 0:
                return {"basic_ok": False, "query_ok": False, "rows": {}, "t_restore": t1 - t0,
                        "t_query": 0.0, "reason": "restore: " + last_line(r)}
            q = dx([PG, "psql", "-U", u, "-d", "restore_test", "-tA", "-F", "|", "-c", SQL_PG])
            t2 = time.perf_counter()
            rows = parse_rows(q.stdout)
            ok = q.returncode == 0 and len(rows) == 3
            return {"basic_ok": True, "query_ok": ok, "rows": rows, "t_restore": t1 - t0, "t_query": t2 - t1,
                    "reason": "" if ok else "query: " + last_line(q)}
        finally:
            dx([PG, "dropdb", "-U", u, "--if-exists", "restore_test"])
    w0 = time.perf_counter()
    if tool == "pgbackrest":
        r = dx(["-u", "postgres", PG, "sh", "-c", PGBR_SCRIPT, "sh",
                "/hostdata/" + row["path"].split("/", 1)[1], SQL_PG, env["PG_USER"], env["PG_DB"]])
    else:
        r = dx([MA, "sh", "-c", MB_SCRIPT, "sh", SQL_MA], p)
    wall = time.perf_counter() - w0
    i = parse_script(r)
    if not i["t_restore"]:  # rikthimi deshtoi: koha deri te deshtimi (koha-deri-te-zbulimi)
        i["t_restore"] = wall
    basic = i["stage"] in ("restore_ok", "query_fail") or len(i["rows"]) == 3
    qok = len(i["rows"]) == 3
    reason = i["reason"] or ("" if qok else f"stage={i['stage'] or 'none'} " + last_line(r))
    return {"basic_ok": basic, "query_ok": qok, "rows": i["rows"], "t_restore": i["t_restore"],
            "t_query": i["t_query"], "reason": reason}


# ---------- referenca dhe krahasimi ----------

def load_ref():
    ref = {}
    for r in read_csv(REF):
        ref.setdefault(r["backup_id"], {})[r["table"]] = r["hash"]
    return ref


def save_ref(bid, rows):
    new = not REF.exists()
    with REF.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["backup_id", "table", "count", "hash"])
        for t in TABLES:
            w.writerow([bid, t, rows[t][0], rows[t][1]])


def select(rows, args):
    if args.id:
        return [r for r in rows if r["backup_id"] == args.id]
    if args.tool != "all":
        rows = [r for r in rows if r["tool"] == args.tool]
    if args.smoke:
        out, byid = [], {r["backup_id"]: r for r in rows}
        for t in ("pgdump", "pgbackrest", "mariabackup"):
            rt = [r for r in rows if r["tool"] == t]
            pick = []
            for ctype in ("bitflip", "modified_rows" if t == "pgdump" else "delete_segment"):
                c = [r for r in rt if r["corruption_type"] == ctype]
                if c:
                    pick.append(c[0])
            out += [byid[c["source_id"]] for c in pick if c["source_id"] in byid] + pick
            out += [r for r in rt if r["label"] == "clean"][:1]
        seen, uniq = set(), []
        for r in out:
            if r["backup_id"] not in seen:
                seen.add(r["backup_id"])
                uniq.append(r)
        rows = uniq
    return sorted(rows, key=lambda r: r["label"] != "clean")  # te shendoshet i pari (referenca)


def run(args):
    env = load_env()
    for c in (PG, MA):
        if dx([c, "true"]).returncode != 0:
            raise SystemExit(f"Containeri {c} nuk po punon. Hap Docker Desktop dhe ekzekuto: "
                             "cd ..\\lab && docker compose up -d. Asgje nuk u shkrua te rezultatet.")
    labels = read_csv(LABELS)
    started = {m["backup_id"]: m["started_utc"] for m in read_csv(MANIFEST)}
    rows = select(labels, args)
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["rep"], r["backup_id"], r["approach"]) for r in read_csv(RESULTS)}
    ref = load_ref()
    new = not RESULTS.exists()
    with RESULTS.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for i, r in enumerate(rows, 1):
            bid = r["backup_id"]
            if (str(args.rep), bid, "restore_compare") in done and not args.id:
                continue
            res = restore_one(r, env)
            if args.id:
                print(res)
            src = r["source_id"] or bid
            flags = []
            if res["basic_ok"] and not res["query_ok"]:
                flags.append("query_fail")
            if res["query_ok"]:
                exp = expected_counts(r["db"], started[src])
                flags += [f"count:{t}({res['rows'][t][0]}!={exp[t]})" for t in TABLES if res["rows"][t][0] != exp[t]]
                refh = ref.get(src)
                if refh is None and r["label"] == "clean":
                    save_ref(bid, res["rows"])
                    ref[bid] = {t: res["rows"][t][1] for t in TABLES}
                elif refh is None:
                    flags.append("noref")
                else:
                    flags += [f"hash:{t}" for t in TABLES if res["rows"][t][1] != refh[t]]
            reason = "; ".join(flags) if flags else res["reason"]
            base = {"rep": args.rep, "backup_id": bid, "tool": r["tool"], "label": r["label"],
                    "corruption_type": r["corruption_type"]}
            w.writerow({**base, "approach": "restore_basic", "detected": int(not res["basic_ok"]),
                        "time_s": round(res["t_restore"], 3), "reason": res["reason"] if not res["basic_ok"] else ""})
            det = not res["basic_ok"] or bool(flags)
            w.writerow({**base, "approach": "restore_compare", "detected": int(det),
                        "time_s": round(res["t_restore"] + res["t_query"], 3), "reason": reason})
            f.flush()
            print(f"  [{i}/{len(rows)}] {bid:34s} basic={'ok' if res['basic_ok'] else 'FAIL':4s} "
                  f"compare={'ALARM' if det else 'ok   '} {res['t_restore'] + res['t_query']:6.1f}s {reason[:70]}")
    summary(args.rep)


def summary(rep):
    data = [r for r in read_csv(RESULTS) if r["rep"] == str(rep)]
    for key in sorted({(r["tool"], r["approach"]) for r in data}):
        sel = [r for r in data if (r["tool"], r["approach"]) == key]
        clean = [r for r in sel if r["label"] == "clean"]
        print(f"\n[{key[0]} / {key[1]}] false positives: {sum(int(r['detected']) for r in clean)}/{len(clean)}")
        for t in sorted({r["corruption_type"] for r in sel if r["label"] == "corrupted"}):
            g = [r for r in sel if r["corruption_type"] == t]
            print(f"  {t:22s} zbuluar {sum(int(r['detected']) for r in g)}/{len(g)}")
        print(f"  koha mesatare: {sum(float(r['time_s']) for r in sel) / len(sel):.1f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rep", type=int, default=1)
    ap.add_argument("--tool", choices=["all", "pgdump", "pgbackrest", "mariabackup"], default="all")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--id")
    run(ap.parse_args())

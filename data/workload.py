"""Workload qe shkruan vazhdimisht ne DB (INSERT/UPDATE) gjate backup-it.
Cdo transaksion i commit-uar regjistrohet ne CSV me kohe; kjo na sherben per RPO dhe per te ditur cfare ka ndryshuar.

Perdorimi:  python workload.py --db pg --rate 20 --duration 600
Ndalet me Ctrl+C ose pas --duration sekondash (0 = pa limit).
"""
import argparse
import csv
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from common import COUNTRIES, STATUSES, WORDS, connect

HERE = Path(__file__).resolve().parent


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def max_id(cur, table):
    cur.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}")
    return cur.fetchone()[0]


def txt(r, n):
    return " ".join(r.choice(WORDS) for _ in range(n)) + f" {r.getrandbits(64):016x}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", choices=["pg", "maria"], required=True)
    ap.add_argument("--rate", type=float, default=20, help="transaksione ne sekonde")
    ap.add_argument("--duration", type=float, default=0, help="sekonda; 0 = deri te Ctrl+C")
    ap.add_argument("--seed", type=int, default=1818)
    args = ap.parse_args()

    r = random.Random(args.seed)
    conn = connect(args.db)
    cur = conn.cursor()
    nc, no, ni = (max_id(cur, t) for t in ("customers", "orders", "order_items"))
    conn.commit()

    log_dir = HERE / "logs"
    log_dir.mkdir(exist_ok=True)
    log_path = log_dir / f"workload_{args.db}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    f = open(log_path, "w", newline="", encoding="utf-8")
    log = csv.writer(f)
    log.writerow(["seq", "commit_time_utc", "op", "customers_max_id", "orders_max_id", "items_max_id"])

    interval = 1.0 / args.rate
    start = time.perf_counter()
    seq = 0
    print(f"Shkruaj ne {args.db}, {args.rate} txn/s. Log: {log_path}. Ctrl+C per ndalim.", flush=True)
    try:
        while args.duration == 0 or time.perf_counter() - start < args.duration:
            tick = time.perf_counter()
            x = r.random()
            if x < 0.5:  # porosi e re me 1-5 artikuj
                no += 1
                cur.execute("INSERT INTO orders (id,customer_id,status,total,created_at,note) VALUES (%s,%s,%s,%s,%s,%s)",
                            (no, r.randint(1, nc), "new", f"{r.uniform(5, 900):.2f}", utcnow(), txt(r, 5)))
                for _ in range(r.randint(1, 5)):
                    ni += 1
                    cur.execute("INSERT INTO order_items (id,order_id,sku,qty,unit_price,description) VALUES (%s,%s,%s,%s,%s,%s)",
                                (ni, no, f"SKU-{r.randint(1, 5000):05d}", r.randint(1, 9), f"{r.uniform(1, 200):.2f}", txt(r, 6)))
                op = "insert_order"
            elif x < 0.8:  # ndrysho statusin e nje porosie
                cur.execute("UPDATE orders SET status=%s WHERE id=%s", (r.choice(STATUSES), r.randint(1, no)))
                op = "update_status"
            else:  # klient i ri
                nc += 1
                cur.execute("INSERT INTO customers (id,name,email,country,created_at,notes) VALUES (%s,%s,%s,%s,%s,%s)",
                            (nc, f"{r.choice(WORDS).title()} {r.choice(WORDS).title()}", f"live{nc}@example.test",
                             r.choice(COUNTRIES), utcnow(), txt(r, 8)))
                op = "insert_customer"
            conn.commit()
            seq += 1
            log.writerow([seq, utcnow().isoformat(timespec="milliseconds"), op, nc, no, ni])
            if seq % 50 == 0:
                f.flush()
            sleep = interval - (time.perf_counter() - tick)
            if sleep > 0:
                time.sleep(sleep)
    except KeyboardInterrupt:
        pass
    finally:
        f.close()
        conn.close()
        print(f"U ndal pas {seq} transaksionesh. Log: {log_path}")


if __name__ == "__main__":
    main()

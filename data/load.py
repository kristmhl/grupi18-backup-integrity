"""Mbush PostgreSQL ose MariaDB me dataset sintetik te riprodhueshem deri te madhesia e kerkuar.

Perdorimi:  python load.py --db pg --chunks 60        (60 chunk = 60k klienta, 240k porosi, 720k artikuj)
            python load.py --db maria --chunks 60
Alternative: --target-mb 200 (ndalet kur DBMS raporton ate madhesi; rreshtat dalin ndryshe midis DBMS-ve).
"""
import argparse
import time
from pathlib import Path

from common import chunk_rows, connect

HERE = Path(__file__).resolve().parent


def run_schema(conn, db):
    sql = (HERE / ("schema_pg.sql" if db == "pg" else "schema_maria.sql")).read_text(encoding="utf-8")
    cur = conn.cursor()
    for stmt in sql.split(";"):
        if stmt.strip():
            cur.execute(stmt)
    conn.commit()


def db_size_mb(conn, db):
    cur = conn.cursor()
    if db == "pg":
        cur.execute("SELECT pg_database_size(current_database())")
    else:
        cur.execute("ANALYZE TABLE customers, orders, order_items")
        cur.fetchall()
        cur.execute("SELECT COALESCE(SUM(data_length + index_length), 0) FROM information_schema.tables "
                    "WHERE table_schema = DATABASE()")
    size = cur.fetchone()[0]
    conn.commit()
    return float(size) / 1_000_000


def load_chunk_pg(conn, rows):
    customers, orders, items = rows
    cur = conn.cursor()
    for table, cols, data in (
        ("customers", "id,name,email,country,created_at,notes", customers),
        ("orders", "id,customer_id,status,total,created_at,note", orders),
        ("order_items", "id,order_id,sku,qty,unit_price,description", items),
    ):
        with cur.copy(f"COPY {table} ({cols}) FROM STDIN") as cp:
            for row in data:
                cp.write_row(row)


def load_chunk_maria(conn, rows):
    customers, orders, items = rows
    cur = conn.cursor()
    cur.executemany("INSERT INTO customers (id,name,email,country,created_at,notes) VALUES (%s,%s,%s,%s,%s,%s)", customers)
    cur.executemany("INSERT INTO orders (id,customer_id,status,total,created_at,note) VALUES (%s,%s,%s,%s,%s,%s)", orders)
    cur.executemany("INSERT INTO order_items (id,order_id,sku,qty,unit_price,description) VALUES (%s,%s,%s,%s,%s,%s)", items)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", choices=["pg", "maria"], required=True)
    ap.add_argument("--target-mb", type=float, default=200)
    ap.add_argument("--chunks", type=int, default=0, help="numer fiks chunk-esh (ka perparesi mbi --target-mb)")
    ap.add_argument("--no-reset", action="store_true", help="mos e fshi skemen para ngarkimit")
    args = ap.parse_args()

    conn = connect(args.db)
    if not args.no_reset:
        run_schema(conn, args.db)
    loader = load_chunk_pg if args.db == "pg" else load_chunk_maria

    t0, k = time.time(), 0
    while True:
        loader(conn, chunk_rows(k))
        conn.commit()
        k += 1
        size = db_size_mb(conn, args.db)
        print(f"chunk {k}: {size:.1f} MB ({time.time() - t0:.0f}s)", flush=True)
        if (args.chunks and k >= args.chunks) or (not args.chunks and size >= args.target_mb):
            break

    cur = conn.cursor()
    for t in ("customers", "orders", "order_items"):
        cur.execute(f"SELECT COUNT(*) FROM {t}")
        print(t, cur.fetchone()[0])
    print(f"U mbarua: {k} chunk-e, {size:.1f} MB, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()

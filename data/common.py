"""Funksione te perbashketa: kredencialet nga lab/.env, lidhja me DB, gjeneruesit deterministe te rreshtave."""
import random
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = 18  # i fiksuar: dataseti eshte i riprodhueshem

CUSTOMERS_PER_CHUNK = 1000
ORDERS_PER_CHUNK = 4000
ITEMS_PER_ORDER = 3
ITEMS_PER_CHUNK = ORDERS_PER_CHUNK * ITEMS_PER_ORDER

WORDS = ("alpha beta gamma delta sigma omega river stone cloud ember north south east west "
         "copper silver amber violet cedar maple harbor valley summit meadow canyon island "
         "falcon otter lynx heron badger willow juniper granite quartz marble").split()
STATUSES = ["new", "paid", "shipped", "delivered", "cancelled"]
COUNTRIES = ["AL", "XK", "DE", "IT", "FR", "ES", "GR", "AT", "HU", "NL", "SE", "PL"]
EPOCH = datetime(2024, 1, 1)


def load_env():
    env = {}
    for line in (ROOT / "lab" / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def connect(db):
    env = load_env()
    if db == "pg":
        import psycopg
        return psycopg.connect(host="127.0.0.1", port=int(env["PG_PORT"]), user=env["PG_USER"],
                               password=env["PG_PASSWORD"], dbname=env["PG_DB"])
    import pymysql
    return pymysql.connect(host="127.0.0.1", port=int(env["MARIA_PORT"]), user=env["MARIA_USER"],
                           password=env["MARIA_PASSWORD"], database=env["MARIA_DB"], charset="utf8mb4")


def _rng(kind, i):
    return random.Random(f"{SEED}:{kind}:{i}")


def _text(r, lo, hi):
    return " ".join(r.choice(WORDS) for _ in range(r.randint(lo, hi))) + " " + f"{r.getrandbits(128):032x}"


def customer_row(cid):
    r = _rng("c", cid)
    name = f"{r.choice(WORDS).title()} {r.choice(WORDS).title()}"
    return (cid, name, f"user{cid}@example.test", r.choice(COUNTRIES),
            EPOCH + timedelta(seconds=r.randint(0, 60_000_000)), _text(r, 6, 14))


def order_row(oid, max_customer_id):
    r = _rng("o", oid)
    return (oid, r.randint(1, max_customer_id), r.choice(STATUSES),
            f"{r.uniform(5, 900):.2f}", EPOCH + timedelta(seconds=r.randint(0, 60_000_000)), _text(r, 3, 8))


def item_row(iid, oid):
    r = _rng("i", iid)
    return (iid, oid, f"SKU-{r.randint(1, 5000):05d}", r.randint(1, 9),
            f"{r.uniform(1, 200):.2f}", _text(r, 4, 10))


def chunk_rows(k):
    """Rreshtat e chunk-ut k (k=0,1,...) per te tre tabelat."""
    c0, o0 = k * CUSTOMERS_PER_CHUNK, k * ORDERS_PER_CHUNK
    max_c = (k + 1) * CUSTOMERS_PER_CHUNK
    customers = [customer_row(c0 + j + 1) for j in range(CUSTOMERS_PER_CHUNK)]
    orders = [order_row(o0 + j + 1, max_c) for j in range(ORDERS_PER_CHUNK)]
    items = [item_row(k * ITEMS_PER_CHUNK + j + 1, o0 + j // ITEMS_PER_ORDER + 1)
             for j in range(ITEMS_PER_CHUNK)]
    return customers, orders, items

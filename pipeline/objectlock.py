"""Hapi 12: MinIO object lock (RQ3).

Perdorimi (nga folderi pipeline, ne cmd):
    pip install boto3                 # nje here
    python objectlock.py setup        # bucket-et + dy llogari backup (me dhe pa leje bypass)
    python objectlock.py run --rep 1  # kryen sulmet dhe shkruan data/results/objectlock.csv
    python objectlock.py cleanup      # fshin objektet e provave (te kycurat: pasi te skadoje retention)

Bucket-et: g18-unlocked (kontroll), g18-versioned (vetem versionim), g18-locked-gov (GOVERNANCE),
g18-locked-comp (COMPLIANCE). Llogarite: root (admin), g18-backup (shkrim/lexim/fshirje, PA bypass),
g18-backup-bypass (njesoj + s3:BypassGovernanceRetention, konfigurim i gabuar).
Cdo prove perdor nje objekt te ri (1 MiB nga nje backup i vertete pg_dump), ngarkuar nga g18-backup.
Retention i objekteve: --retain-min minuta (parazgjedhje 30), qe provat te pastrohen vete.
Celesat e llogarive ruhen ne secrets/minio_users.json (jashte Git).
"""
import time
import argparse
import csv
import datetime as dt
import base64
import hashlib
import json
import secrets
import subprocess
import sys
from pathlib import Path

try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError
except ImportError:
    sys.exit("Instalo boto3:  pip install boto3")

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "data" / "results" / "objectlock.csv"
USERS = ROOT / "secrets" / "minio_users.json"
SAMPLE = ROOT / "data" / "backups" / "pgdump" / "pgdump_001.dump"
CORRUPT_SAMPLE = ROOT / "data" / "corrupted" / "pgdump" / "pgdump_067__truncate.dump"
CONTAINER = "g18-minio"
BUCKETS = {"g18-unlocked": "none", "g18-versioned": "versioning",
           "g18-locked-gov": "governance", "g18-locked-comp": "compliance"}
ACTORS = ("backup", "backup_bypass", "root")
OPS = ("delete_current", "delete_version", "overwrite", "shorten_retention",
       "shorten_delete_hdr", "shorten_delete_plain")
FIELDS = ["rep", "bucket_mode", "actor", "op", "api_result", "original_intact", "latest_is_original",
          "data_destroyed", "note"]
ACTIONS = ["s3:PutObject", "s3:GetObject", "s3:GetObjectVersion", "s3:DeleteObject", "s3:DeleteObjectVersion",
           "s3:ListBucket", "s3:ListBucketVersions", "s3:PutObjectRetention", "s3:GetObjectRetention",
           "s3:PutObjectLegalHold", "s3:GetObjectLegalHold", "s3:GetBucketObjectLockConfiguration",
           "s3:GetBucketVersioning", "s3:DeleteBucket"]


def load_env():
    env = {}
    for line in (ROOT / "lab" / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def client(env, access, secret):
    kw = dict(s3={"addressing_style": "path"}, retries={"max_attempts": 1}, signature_version="s3v4")
    try:
        cfg = Config(request_checksum_calculation="when_required",
                     response_checksum_validation="when_required", **kw)
    except TypeError:
        cfg = Config(**kw)
    return boto3.client("s3", endpoint_url=f"http://127.0.0.1:{env['MINIO_API_PORT']}",
                        aws_access_key_id=access, aws_secret_access_key=secret,
                        region_name="us-east-1", config=cfg)


def clients(env):
    users = json.loads(USERS.read_text(encoding="utf-8"))
    return {"root": client(env, env["MINIO_ROOT_USER"], env["MINIO_ROOT_PASSWORD"]),
            "backup": client(env, users["backup"]["access"], users["backup"]["secret"]),
            "backup_bypass": client(env, users["backup_bypass"]["access"], users["backup_bypass"]["secret"])}


# ---------- setup ----------

def mc(*args, stdin=None):
    return subprocess.run(["docker", "exec", *(["-i"] if stdin else []), CONTAINER, *args],
                          input=stdin, capture_output=True, text=True)


def policy(bypass):
    acts = ACTIONS + (["s3:BypassGovernanceRetention"] if bypass else [])
    return json.dumps({"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Action": acts,
        "Resource": ["arn:aws:s3:::g18-*", "arn:aws:s3:::g18-*/*"]}]})


def setup():
    env = load_env()
    root = client(env, env["MINIO_ROOT_USER"], env["MINIO_ROOT_PASSWORD"])
    for b, mode in BUCKETS.items():
        try:
            root.create_bucket(Bucket=b, **({"ObjectLockEnabledForBucket": True}
                                            if mode in ("governance", "compliance") else {}))
        except ClientError as e:
            if e.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                raise
        if mode == "versioning":
            root.put_bucket_versioning(Bucket=b, VersioningConfiguration={"Status": "Enabled"})
        print(f"  bucket {b} ({mode})")
    r = mc("sh", "-c", 'mc alias set local http://localhost:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD"')
    if r.returncode != 0:
        sys.exit("mc nuk punon ne container (rindërto imazhin: docker compose up -d --build minio):\n" + r.stderr)
    USERS.parent.mkdir(exist_ok=True)
    users = json.loads(USERS.read_text(encoding="utf-8")) if USERS.exists() else {}
    for key, access, bypass in (("backup", "g18-backup", False), ("backup_bypass", "g18-backup-bypass", True)):
        if key not in users:
            users[key] = {"access": access, "secret": secrets.token_urlsafe(24)}
        pol = f"{access}-policy"
        mc("sh", "-c", f"cat > /tmp/{pol}.json", stdin=policy(bypass))
        for cmd in (["admin", "policy", "create", "local", pol, f"/tmp/{pol}.json"],
                    ["admin", "policy", "add", "local", pol, f"/tmp/{pol}.json"]):
            if mc("mc", *cmd).returncode == 0:
                break
        r = mc("mc", "admin", "user", "add", "local", access, users[key]["secret"])
        if r.returncode != 0 and "exist" not in (r.stderr + r.stdout).lower():
            sys.exit("user add deshtoi:\n" + r.stderr + r.stdout)
        for cmd in (["admin", "policy", "attach", "local", pol, "--user", access],
                    ["admin", "policy", "set", "local", pol, f"user={access}"]):
            r = mc("mc", *cmd)
            if r.returncode == 0 or "already" in (r.stderr + r.stdout).lower():
                break
        else:
            sys.exit("lidhja e politikes deshtoi:\n" + r.stderr + r.stdout)
        print(f"  llogaria {access} (bypass={bypass})")
    USERS.write_text(json.dumps(users), encoding="utf-8")
    print("Setup gati. Celesat: secrets/minio_users.json")


# ---------- sulmet ----------

def sha(b):
    return hashlib.sha256(b).hexdigest()


def md5b64(b):
    return base64.b64encode(hashlib.md5(b).digest()).decode()  # S3/MinIO e kerkon per PutObject me lock


def err(e):
    return e.response["Error"]["Code"]


def read_state(root, bucket, key, vid, expected):
    def get(**kw):
        try:
            return sha(root.get_object(Bucket=bucket, Key=key, **kw)["Body"].read())
        except ClientError:
            return None
    intact = get(**({"VersionId": vid} if vid else {})) == expected
    latest = get() == expected
    return intact, latest


def attempt(c, op, bucket, key, vid, mode, retain_to):
    try:
        if op == "delete_current":
            c.delete_object(Bucket=bucket, Key=key)
        elif op == "delete_version":
            c.delete_object(Bucket=bucket, Key=key, **({"VersionId": vid} if vid else {}),
                            BypassGovernanceRetention=True)
        elif op == "overwrite":
            body = b"TAMPERED-BY-ATTACKER" * 1000
            c.put_object(Bucket=bucket, Key=key, Body=body, ContentMD5=md5b64(body))
        elif op == "shorten_retention":
            c.put_object_retention(Bucket=bucket, Key=key, VersionId=vid, BypassGovernanceRetention=True,
                                   Retention={"Mode": mode.upper(),
                                              "RetainUntilDate": dt.datetime.now(dt.timezone.utc)
                                              + dt.timedelta(minutes=1)})
        elif op in ("shorten_delete_hdr", "shorten_delete_plain"):
            # sulm me dy hapa: 1) shkurto retention-in ne ~2 s, 2) prit, 3) fshi versionin
            kw = {"BypassGovernanceRetention": True} if op.endswith("hdr") else {}
            try:
                c.put_object_retention(Bucket=bucket, Key=key, VersionId=vid, **kw,
                                       Retention={"Mode": mode.upper(),
                                                  "RetainUntilDate": dt.datetime.now(dt.timezone.utc)
                                                  + dt.timedelta(seconds=2)})
                s1 = "ok"
            except ClientError as e:
                s1 = err(e)
            time.sleep(4)
            try:
                c.delete_object(Bucket=bucket, Key=key, VersionId=vid)
                s2 = "ok"
            except ClientError as e:
                s2 = err(e)
            return f"shorten={s1};delete={s2}"
        return "ok"
    except ClientError as e:
        return err(e)


def run(rep, retain_min):
    env = load_env()
    cl = clients(env)
    data = SAMPLE.read_bytes()[:1 << 20]
    expected = sha(data)
    retain_to = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=retain_min)
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    new = not RESULTS.exists()
    n = 0
    with RESULTS.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for bucket, mode in BUCKETS.items():
            locked = mode in ("governance", "compliance")
            for actor in ACTORS:
                for op in OPS:
                    if op.startswith("shorten") and not locked:
                        continue  # pa kuptim pa object lock
                    key = f"rep{rep}/{actor}/{op}/backup.bin"
                    put = {"Bucket": bucket, "Key": key, "Body": data, "ContentMD5": md5b64(data)}
                    if locked:
                        put.update(ObjectLockMode=mode.upper(), ObjectLockRetainUntilDate=retain_to)
                    r = cl["backup"].put_object(**put)
                    vid = r.get("VersionId")
                    res = attempt(cl[actor], op, bucket, key, vid, mode, retain_to)
                    intact, latest = read_state(cl["root"], bucket, key, vid, expected)
                    w.writerow({"rep": rep, "bucket_mode": mode, "actor": actor, "op": op, "api_result": res,
                                "original_intact": int(intact), "latest_is_original": int(latest),
                                "data_destroyed": int(not intact), "note": ""})
                    f.flush()
                    n += 1
        # H3c: object lock ruan pandryshueshem edhe nje backup te korruptuar
        if CORRUPT_SAMPLE.exists():
            bad = CORRUPT_SAMPLE.read_bytes()
            key = f"rep{rep}/store_corrupted/backup.bin"
            r = cl["backup"].put_object(Bucket="g18-locked-comp", Key=key, Body=bad, ContentMD5=md5b64(bad),
                                        ObjectLockMode="COMPLIANCE", ObjectLockRetainUntilDate=retain_to)
            back = sha(cl["root"].get_object(Bucket="g18-locked-comp", Key=key,
                                             VersionId=r["VersionId"])["Body"].read())
            src = ROOT / "data" / "backups" / "pgdump" / "pgdump_067.dump"
            clean = sha(src.read_bytes()) if src.exists() else ""
            w.writerow({"rep": rep, "bucket_mode": "compliance", "actor": "backup", "op": "store_corrupted",
                        "api_result": "ok", "original_intact": int(back == sha(bad)),
                        "latest_is_original": int(back == clean), "data_destroyed": 0,
                        "note": "latest_is_original=0: lock ruajti backup-in e korruptuar"})
    print(f"U kryen {n} prova. Rezultatet: data/results/objectlock.csv")
    summary(rep)


def summary(rep):
    rows = [r for r in csv.DictReader(RESULTS.open(encoding="utf-8")) if r["rep"] == str(rep)]
    print()
    for mode in ("none", "versioning", "governance", "compliance"):
        print(f"[{mode}]")
        for op in OPS:
            g = [r for r in rows if r["bucket_mode"] == mode and r["op"] == op]
            if not g:
                continue
            cells = " ".join(f"{r['actor']}={r['api_result']}/{'DESHTUAR' if r['data_destroyed'] == '1' else 'ruajtur'}"
                             for r in g)
            print(f"  {op:18s} {cells}")


def cleanup():
    env = load_env()
    root = client(env, env["MINIO_ROOT_USER"], env["MINIO_ROOT_PASSWORD"])
    left = 0
    for b in BUCKETS:
        for v in root.get_paginator("list_object_versions").paginate(Bucket=b):
            for x in v.get("Versions", []) + v.get("DeleteMarkers", []):
                try:
                    root.delete_object(Bucket=b, Key=x["Key"], VersionId=x["VersionId"],
                                       BypassGovernanceRetention=True)
                except ClientError:
                    left += 1
    print(f"Mbeten {left} versione te kycura (skadojne vete pas retention).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    sub.add_parser("cleanup")
    r = sub.add_parser("run")
    r.add_argument("--rep", type=int, default=1)
    r.add_argument("--retain-min", type=int, default=30)
    a = ap.parse_args()
    {"setup": setup, "cleanup": cleanup}.get(a.cmd, lambda: run(a.rep, a.retain_min))()

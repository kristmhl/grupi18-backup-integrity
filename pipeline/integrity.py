"""Hapi 9: verifikimi me SHA-256 dhe SHA-256 + nenshkrim GPG.

Perdorimi (nga folderi pipeline, ne cmd):
    python integrity.py keygen          # nje here: krijon celesin GPG test
    python integrity.py build           # manifest SHA256SUMS + nenshkrim per cdo backup te shendoshe
    python integrity.py verify --rep 1  # verifikon te gjitha backup-et, shkruan data/results/verify_hash.csv

Dy qasje, matur nga nje kalim:
  sha256      : rillogarit hash-et dhe i krahason me SHA256SUMS (manifest pa nenshkrim)
  sha256_gpg  : sha256 + kontroll i nenshkrimit GPG te manifestit
Referenca eshte manifesti i krijuar kur backup-i ishte ende i shendoshe. Per llojin
tampered_consistent, sulmuesi e ka zevendesuar manifestin me hash-et e skedarit te tij
(nenshkrimi mbetet ai i vjetri), pra vetem nenshkrimi mund ta kape.
Celesi privat qendron jashte repo-s: ~/.g18-gnupg (ose G18_GNUPG).
"""
import argparse
import csv
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "data" / "labels.csv"
INTEG = ROOT / "data" / "integrity"
RESULTS = ROOT / "data" / "results" / "verify_hash.csv"
GNUPG = Path(os.environ.get("G18_GNUPG", Path.home() / ".g18-gnupg"))
UID = "g18-backup-signer <g18-signer@example.invalid>"
SUMS, SIG = "SHA256SUMS", "SHA256SUMS.sig"
FIELDS = ["rep", "backup_id", "tool", "approach", "label", "corruption_type", "detected", "time_s", "reason"]


def gpg_exe():
    for c in (shutil.which("gpg"), r"C:\Program Files\Git\usr\bin\gpg.exe",
              r"C:\Program Files (x86)\GnuPG\bin\gpg.exe"):
        if c and Path(c).exists():
            return c
    sys.exit("gpg nuk u gjet. Instalo Gpg4win ose perdor gpg nga Git (C:\\Program Files\\Git\\usr\\bin).")


GPG = None


def gpg(args, cwd=None):
    global GPG
    GPG = GPG or gpg_exe()
    home = GNUPG.as_posix()
    if "\\git\\usr\\" in GPG.lower() and len(home) > 2 and home[1] == ":":
        home = "/" + home[0].lower() + home[2:]  # gpg i Git (msys) kerkon /c/Users/...
    return subprocess.run([GPG, "--homedir", home, "--batch", "--yes", *args],
                          cwd=cwd, capture_output=True, text=True)


def read_labels():
    with LABELS.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def files_of(root):
    if root.is_file():
        return {root.name: root}
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*")) if p.is_file()}


def manifest_bytes(root):
    lines = [f"{sha256(p)}  {name}" for name, p in sorted(files_of(root).items())]
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse_manifest(path):
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        h, name = line.split("  ", 1)
        out[name] = h
    return out


def keygen():
    GNUPG.mkdir(parents=True, exist_ok=True)
    if gpg(["--list-keys", "--with-colons", UID]).returncode == 0:
        print("Celesi ekziston.")
    else:
        r = gpg(["--pinentry-mode", "loopback", "--passphrase", "",
                 "--quick-generate-key", UID, "ed25519", "sign", "never"])
        if r.returncode != 0:
            sys.exit("keygen deshtoi:\n" + r.stderr)
        print("Celesi u krijua.")
    pub = gpg(["--armor", "--export", UID]).stdout
    (ROOT / "pipeline" / "signer_public.asc").write_text(pub, encoding="utf-8")
    print(f"Celesi publik: pipeline/signer_public.asc. Celesi privat: {GNUPG}")


def build():
    rows = read_labels()
    byid = {r["backup_id"]: r for r in rows}
    clean = [r for r in rows if r["label"] == "clean"]
    for i, r in enumerate(clean, 1):
        d = INTEG / r["backup_id"]
        if (d / SIG).exists():
            continue
        d.mkdir(parents=True, exist_ok=True)
        (d / SUMS).write_bytes(manifest_bytes(ROOT / r["path"]))
        s = gpg(["--pinentry-mode", "loopback", "--passphrase", "", "--yes",
                 "--detach-sign", "--output", SIG, SUMS], cwd=d)
        if s.returncode != 0:
            sys.exit("nenshkrimi deshtoi:\n" + s.stderr)
        if i % 10 == 0 or i == len(clean):
            print(f"  manifest + nenshkrim: {i}/{len(clean)}")
    # sulmuesi: ndryshon backup-in dhe zevendeson manifestin; nenshkrimi mbetet i vjetri
    for r in rows:
        if r["corruption_type"] != "tampered_consistent":
            continue
        d = INTEG / r["backup_id"]
        if (d / SUMS).exists():
            continue
        d.mkdir(parents=True, exist_ok=True)
        (d / SUMS).write_bytes(manifest_bytes(ROOT / r["path"]))
        shutil.copyfile(INTEG / r["source_id"] / SIG, d / SIG)
        print(f"  manifest i falsifikuar: {r['backup_id']}")
    print("Build gati.")


def check_hashes(root, manifest):
    actual = files_of(root)
    if set(actual) != set(manifest):
        miss, extra = set(manifest) - set(actual), set(actual) - set(manifest)
        return False, f"skedare te ndryshme (mungojne {len(miss)}, shtese {len(extra)})"
    for name, p in actual.items():
        if sha256(p) != manifest[name]:
            return False, f"hash i ndryshem: {name}"
    return True, ""


def ref_dir(r):
    own = INTEG / r["backup_id"]
    return own if (own / SUMS).exists() else INTEG / r["source_id"]


def verify(rep):
    rows = read_labels()
    out = []
    for i, r in enumerate(rows, 1):
        d = ref_dir(r)
        t0 = time.perf_counter()
        ok, why = check_hashes(ROOT / r["path"], parse_manifest(d / SUMS))
        t1 = time.perf_counter()
        sig_ok = gpg(["--verify", SIG, SUMS], cwd=d).returncode == 0
        t2 = time.perf_counter()
        base = {"rep": rep, "backup_id": r["backup_id"], "tool": r["tool"],
                "label": r["label"], "corruption_type": r["corruption_type"]}
        out.append({**base, "approach": "sha256", "detected": int(not ok),
                    "time_s": round(t1 - t0, 4), "reason": why})
        out.append({**base, "approach": "sha256_gpg", "detected": int(not ok or not sig_ok),
                    "time_s": round(t2 - t0, 4),
                    "reason": why or ("" if sig_ok else "nenshkrim i pavlefshem")})
        if i % 20 == 0 or i == len(rows):
            print(f"  verifikuar {i}/{len(rows)}")
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    new = not RESULTS.exists()
    with RESULTS.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(out)
    summary(out)


def summary(out):
    for ap in ("sha256", "sha256_gpg"):
        sel = [o for o in out if o["approach"] == ap]
        clean = [o for o in sel if o["label"] == "clean"]
        fp = sum(o["detected"] for o in clean)
        print(f"\n[{ap}] false positives: {fp}/{len(clean)}")
        types = sorted({o["corruption_type"] for o in sel if o["label"] == "corrupted"})
        for t in types:
            g = [o for o in sel if o["corruption_type"] == t]
            print(f"  {t:22s} zbuluar {sum(o['detected'] for o in g)}/{len(g)}")
        mean = sum(o["time_s"] for o in sel) / len(sel)
        print(f"  koha mesatare per backup: {mean:.2f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen")
    sub.add_parser("build")
    v = sub.add_parser("verify")
    v.add_argument("--rep", type=int, default=1)
    a = ap.parse_args()
    {"keygen": keygen, "build": build}.get(a.cmd, lambda: verify(a.rep))()

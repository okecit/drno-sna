"""Indikator anonimitas akun: variabel yang DIUJI, bukan penanda penyebar radikal.

Dihitung di memori saat crawling dari profil yang dikirim platform. Nama, nama pengguna, dan foto TIDAK disimpan;
yang disimpan hanya kelas turunan, kode tanda, dan bulan pembuatan akun (dibulatkan agar sulit dipakai
mengidentifikasi akun).

Tanda (signals):
  foto_bawaan          foto profil bawaan platform
  nama_pengguna_acak   nama pengguna berpola acak/otomatis (deret angka panjang, porsi angka tinggi, tanpa huruf vokal)
  tanpa_nama_tampilan  nama tampilan kosong atau tanpa huruf (mis. hanya emoji/angka)
  terverifikasi        akun berlencana verifikasi (tanda kebalikan)
  akun_baru            umur akun < 90 hari saat unggahan (dicatat terpisah dari kelas)

Kelas (anon_class):
  terverifikasi    lencana verifikasi
  anonim           >= 2 dari 3 tanda penyamaran
  tersamar         1 tanda penyamaran
  tidak_ada_tanda  0 tanda, dengan minimal 2 dari 3 ciri terukur (BUKAN bukti identitas asli)
  tidak_diketahui  ciri terukur < 2 (mis. komentator Facebook, YouTube tanpa pengayaan)

Batas: tanda bersifat heuristik dan beda per platform; validasi dengan sampel manual (`sample` + `agreement`).
"""
from __future__ import annotations

import csv
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

CLASSES = ["terverifikasi", "anonim", "tersamar", "tidak_ada_tanda", "tidak_diketahui"]
HIDING = ("foto_bawaan", "nama_pengguna_acak", "tanpa_nama_tampilan")
NEW_ACCOUNT_DAYS = 90
_DIGITS_TAIL = re.compile(r"\d{4,}$")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").lower())


def random_handle(handle: str) -> bool:
    h = (handle or "").lstrip("@")
    if len(h) < 3:
        return False
    digits = sum(c.isdigit() for c in h)
    letters = re.sub(r"[^a-z]", "", h.lower())
    no_vowel_run = re.search(r"[bcdfghjklmnpqrstvwxz]{6,}", letters) is not None
    return bool(_DIGITS_TAIL.search(h)) or digits / len(h) >= 0.4 or no_vowel_run


def no_display_name(name: str | None, handle: str | None) -> bool:
    if name is None:
        return False
    # Nama tampilan sama dengan nama pengguna TIDAK dihitung: pola itu umum pada akun beridentitas jelas
    return not _LETTER.search(name)


def _parse(ts) -> datetime | None:
    if not ts:
        return None
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts / (1000 if ts > 1e11 else 1), tz=timezone.utc)
    s = str(ts)
    for f in (None, "%a %b %d %H:%M:%S %z %Y"):  # ISO, atau format lama X "Wed Oct 10 20:19:24 +0000 2018"
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00")) if f is None else datetime.strptime(s, f)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def assess(profile: dict, observed_at=None) -> dict:
    """profile: {handle, name, verified, default_photo, created_at}; nilai None = tidak diketahui.
    Mengembalikan HANYA nilai turunan: anon_class, anon_signals, account_created_month, akun_baru."""
    sig, measured = [], 0
    if profile.get("default_photo") is not None:
        measured += 1
        if profile["default_photo"]:
            sig.append("foto_bawaan")
    if profile.get("handle"):
        measured += 1
        if random_handle(profile["handle"]):
            sig.append("nama_pengguna_acak")
    if profile.get("name") is not None:
        measured += 1
        if no_display_name(profile["name"], profile.get("handle")):
            sig.append("tanpa_nama_tampilan")
    created, obs = _parse(profile.get("created_at")), _parse(observed_at) or datetime.now(timezone.utc)
    new = None
    if created:
        new = (obs - created).days < NEW_ACCOUNT_DAYS
        if new:
            sig.append("akun_baru")
    if profile.get("verified"):
        sig.append("terverifikasi")
        cls = "terverifikasi"
    elif measured < 2:
        cls = "tidak_diketahui"
    else:
        k = sum(s in HIDING for s in sig)
        cls = "anonim" if k >= 2 else "tersamar" if k == 1 else "tidak_ada_tanda"
    return {"anon_class": cls, "anon_signals": sig, "account_created_month": created.strftime("%Y-%m-01") if created else None,
            "akun_baru": new}


# ---------------- analisis agregat ----------------
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p, d = k / n, 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (max(0.0, c - h), min(1.0, c + h))


def _skip(a: str) -> bool:
    return a.endswith(("_hashtag_media", "unknown_commenter")) or a.startswith(("media:", "page:"))


def summary(all_posts: list[dict], on_topic_posts: list[dict], traits: dict, triggers: set) -> list[dict]:
    """Baris per (platform|semua, kelas): akun & unggahan di topik vs di luar topik (pembanding),
    unggahan pemicu, unggahan bersikap "menolak" (penolakan kekerasan, kontra-narasi), akun baru. Hanya agregat; tanpa ID akun."""
    cls = lambda a: (traits.get(a) or {}).get("anon_class") or "tidak_diketahui"
    on_ids = {p["post_id"] for p in on_topic_posts}
    rows = []
    for plat in ["semua", *sorted({p["platform"] for p in all_posts})]:
        P = [p for p in all_posts if (plat == "semua" or p["platform"] == plat) and not _skip(p["author_id_pseudonym"])]
        T = [p for p in on_topic_posts if (plat == "semua" or p["platform"] == plat) and not _skip(p["author_id_pseudonym"])]
        acc_on = {p["author_id_pseudonym"] for p in T}
        acc_off = {p["author_id_pseudonym"] for p in P if p["post_id"] not in on_ids} - acc_on
        for c in CLASSES:
            tp = [p for p in T if cls(p["author_id_pseudonym"]) == c]
            a_on = [a for a in acc_on if cls(a) == c]
            rows.append({"platform": plat, "kelas": c, "akun_topik": len(a_on), "akun_luar_topik": sum(1 for a in acc_off if cls(a) == c),
                         "unggahan_topik": len(tp), "unggahan_pemicu": sum(1 for p in tp if set(p.get("keyword_matched") or []) & triggers),
                         "unggahan_menolak": sum(1 for p in tp if p.get("stance") == "menolak"),
                         "akun_baru": sum(1 for a in a_on if (traits.get(a) or {}).get("akun_baru"))})
        if not P:
            rows = [r for r in rows if r["platform"] != plat]
    return rows


def network(metrics: dict, traits: dict) -> list[dict]:
    """Posisi jaringan per kelas: median degree/betweenness dan porsi akun di 10% betweenness teratas (agregat)."""
    nodes = [n for n in metrics if not _skip(n)]
    if not nodes:
        return []
    cut = sorted((metrics[n]["betweenness"] for n in nodes), reverse=True)[max(0, len(nodes) // 10 - 1)]
    by = defaultdict(list)
    for n in nodes:
        by[(traits.get(n) or {}).get("anon_class") or "tidak_diketahui"].append(metrics[n])
    med = lambda v: sorted(v)[len(v) // 2] if v else 0
    return [{"kelas": c, "akun": len(by[c]), "median_degree": med([m["degree"] for m in by[c]]),
             "median_betweenness": round(med([m["betweenness"] for m in by[c]]), 6),
             "di_10persen_teratas": sum(1 for m in by[c] if m["betweenness"] >= cut and m["betweenness"] > 0)} for c in CLASSES if by[c]]


def validation_sample(posts: list[dict], traits: dict, per_class: int = 30, seed: int = 11) -> list[dict]:
    """Sampel acak per kelas untuk dinilai peneliti (buka URL, lihat profil, isi `penilaian_peneliti`).
    BERKAS INI PRIVAT (memuat URL unggahan individu): tidak pernah dipublikasikan ke dashboard."""
    rnd, first = random.Random(seed), {}
    for p in posts:
        a = p["author_id_pseudonym"]
        if a in traits and p.get("url") and not _skip(a):
            first.setdefault(a, p)
    by = defaultdict(list)
    for a, p in sorted(first.items()):
        by[traits[a]["anon_class"]].append((a, p))
    out = []
    for c in CLASSES:
        for a, p in rnd.sample(by[c], min(per_class, len(by[c]))):
            out.append({"author": a, "platform": p["platform"], "url": p["url"], "kelas_otomatis": c,
                        "tanda": "|".join(traits[a].get("anon_signals") or []), "penilaian_peneliti": ""})
    return out


def agreement(rows: list[dict]) -> dict:
    """Akurasi dan Cohen's kappa antara kelas otomatis dan penilaian peneliti (baris yang sudah dinilai)."""
    r = [(x["kelas_otomatis"], x["penilaian_peneliti"].strip()) for x in rows if x.get("penilaian_peneliti", "").strip()]
    n = len(r)
    if not n:
        return {"dinilai": 0}
    po = sum(a == b for a, b in r) / n
    ca, cb = Counter(a for a, _ in r), Counter(b for _, b in r)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    return {"dinilai": n, "akurasi": round(po, 3), "kappa": round((po - pe) / (1 - pe), 3) if pe < 1 else None,
            "per_kelas": {k: round(sum(1 for a, b in r if a == k and b == k) / ca[k], 3) for k in ca}}


def main(argv=None) -> int:
    a = argv if argv is not None else sys.argv[1:]
    if len(a) == 2 and a[0] == "agreement":
        with open(a[1], encoding="utf-8-sig", newline="") as f:
            print(agreement(list(csv.DictReader(f))))
        return 0
    print("python -m drno.anonymity agreement <anon_validation.csv yang sudah diisi kolom penilaian_peneliti>")
    return 2


if __name__ == "__main__":
    sys.exit(main())

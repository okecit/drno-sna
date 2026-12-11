"""Ego-Network Intelligence: perhitungan untuk tab Ego-network (hanya pustaka standar Python).

Sub-tab dashboard:
- Individu        : satu informan (ego_alters.csv, ego_ties.csv, ego_altertie.csv) - dihitung di browser.
- Kelompok        : metrik jaringan pribadi per informan x periode (egog_*.csv -> ego_group_metrics.csv).
- Pola jaringan   : aturan pola pra-registrasi (ego_pola.json, dikunci SHA-256) dievaluasi per informan.
- Komunitas DRNO  : KHUSUS LOKAL. Pencocokan alter ke komunitas DRNO (ego_kom_*.csv) diringkas per komunitas
                    dengan aturan tautan dominan. Tabel kunci alter->akun TIDAK PERNAH dibaca modul ini.

Berkas masukan (folder ego):
  ego_alters.csv, ego_ties.csv, ego_altertie.csv                 (individu; format lama tetap berlaku)
  egog_informan.csv  informan,gelombang,persetujuan,penghantar,keyakinan
                     penghantar: ya|tidak|tidak tahu ; keyakinan: rendah|sedang|tinggi
  egog_ties.csv      informan,alter,relasi,periode,medium,platform,frekuensi,kedekatan,kepercayaan,sepaham,status
  egog_altertie.csv  informan,periode,a,b
  ego_pola.json      {"prereg_date","sha256","patterns":[{"id","judul","deskripsi","aturan","pembanding"}]}
  ego_kom_cocok.csv  informan,alter,ditemukan,komunitas,keyakinan_cocok      (lokal saja)
  ego_kom_sinyal.csv komunitas,sinyal                                         (lokal saja)

Definisi (lihat juga bagian "Dari konsep teori ke indikator" di dashboard):
  kekuatan ikatan = rerata (frekuensi, kedekatan, kepercayaan), skala 1-5
  density         = ikatan antar-alter / (n(n-1)/2)
  indeks E-I      = (E - I) / n ; I = alter sepaham, E = tidak sepaham (Krackhardt & Stern, 1988)
  ego betweenness = jumlah 1/(jalur dua langkah) atas pasangan alter yang tidak terhubung (Everett & Borgatti, 2005)
  pct_daring      = % alter berhubungan daring (Daring atau Daring + luring)

  python -m drno.ego synth --out deploy/ego-sample     # bangkitkan data BUATAN (deterministik)
  python -m drno.ego build --in ego-data --out tmp      # hitung berkas turunan untuk dashboard
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path

PERIODS = ["T1", "T2", "T3"]
METRICS = ["alter", "density", "kekuatan", "ei", "betw", "pct_luring", "pct_daring_saja", "pct_campuran", "pct_daring", "pct_sepaham"]
RULE_METRICS = {"alter", "density", "kekuatan", "ei", "betw", "pct_daring", "pct_luring", "pct_sepaham"}
CONF_RANK = {"rendah": 1, "sedang": 2, "tinggi": 3}
INDIVIDU_FILES = ("ego_alters.csv", "ego_ties.csv", "ego_altertie.csv")
GROUP_FILES = ("egog_informan.csv", "egog_ties.csv", "egog_altertie.csv")
KOM_FILES = ("ego_kom_cocok.csv", "ego_kom_sinyal.csv")
MIN_KOM_INFORMAN = 5        # komunitas dengan informan lebih sedikit digabung
DOMINANT_MIN_ACCOUNTS = 2   # aturan tautan dominan: minimal 2 akun cocok ...
DOMINANT_MIN_SHARE = 0.40   # ... dan porsi >= 40% di satu komunitas
MIN_TEST_ANSWERS = 10       # jawaban pasti minimal per kelompok untuk menguji pola


# ---------------- util ----------------
def read_csv(p: Path) -> list[dict]:
    with open(p, encoding="utf-8-sig", newline="") as f:
        return [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]


def write_csv(p: Path, rows: list[dict], cols: list[str]) -> None:
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def canonical(obj) -> str:
    """Serialisasi kanonik (kunci urut, tanpa spasi) - sama persis dengan canon() di ego_page.html."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def rules_hash(patterns: list[dict]) -> str:
    return hashlib.sha256(canonical(patterns).encode("utf-8")).hexdigest()


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Selang kepercayaan 95% Wilson (1927) untuk proporsi k/n."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def strength(t: dict) -> float:
    return (float(t["frekuensi"]) + float(t["kedekatan"]) + float(t["kepercayaan"])) / 3


def is_daring(medium: str) -> bool:
    return medium.lower().startswith("daring")


# ---------------- metrik jaringan pribadi ----------------
def ego_betweenness(nodes: list[str], ties: set[frozenset]) -> float:
    """Everett & Borgatti (2005): untuk tiap pasangan alter tidak terhubung, ego mendapat 1/(banyak jalur 2 langkah)."""
    nb = {a: {b for b in nodes if frozenset((a, b)) in ties} for a in nodes}
    s = 0.0
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            if frozenset((a, b)) in ties:
                continue
            s += 1.0 / (1 + len(nb[a] & nb[b]))  # 1 jalur lewat ego + jalur lewat alter bersama
    return s


def metrics(ties_rows: list[dict], altertie: list[tuple[str, str]]) -> dict:
    """Metrik satu informan pada satu periode. ties_rows = baris egog_ties periode itu (satu baris per alter)."""
    alters = sorted({t["alter"] for t in ties_rows})
    n = len(alters)
    if n == 0:
        return {m: "" for m in METRICS} | {"alter": 0}
    s = set(alters)
    pairs = {frozenset((a, b)) for a, b in altertie if a in s and b in s and a != b}
    by = {t["alter"]: t for t in ties_rows}
    sep = sum(1 for a in alters if by[a]["sepaham"] in ("1", "ya", "true"))
    med = [by[a]["medium"].lower() for a in alters]
    luring = sum(1 for m in med if m == "luring")
    campur = sum(1 for m in med if "luring" in m and m.startswith("daring"))
    daring_saja = n - luring - campur
    return {
        "alter": n,
        "density": round(len(pairs) / (n * (n - 1) / 2), 4) if n > 1 else 0.0,
        "kekuatan": round(sum(strength(by[a]) for a in alters) / n, 4),
        "ei": round(((n - sep) - sep) / n, 4),
        "betw": round(ego_betweenness(alters, pairs), 4),
        "pct_luring": round(100 * luring / n, 2),
        "pct_daring_saja": round(100 * daring_saja / n, 2),
        "pct_campuran": round(100 * campur / n, 2),
        "pct_daring": round(100 * (daring_saja + campur) / n, 2),
        "pct_sepaham": round(100 * sep / n, 2),
    }


def group_metrics(ties: list[dict], altertie: list[dict], informan: list[dict]) -> list[dict]:
    wave = {r["informan"]: r.get("gelombang", "1") for r in informan}
    by_ip = defaultdict(list)
    for t in ties:
        by_ip[(t["informan"], t["periode"])].append(t)
    at = defaultdict(list)
    for r in altertie:
        at[(r["informan"], r["periode"])].append((r["a"], r["b"]))
    out = []
    for (inf, per), rows in sorted(by_ip.items()):
        out.append({"informan": inf, "gelombang": wave.get(inf, "1"), "periode": per, **metrics(rows, at[(inf, per)])})
    return out


# ---------------- pola ----------------
_RULE = re.compile(r"^\s*(\w+)\s*:\s*(T\d)\s*(?:-\s*(T\d))?\s*(>=|<=|>|<|==)\s*(-?\d+(?:\.\d+)?)\s*$")


def parse_rule(rule: str) -> list[tuple]:
    """'pct_daring:T2-T1>=30;pct_sepaham:T2>=65' -> [(metrik, Ta, Tb|None, op, nilai), ...]"""
    conds = []
    for part in [p for p in rule.split(";") if p.strip()]:
        m = _RULE.match(part)
        if not m or m.group(1) not in RULE_METRICS:
            raise ValueError(f"Aturan tidak dikenali: {part!r}")
        conds.append((m.group(1), m.group(2), m.group(3), m.group(4), float(m.group(5))))
    if not conds:
        raise ValueError("Aturan kosong")
    return conds


def match_rule(conds: list[tuple], per_period: dict) -> bool:
    ops = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b, "==": lambda a, b: a == b}
    for metric, ta, tb, op, val in conds:
        a = per_period.get(ta, {}).get(metric, "")
        if a == "":
            return False
        x = float(a)
        if tb:
            b = per_period.get(tb, {}).get(metric, "")
            if b == "":
                return False
            x -= float(b)
        if not ops[op](x, val):
            return False
    return True


def evaluate_patterns(pola: dict, gm: list[dict]) -> dict[str, dict[str, int]]:
    """{informan: {pola_id: 0/1}}"""
    per = defaultdict(dict)
    for r in gm:
        per[r["informan"]][r["periode"]] = r
    compiled = [(p["id"], parse_rule(p["aturan"])) for p in pola.get("patterns", [])]
    return {inf: {pid: int(match_rule(c, pp)) for pid, c in compiled} for inf, pp in per.items()}


# ---------------- komunitas (lokal) ----------------
def komunitas(cocok: list[dict], sinyal: list[dict], informan: list[dict], min_conf: str = "sedang") -> dict:
    """Ringkasan tingkat komunitas. Tidak pernah mengeluarkan alter atau akun."""
    thr = CONF_RANK[min_conf]
    searched = [r for r in cocok if r.get("ditemukan")]
    found = [r for r in searched if r["ditemukan"] == "ya"]
    used = [r for r in found if CONF_RANK.get(r.get("keyakinan_cocok", "rendah"), 1) >= thr and r.get("komunitas")]
    skipped = len(found) - len(used)
    per_inf = defaultdict(lambda: defaultdict(int))
    for r in used:
        per_inf[r["informan"]][r["komunitas"]] += 1
    dominant = {}
    for inf, cnt in per_inf.items():
        tot = sum(cnt.values())
        com, k = max(sorted(cnt.items()), key=lambda x: x[1])
        if k >= DOMINANT_MIN_ACCOUNTS and k / tot >= DOMINANT_MIN_SHARE:
            dominant[inf] = com
    infs = {r["informan"]: r for r in informan}
    groups = defaultdict(list)
    for inf in infs:
        groups[dominant.get(inf, "__none__")].append(inf)
    small = [c for c, v in groups.items() if c != "__none__" and len(v) < MIN_KOM_INFORMAN]
    rows, sig = [], {r["komunitas"]: r.get("sinyal", "") for r in sinyal}

    def row(label, members, coms, kind):
        ya = sum(1 for i in members if infs[i].get("penghantar") == "ya")
        pasti = sum(1 for i in members if infs[i].get("penghantar") in ("ya", "tidak"))
        lo, hi = wilson(ya, pasti)
        akun = sum(per_inf[i][c] for i in members for c in coms)
        s = sig.get(label, "") if kind == "kom" else ""
        sinyal_txt = {"ya": "ya", "tidak": "tidak"}.get(s, "tidak ada data")
        if kind != "kom" or sinyal_txt == "tidak ada data":
            status = "—"
        elif ya >= 2 and sinyal_txt == "ya":
            status = "Kandidat dua sumber"
        else:
            status = "Satu sumber (informan)"
        return {"komunitas": label, "jenis": kind, "informan": len(members), "akun_cocok": akun, "penghantar": ya, "pasti": pasti,
                "pct": round(100 * ya / pasti, 1) if pasti else None, "lo": round(100 * lo, 1), "hi": round(100 * hi, 1),
                "cukup": pasti >= 5, "sinyal": sinyal_txt, "status": status}

    for c in sorted(k for k in groups if k != "__none__" and k not in small):
        rows.append(row(c, groups[c], [c], "kom"))
    if small:
        rows.append(row("GABUNGAN", [i for c in small for i in groups[c]], small, "gabungan"))
    rows.append(row("TANPA TAUTAN DOMINAN", groups.get("__none__", []), [], "tanpa"))
    return {"coverage": {"dicari": len(searched), "cocok": len(found), "tidak_ditemukan": len(searched) - len(found),
                         "dilewati": skipped, "baris_cocok": len(cocok), "batas_keyakinan": min_conf,
                         "informan_dominan": len(dominant), "informan": len(infs),
                         "aturan": f"min. {DOMINANT_MIN_ACCOUNTS} akun, porsi {int(DOMINANT_MIN_SHARE * 100)}% ke atas"},
            "rows": rows, "min_informan": MIN_KOM_INFORMAN}


# ---------------- build ----------------
def build(src: Path, out: Path, include_komunitas: bool = False) -> dict:
    """Salin data individu & hitung berkas turunan kelompok/pola (dan komunitas bila diizinkan) ke folder out."""
    src, out = Path(src), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    info = {"individu": False, "kelompok": False, "pola": False, "komunitas": False}
    if all((src / f).exists() for f in INDIVIDU_FILES):
        for f in INDIVIDU_FILES:
            shutil.copy(src / f, out / f)
        info["individu"] = True
    if all((src / f).exists() for f in GROUP_FILES):
        inf = read_csv(src / "egog_informan.csv")
        gm = group_metrics(read_csv(src / "egog_ties.csv"), read_csv(src / "egog_altertie.csv"), inf)
        write_csv(out / "ego_group_metrics.csv", gm, ["informan", "gelombang", "periode", *METRICS])
        periods = defaultdict(set)
        for r in gm:
            periods[r["informan"]].add(r["periode"])
        pola = json.loads((src / "ego_pola.json").read_text(encoding="utf-8")) if (src / "ego_pola.json").exists() else {"patterns": []}
        ev = evaluate_patterns(pola, gm) if pola.get("patterns") else {}
        pids = [p["id"] for p in pola.get("patterns", [])]
        rows = [{"informan": r["informan"], "gelombang": r.get("gelombang", "1"), "persetujuan": r.get("persetujuan", ""),
                 "lengkap": int(set(PERIODS) <= periods[r["informan"]]), "penghantar": r.get("penghantar", ""),
                 "keyakinan": r.get("keyakinan", ""), **{p: ev.get(r["informan"], {}).get(p, 0) for p in pids}} for r in inf]
        write_csv(out / "ego_group_informan.csv", rows, ["informan", "gelombang", "persetujuan", "lengkap", "penghantar", "keyakinan", *pids])
        info["kelompok"] = True
        if pids:
            pola_out = {**pola, "sha256_now": rules_hash(pola["patterns"])}
            (out / "ego_pola.json").write_text(json.dumps(pola_out, ensure_ascii=False, indent=1), encoding="utf-8")
            info["pola"] = True
        if include_komunitas and all((src / f).exists() for f in KOM_FILES):
            k = komunitas(read_csv(src / "ego_kom_cocok.csv"), read_csv(src / "ego_kom_sinyal.csv"), inf)
            (out / "ego_komunitas.json").write_text(json.dumps(k, ensure_ascii=False, indent=1), encoding="utf-8")
            info["komunitas"] = True
    return info


# ---------------- data BUATAN ----------------
RELASI = ["Keluarga inti", "Teman sekolah", "Rekan kerja", "Guru kajian", "Admin grup daring", "Teman grup daring", "Pendamping (lapas)"]
PLATFORMS = ["Facebook", "Instagram", "Twitter"]


def synth(out: Path, n: int = 85, seed: int = 20261210) -> None:
    """Data BUATAN 85 informan (gelombang 1) dengan pola yang sengaja ditanam. Bukan data penelitian."""
    rnd = random.Random(seed)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    inf_rows, ties, at, cocok = [], [], [], []
    for i in range(1, n + 1):
        iid = f"I{i:03d}"
        r = rnd.random()
        kind = "geser" if r < 0.28 else "penghubung" if r < 0.38 else "lepas" if r < 0.48 else "pembanding" if r < 0.62 else "biasa"
        p_h = {"geser": 0.72, "penghubung": 0.35, "lepas": 0.7, "pembanding": 0.1, "biasa": 0.22}[kind]
        ans = "tidak tahu" if rnd.random() < 0.08 else ("ya" if rnd.random() < p_h else "tidak")
        conf = rnd.choices(["tinggi", "sedang", "rendah"], [0.5, 0.35, 0.15])[0]
        inf_rows.append({"informan": iid, "gelombang": "1", "persetujuan": "v1", "penghantar": ans, "keyakinan": conf})
        n_alt = rnd.randint(9, 15)
        alters = [f"A{j:02d}" for j in range(1, n_alt + 1)]
        rel = {a: rnd.choice(RELASI) for a in alters}
        for per in PERIODS:
            act = [a for a in alters if rnd.random() < 0.72]
            if len(act) < 4:
                act = alters[:4]
            pd = {"T1": 0.12, "T2": 0.3, "T3": 0.28}[per]
            ps = 0.55
            if kind == "geser" and per != "T1":
                pd, ps = (0.72, 0.82) if per == "T2" else (0.5, 0.6)
            if kind == "lepas":
                pd, ps = {"T1": (0.2, 0.5), "T2": (0.6, 0.78), "T3": (0.2, 0.35)}[per]
            if kind == "pembanding" and per == "T2":
                pd, ps = 0.6, 0.3
            for a in act:
                d = rnd.random() < pd
                med = ("Daring + luring" if rnd.random() < 0.3 else "Daring") if d else "Luring"
                ties.append({"informan": iid, "alter": a, "relasi": rel[a], "periode": per, "medium": med,
                             "platform": rnd.choice(PLATFORMS) if d else "-", "frekuensi": rnd.randint(2, 5),
                             "kedekatan": rnd.randint(2, 5), "kepercayaan": rnd.randint(2, 5), "sepaham": int(rnd.random() < ps),
                             "status": rnd.choice(["Terkonfirmasi", "Terkonfirmasi", "Belum terkonfirmasi", "Belum pasti"])})
            dens = 0.12 if kind == "penghubung" and per == "T2" else rnd.uniform(0.2, 0.55)
            for x in range(len(act)):
                for y in range(x + 1, len(act)):
                    if rnd.random() < dens:
                        at.append({"informan": iid, "periode": per, "a": act[x], "b": act[y]})
        home = {"geser": "C1", "lepas": "C3", "penghubung": rnd.choice(["C2", "C4"]), "pembanding": "C3", "biasa": rnd.choice(["C2", "C5", "C6", None])}[kind]
        for a in alters[:rnd.randint(2, 6)]:
            found = rnd.random() < 0.9
            com = (home if home and rnd.random() < 0.75 else rnd.choice(["C1", "C2", "C3", "C4", "C5", "C6"])) if found else ""
            cocok.append({"informan": iid, "alter": a, "ditemukan": "ya" if found else "tidak", "komunitas": com,
                          "keyakinan_cocok": rnd.choices(["tinggi", "sedang", "rendah"], [0.45, 0.35, 0.2])[0] if found else ""})
    write_csv(out / "egog_informan.csv", inf_rows, ["informan", "gelombang", "persetujuan", "penghantar", "keyakinan"])
    write_csv(out / "egog_ties.csv", ties, ["informan", "alter", "relasi", "periode", "medium", "platform", "frekuensi", "kedekatan", "kepercayaan", "sepaham", "status"])
    write_csv(out / "egog_altertie.csv", at, ["informan", "periode", "a", "b"])
    write_csv(out / "ego_kom_cocok.csv", cocok, ["informan", "alter", "ditemukan", "komunitas", "keyakinan_cocok"])
    write_csv(out / "ego_kom_sinyal.csv", [{"komunitas": "C1", "sinyal": "ya"}, {"komunitas": "C2", "sinyal": "tidak"},
                                          {"komunitas": "C3", "sinyal": "tidak"}], ["komunitas", "sinyal"])
    patterns = [
        {"id": "P1", "judul": "Geser ke daring dengan lingkaran sepaham", "pembanding": False,
         "deskripsi": "Porsi hubungan daring naik tajam dari T1 ke T2 dan sebagian besar alter T2 sepaham",
         "aturan": "pct_daring:T2-T1>=30;pct_sepaham:T2>=65"},
        {"id": "P2", "judul": "Penghubung antar lingkaran daring", "pembanding": False,
         "deskripsi": "Ego menjadi penghubung alter yang tidak saling kenal (ego betweenness tinggi) dengan porsi daring besar",
         "aturan": "betw:T2>=15;pct_daring:T2>=30"},
        {"id": "P3", "judul": "Melepas bertahap", "pembanding": False,
         "deskripsi": "Porsi sepaham dan porsi daring sama-sama turun dari T2 ke T3",
         "aturan": "pct_sepaham:T3-T2<=-25;pct_daring:T3-T2<=-25"},
        {"id": "P4", "judul": "Daring tanpa lingkaran sepaham (pembanding)", "pembanding": True,
         "deskripsi": "Banyak hubungan daring di T2 tetapi alter sebagian besar tidak sepaham",
         "aturan": "pct_daring:T2>=25;pct_sepaham:T2<=50"},
    ]
    pola = {"prereg_date": "2026-12-10", "catatan": "DATA BUATAN. Aturan contoh.", "patterns": patterns, "sha256": rules_hash(patterns)}
    (out / "ego_pola.json").write_text(json.dumps(pola, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None) -> int:
    a = argv if argv is not None else sys.argv[1:]
    if len(a) >= 3 and a[0] == "synth" and a[1] == "--out":
        synth(Path(a[2]))
        print(f"data buatan ditulis ke {a[2]}")
        return 0
    if len(a) >= 5 and a[0] == "build" and a[1] == "--in" and a[3] == "--out":
        print(json.dumps(build(Path(a[2]), Path(a[4]), include_komunitas="--komunitas" in a), indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())

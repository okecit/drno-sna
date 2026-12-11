"""Kendali & pemantauan crawling dari dashboard (menu "Monitoring crawling", khusus admin).

Alur:
- Dashboard (crawl_config.php) menulis private/crawl_config.json: istilah tambahan/pengecualian,
  platform aktif, batas per run, dan query asli YouTube/X.
- Worker membaca berkas itu lewat `python -m drno.crawl_control shell` pada awal setiap siklus.
  Konfigurasi yang tidak valid TIDAK dipakai: worker memakai versi valid terakhir (crawl_config.lastgood.json)
  dan kesalahannya ditampilkan di dashboard. Salah ketik di dashboard tidak pernah menghentikan crawling.
- Worker menulis private/crawl_status.json (`python -m drno.crawl_control status`): fase siklus, status tiap
  alat, dan riwayat run dari tabel collection_run. Pesan error disaring agar kunci API tidak pernah tampil.

Batas metodologis: istilah inti kamus v1.0-v1.1 TIDAK dapat dihapus atau dikecualikan dari dashboard,
karena istilah itu menentukan relevansi "di topik" dan keterbandingan antarperiode.

  python -m drno.crawl_control shell     # baris `export ...` untuk worker_loop.sh
  python -m drno.crawl_control status    # tulis crawl_status.json
  python -m drno.crawl_control phase "crawl youtube"   # catat fase siklus berjalan
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------- Katalog alat crawling ----------------
# category: open_source | api_resmi | berbayar
TOOLS = [
    {"id": "web", "name": "Scrapling (portal berita & situs publik)", "category": "open_source",
     "cost": "Gratis, open source. Mode sopan: robots.txt, jeda antarpermintaan, berhenti saat CAPTCHA.",
     "needs": [], "needs_file": "config/sources.json"},
    {"id": "youtube", "name": "YouTube Data API v3", "category": "api_resmi",
     "cost": "Gratis berkuota (10.000 unit/hari; search = 100 unit).", "needs": ["YOUTUBE_API_KEY"]},
    {"id": "x", "name": "X API v2 (recent search)", "category": "api_resmi",
     "cost": "API resmi berbayar (paket Basic/Pro), jendela 7 hari.", "needs": ["X_BEARER_TOKEN"]},
    {"id": "facebook", "name": "Meta Graph API: Facebook Pages", "category": "api_resmi",
     "cost": "Gratis, butuh izin Page Public Content Access.", "needs": ["META_ACCESS_TOKEN", "FB_PAGE_IDS"]},
    {"id": "instagram", "name": "Meta Graph API: Instagram Hashtag", "category": "api_resmi",
     "cost": "Gratis, maks. 30 hashtag unik per 7 hari.", "needs": ["META_ACCESS_TOKEN", "IG_USER_ID"]},
    {"id": "facebook_sc", "name": "ScrapeCreators: Facebook Page", "category": "berbayar",
     "cost": "Pihak ketiga, bayar per kredit (1 panggilan = 1 kredit).", "needs": ["SCRAPECREATORS_API_KEY"]},
    {"id": "facebook_apify", "name": "Apify: Facebook Page", "category": "berbayar",
     "cost": "Pihak ketiga, bayar per hasil (~US$0,007/posting, ~US$0,0035/komentar di paket Free); dibatasi DRNO_APIFY_MAX_USD per siklus.",
     "needs": ["APIFY_TOKEN"]},
    {"id": "facebook_apify_search", "name": "Apify: pencarian posting Facebook (kata kunci)", "category": "berbayar",
     "cost": "Pihak ketiga; posting publik Page + profil pribadi per istilah Penanda ideologis, Jaringan/aksi, serta negara islam, khilafah, daulah; penulis dipseudonimkan; dibatasi DRNO_APIFY_SEARCH_MAX_USD per siklus.",
     "needs": ["APIFY_TOKEN"]},
    {"id": "x_sc", "name": "ScrapeCreators: X", "category": "berbayar",
     "cost": "Pihak ketiga, bayar per kredit.", "needs": ["SCRAPECREATORS_API_KEY"]},
    {"id": "instagram_sc", "name": "ScrapeCreators: Instagram", "category": "berbayar",
     "cost": "Pihak ketiga, bayar per kredit.", "needs": ["SCRAPECREATORS_API_KEY"]},
]
TOOL_IDS = [t["id"] for t in TOOLS]

# Batas yang boleh diubah dashboard: nama -> (variabel env worker, bawaan, min, maks)
LIMITS = {
    "x_max": ("DRNO_X_MAX", 200, 10, 1000),
    "yt_videos": ("DRNO_YT_VIDEOS", 20, 1, 50),
    "web_max": ("DRNO_WEB_MAX", 500, 10, 2000),
    "sc_max_calls": ("DRNO_SC_MAX_CALLS", 60, 0, 500),
    "scrape_every_hours": ("DRNO_SCRAPE_EVERY_HOURS", 24, 6, 168),
}
NATIVE = {  # query asli platform -> (variabel env, panjang maks.)
    "youtube": ("DRNO_YT_QUERY", 500),
    "youtube_ideo": ("DRNO_YT_QUERY_IDEO", 500),
    "x": ("DRNO_X_QUERY", 512),
}
MAX_TERMS = 60
TERM_RE = re.compile(r"^[\w@$][\w '\-@$]{1,59}$", re.UNICODE)


def _private_dir() -> Path:
    return Path(os.environ.get("DRNO_SITE_DIR", "/site")) / "private"


def config_path() -> Path:
    return Path(os.environ.get("DRNO_CRAWL_CONFIG") or _private_dir() / "crawl_config.json")


def status_path() -> Path:
    return Path(os.environ.get("DRNO_CRAWL_STATUS") or _private_dir() / "crawl_status.json")


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# ---------------- Validasi konfigurasi ----------------
def core_terms() -> set[str]:
    """Istilah kamus v1.0-v1.1 (dihitung langsung, tanpa berkas tinjauan/dashboard)."""
    from .keywords import GROUPS, V11_TERMS, normalize
    return {normalize(t) for items in GROUPS.values() for t in items} | {normalize(t) for t in V11_TERMS}


def validate(cfg) -> tuple[dict, list[str]]:
    """Kembalikan (konfigurasi bersih, daftar kesalahan). Kesalahan apa pun = konfigurasi tidak dipakai."""
    from .keywords import GENERIC_FORMAL, REVIEW_GROUPS, compile_query, normalize
    errs: list[str] = []
    if cfg is None:
        return {}, []
    if not isinstance(cfg, dict):
        return {}, ["Berkas konfigurasi bukan objek JSON."]
    core = core_terms()
    out: dict = {"version": int(cfg.get("version") or 0), "updated": cfg.get("updated"), "updated_by": cfg.get("updated_by")}

    inc, seen = [], set()
    for x in cfg.get("include_terms") or []:
        t = normalize(str((x or {}).get("term", ""))) if isinstance(x, dict) else ""
        g = (x or {}).get("group") if isinstance(x, dict) else None
        if not t or not TERM_RE.match(t):
            errs.append(f"Istilah tambahan tidak valid: {t or '(kosong)'}"); continue
        if g not in REVIEW_GROUPS:
            errs.append(f"Kelompok tidak dikenal untuk '{t}': {g}"); continue
        if t in GENERIC_FORMAL:
            errs.append(f"'{t}' adalah kata berita umum; akan membuat hampir semua unggahan cocok."); continue
        if t in core or t in seen:
            continue  # sudah ada di kamus inti: tidak perlu ditambah
        seen.add(t); inc.append({"term": t, "group": g})
    exc = []
    for x in cfg.get("exclude_terms") or []:
        t = normalize(str(x))
        if not t or not TERM_RE.match(t):
            errs.append(f"Istilah pengecualian tidak valid: {t or '(kosong)'}"); continue
        if t in core:
            errs.append(f"'{t}' adalah istilah inti kamus (v1.0-v1.1) dan tidak boleh dikecualikan."); continue
        if t in seen:
            errs.append(f"'{t}' ada di daftar tambahan sekaligus pengecualian."); continue
        if t not in exc:
            exc.append(t)
    if len(inc) > MAX_TERMS or len(exc) > MAX_TERMS:
        errs.append(f"Maksimal {MAX_TERMS} istilah per daftar.")
    out["include_terms"], out["exclude_terms"] = inc, exc

    plats = cfg.get("platforms") or {}
    out["platforms"] = {}
    for k, v in plats.items() if isinstance(plats, dict) else []:
        if k not in TOOL_IDS:
            errs.append(f"Platform tidak dikenal: {k}")
        elif not isinstance(v, bool):
            errs.append(f"Nilai aktif/nonaktif {k} harus true/false.")
        else:
            out["platforms"][k] = v

    lim = cfg.get("limits") or {}
    out["limits"] = {}
    for k, v in lim.items() if isinstance(lim, dict) else []:
        if k not in LIMITS:
            errs.append(f"Batas tidak dikenal: {k}"); continue
        if v in (None, ""):
            continue
        _, _, lo, hi = LIMITS[k]
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            errs.append(f"Batas {k} harus bilangan bulat {lo}-{hi}."); continue
        out["limits"][k] = v

    nat = cfg.get("native") or {}
    out["native"] = {}
    for k, v in nat.items() if isinstance(nat, dict) else []:
        if k not in NATIVE:
            errs.append(f"Query asli tidak dikenal: {k}"); continue
        v = str(v or "").strip()
        if not v:
            continue
        if len(v) > NATIVE[k][1]:
            errs.append(f"Query {k} {len(v)} karakter; maksimal {NATIVE[k][1]}."); continue
        if any(c in v for c in "\n\r\x00`$"):
            errs.append(f"Query {k} memuat karakter terlarang."); continue
        out["native"][k] = v

    try:
        compile_query(build_query(out))
    except (ValueError, IndexError) as e:
        errs.append(f"Query gabungan tidak dapat diurai: {e}")
    return out, errs


def _q(t: str) -> str:
    return f'"{t}"' if " " in t or "-" in t else t


def build_query(cfg: dict, base: str | None = None) -> str:
    """Query Boolean DRNO + istilah tambahan (OR) + pengecualian (AND NOT)."""
    from .keywords import default_query
    q = base or default_query()
    inc = [x["term"] for x in cfg.get("include_terms", []) if x.get("group") != "keagamaan"]  # pembanding tidak memperluas crawl
    if inc:
        terms = " OR ".join(_q(t) for t in inc)
        if q.endswith(") AND NOT lowongan"):
            q = q[: -len(") AND NOT lowongan")] + " OR " + terms + ") AND NOT lowongan"
        else:  # query khusus dari .env (DRNO_QUERY) yang bentuknya lain
            q = f"({q}) OR ({terms})"
    exc = cfg.get("exclude_terms") or []
    if exc:
        q += " AND NOT (" + " OR ".join(_q(t) for t in exc) + ")"
    return q


def effective() -> tuple[dict, list[str], str]:
    """Konfigurasi yang dipakai worker: (cfg, kesalahan berkas terbaru, sumber 'terbaru'|'terakhir-valid'|'bawaan')."""
    p = config_path()
    raw = _read_json(p)
    if raw is None and p.exists():
        errs = ["Berkas crawl_config.json rusak (bukan JSON)."]
    else:
        cfg, errs = validate(raw)
        if raw is not None and not errs:
            _write_json(p.with_name("crawl_config.lastgood.json"), raw)
            return cfg, [], "terbaru"
        if raw is None:
            return validate({})[0], [], "bawaan"
    good, _ = validate(_read_json(p.with_name("crawl_config.lastgood.json")))
    return (good, errs, "terakhir-valid") if good else (validate({})[0], errs, "bawaan")


def accepted_terms() -> dict:
    """{istilah: kelompok} tambahan dari dashboard untuk kamus (dipanggil KeywordDictionary.baseline)."""
    try:
        cfg, _, _ = effective()
    except Exception:  # noqa: BLE001 - kamus tidak boleh gagal karena berkas dashboard
        return {}
    return {x["term"]: x["group"] for x in cfg.get("include_terms", [])}


def excluded_predicate():
    """Predikat teks -> True bila memuat istilah pengecualian dashboard (dipakai crawl untuk semua platform)."""
    from .keywords import compile_query
    try:
        cfg, _, _ = effective()
    except Exception:  # noqa: BLE001
        return None
    exc = cfg.get("exclude_terms") or []
    return compile_query(" OR ".join(_q(t) for t in exc)) if exc else None


def shell_lines() -> list[str]:
    """Baris `export` untuk worker_loop.sh. Nilai dikutip shlex; hanya variabel yang diatur dashboard."""
    cfg, errs, src = effective()
    out = [f"export DRNO_CFG_SOURCE={shlex.quote(src)}", f"export DRNO_CFG_VERSION={int(cfg.get('version') or 0)}",
           f"export DRNO_QUERY={shlex.quote(build_query(cfg, os.environ.get('DRNO_QUERY') or None))}"]
    for k, v in cfg.get("limits", {}).items():
        out.append(f"export {LIMITS[k][0]}={int(v)}")
    for k, v in cfg.get("native", {}).items():
        out.append(f"export {NATIVE[k][0]}={shlex.quote(v)}")
    for k in TOOL_IDS:
        on = cfg.get("platforms", {}).get(k, True)
        out.append(f"export DRNO_ON_{k.upper()}={1 if on else 0}")
    if errs:
        out.append(f"echo {shlex.quote('[crawl_control] konfigurasi dashboard tidak valid, memakai ' + src + ': ' + '; '.join(errs)[:400])} >&2")
    return out


# ---------------- Penyaring pesan error ----------------
_SECRET_PATTERNS = [
    (re.compile(r"(?i)([?&](?:key|api_key|apikey|access_token|token|bearer_token|client_secret)=)[^&\s'\"]+"), r"\1[disamarkan]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[disamarkan]"),
    (re.compile(r"(?i)(x-api-key['\"]?\s*[:=]\s*['\"]?)[^'\"\s,}]+"), r"\1[disamarkan]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "[disamarkan]"),            # kunci Google
    (re.compile(r"\bEAA[0-9A-Za-z]{20,}"), "[disamarkan]"),               # token Meta
    (re.compile(r"\b[A-Za-z0-9_-]{32,}\b"), "[disamarkan]"),              # token panjang lain
]


def sanitize_error(msg: str | None, limit: int = 220) -> str:
    if not msg:
        return ""
    s = str(msg)
    for pat, rep in _SECRET_PATTERNS:
        s = pat.sub(rep, s)
    s = re.sub(r"(https?://[^\s'\"?]+)\?[^\s'\"]*", r"\1?…", s)  # buang sisa parameter URL
    return s[:limit]


def classify_error(msg: str | None) -> str:
    """Ringkasan yang dapat ditindaklanjuti peneliti."""
    m = str(msg or "")
    rules = [("402", "Kredit/saldo habis (402 Payment Required)"), ("401", "Kunci API ditolak (401)"),
             ("403", "Akses ditolak (403): cek izin/kuota"), ("429", "Kena batas laju (429)"),
             ("quotaExceeded", "Kuota harian habis"), ("Rate limit", "Kena batas laju"),
             ("Timeout", "Waktu habis (timeout)"), ("ConnectError", "Gagal terhubung"),
             ("legal_basis", "legal_basis belum diisi"), ("CAPTCHA", "Sumber meminta CAPTCHA: dihentikan")]
    for k, v in rules:
        if k.lower() in m.lower():
            return v
    return "Galat lain (lihat rincian)" if m else ""


# ---------------- Status ----------------
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _configured(tool: dict) -> bool:
    if tool.get("needs_file"):
        return Path(os.environ.get("DRNO_APP_DIR", "/app"), tool["needs_file"]).exists()
    return all(os.environ.get(v) for v in tool["needs"])


def _runs_from_db(limit: int = 60) -> list[dict]:
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as c, c.cursor() as cur:
        cur.execute("""SELECT r.run_id, j.platform, r.started_at, r.finished_at, r.status, r.fetched, r.inserted, r.duplicates, r.error_message
                       FROM collection_run r JOIN collection_job j USING (job_id) ORDER BY r.run_id DESC LIMIT %s""", (limit,))
        rows = cur.fetchall()
    return [{"run_id": r[0], "tool": r[1], "at": (r[3] or r[2]).isoformat(timespec="seconds"), "status": r[4],
             "fetched": r[5] or 0, "inserted": r[6] or 0, "duplicates": r[7] or 0, "error": r[8]} for r in rows]


def build_status(runs: list[dict], phase: dict | None = None, heartbeat: float | None = None,
                 configured: dict | None = None, cfg_override: tuple | None = None) -> dict:
    cfg, errs, src = cfg_override or effective()
    interval = float(os.environ.get("DRNO_INTERVAL_HOURS", 6))
    clean = [{**r, "error": sanitize_error(r.get("error")), "problem": classify_error(r.get("error"))} for r in runs]
    configured_map = configured
    tools = []
    for t in TOOLS:
        mine = [r for r in clean if r["tool"] == t["id"]]
        last = mine[0] if mine else None
        enabled = cfg.get("platforms", {}).get(t["id"], True)
        configured = configured_map.get(t["id"], False) if configured_map is not None else _configured(t)
        if not enabled:
            state = "nonaktif"
        elif not configured:
            state = "belum_dikonfigurasi"
        elif not last:
            state = "belum_berjalan"
        else:
            state = {"success": "ok", "partial": "sebagian", "rate_limited": "dibatasi"}.get(last["status"], "gagal")
        recent = mine[:10]
        tools.append({"id": t["id"], "name": t["name"], "category": t["category"], "cost": t["cost"],
                      "configured": configured, "enabled": enabled, "state": state, "last": last,
                      "recent": {s: sum(1 for r in recent if r["status"] == s) for s in ("success", "partial", "failed", "rate_limited")}})
    hb = heartbeat
    return {"generated_at": _now(), "interval_hours": interval,
            "worker": {"phase": (phase or {}).get("phase", "tidak diketahui"), "phase_at": (phase or {}).get("at"),
                       "cycle_started": (phase or {}).get("cycle_started"),
                       "heartbeat": datetime.fromtimestamp(hb, timezone.utc).isoformat(timespec="seconds") if hb else None,
                       "next_cycle": datetime.fromtimestamp(hb + interval * 3600, timezone.utc).isoformat(timespec="seconds") if hb else None},
            "config": {"source": src, "version": cfg.get("version", 0), "errors": errs, "query": build_query(cfg)},
            "tools": tools, "runs": clean[:50]}


def dictionary() -> dict:
    """Kamus v1.0-v1.1 per istilah: kelompok, peran (inti = penentu relevansi; luas = penanda saja karena terlalu umum;
    pembanding = istilah keagamaan umum), versi asal, dan varian ejaan yang ikut dicocokkan."""
    from .keywords import BASELINE_GROUPS, BROAD_TERMS, KeywordDictionary
    kd = KeywordDictionary.baseline()
    base = kd.versions[1] if len(kd.versions) > 1 else kd.current
    first = set(kd.versions[0].terms)
    rel = kd.core_terms()
    terms = []
    for t, e in sorted(base.terms.items()):
        role = "inti" if t in rel else "luas" if t in BROAD_TERMS else "pembanding" if set(e["groups"]) <= BASELINE_GROUPS else "penanda"
        terms.append({"term": t, "groups": list(e["groups"]), "role": role, "version": kd.versions[0].label if t in first else base.label,
                      "variants": sorted(set(e.get("variants") or []) - {t})})
    return {"versions": [v.label for v in kd.versions[:2]], "terms": terms}


def meta() -> dict:
    """Metadata statis untuk dashboard & crawl_config.php (ditulis build_static_site ke private/crawl_meta.json)."""
    from .keywords import REVIEW_GROUPS
    return {"tools": TOOLS, "groups": sorted(REVIEW_GROUPS), "core_terms": sorted(core_terms()), "max_terms": MAX_TERMS,
            "dictionary": dictionary(),
            "limits": {k: {"env": e, "default": d, "min": lo, "max": hi} for k, (e, d, lo, hi) in LIMITS.items()},
            "native": {k: {"env": e, "max": m} for k, (e, m) in NATIVE.items()}}


def demo_status() -> dict:
    """Status CONTOH (sintetis) untuk versi lokal tanpa server; tidak berasal dari database mana pun."""
    base = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)

    def at(m):
        return (base + timedelta(minutes=m)).isoformat(timespec="seconds")
    runs = [
        {"run_id": 12, "tool": "web", "at": at(31), "status": "success", "fetched": 420, "inserted": 37, "duplicates": 3, "error": None},
        {"run_id": 11, "tool": "instagram_sc", "at": at(30), "status": "failed", "fetched": 0, "inserted": 0, "duplicates": 0,
         "error": "HTTPStatusError(\"Client error '402 Payment Required' for url 'https://api.scrapecreators.com/v2/instagram/...'\")"},
        {"run_id": 10, "tool": "x_sc", "at": at(30), "status": "failed", "fetched": 0, "inserted": 0, "duplicates": 0,
         "error": "HTTPStatusError(\"Client error '402 Payment Required' for url 'https://api.scrapecreators.com/v1/twitter/...'\")"},
        {"run_id": 9, "tool": "facebook_sc", "at": at(29), "status": "failed", "fetched": 0, "inserted": 0, "duplicates": 0,
         "error": "HTTPStatusError(\"Client error '402 Payment Required' for url 'https://api.scrapecreators.com/v1/facebook/...'\")"},
        {"run_id": 8, "tool": "youtube", "at": at(28), "status": "success", "fetched": 110, "inserted": 12, "duplicates": 0, "error": None},
        {"run_id": 7, "tool": "youtube", "at": at(27), "status": "success", "fetched": 30, "inserted": 1, "duplicates": 0, "error": None},
    ]
    configured = {"web": True, "youtube": True, "x": False, "facebook": False, "instagram": False,
                  "facebook_sc": True, "x_sc": True, "instagram_sc": True}
    st = build_status(runs, {"phase": "menunggu siklus berikutnya", "at": at(33), "cycle_started": at(26)},
                      base.timestamp() + 33 * 60, configured=configured, cfg_override=(validate({})[0], [], "bawaan"))
    st["demo"] = True
    return st


def _read_phase() -> dict:
    return _read_json(_private_dir() / "crawl_phase.json") or {}


def write_phase(phase: str) -> None:
    p = _private_dir() / "crawl_phase.json"
    cur = _read_phase()
    data = {"phase": phase[:80], "at": _now(), "cycle_started": cur.get("cycle_started")}
    if phase.startswith("siklus dimulai"):
        data["cycle_started"] = data["at"]
    _write_json(p, data)


def write_status() -> dict:
    try:
        hb = float((_private_dir() / ".heartbeat").read_text().strip())
    except (OSError, ValueError):
        hb = None
    st = build_status(_runs_from_db(), _read_phase(), hb)
    _write_json(status_path(), st)
    return st


def main(argv=None) -> int:
    a = (argv if argv is not None else sys.argv[1:]) or ["shell"]
    if a[0] == "shell":
        print("\n".join(shell_lines()))
    elif a[0] == "status":
        st = write_status()
        print(json.dumps({"tools": len(st["tools"]), "runs": len(st["runs"]), "config_errors": st["config"]["errors"]}, ensure_ascii=False))
    elif a[0] == "phase":
        write_phase(" ".join(a[1:]) or "?")
    elif a[0] == "check":  # validasi berkas tanpa efek samping (uji lokal)
        cfg, errs = validate(_read_json(config_path()))
        print(json.dumps({"valid": not errs, "errors": errs, "query": build_query(cfg)}, ensure_ascii=False, indent=1))
        return 0 if not errs else 1
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

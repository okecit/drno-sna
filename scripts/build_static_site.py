"""Rakit situs statis DRNO siap unggah (shared hosting / VPS).

  python scripts/build_static_site.py --data exports_real --out deploy/dist/drno
  python scripts/build_static_site.py --data exports            # data sintetis bawaan

Hasil: index.html + assets/ + data/ (CSV + manifest.json) + .htaccess + robots.txt.
Tidak butuh PHP/Python/Node di server; cukup web server statis (Apache/Nginx/LiteSpeed).
"""
import argparse
import csv
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "deploy" / "static-site"
DATASETS = ["overview", "weekly_platform", "context_counts", "stance_weekly", "keyword_weekly", "nodes", "edges_weekly",
            "temporal", "community_context", "narrative_nodes", "narrative_edges", "position_change", "platform_context",
            "platform_sentiment", "platform_stance", "platform_summary", "broker_nodes", "tie_summary", "homophily",
            "mixing_stance", "identity_markers", "sna_nodes", "sna_edges", "sna_posts", "trigger_terms", "hidden_terms",
            "entities", "mentions_daily", "mentions_public", "geo_provinces", "leak_signals", "leak_accounts",
            "anonymity", "anonymity_network"]
# Berkas yang TIDAK pernah diunggah ke web (teks lengkap / antrean internal)
NEVER_PUBLISH = {"posts_REAL.csv", "posts_SYNTHETIC.csv", "manual_review_queue.csv", "anon_validation.csv"}

HTML = """<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<link rel="icon" type="image/png" href="assets/drno-icon.png">
<title>DRNO — Digital Radicalization Network Observatory</title>
<link rel="stylesheet" href="assets/drno-theme.css?v={ver}">
<script src="assets/d3.v7.min.js"></script>
<script src="assets/drno-runtime.js?v={ver}"></script>
</head>
<body>
<div id="dash-root">
<div id="drno-boot-error" role="alert"></div>
<p id="drno-meta"></p>
{body}
</div>
<noscript>DRNO memerlukan JavaScript.</noscript>
</body>
</html>
"""


def _crawl():
    """Modul backend drno.crawl_control (hanya pustaka standar) untuk metadata menu Monitoring crawling."""
    sys.path.insert(0, str(ROOT / "backend"))
    from drno import crawl_control
    return crawl_control


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "exports"))
    ap.add_argument("--out", default=str(ROOT / "deploy" / "dist" / "drno"))
    ap.add_argument("--ego", default="off",
                    help="off (bawaan: tab Ego-network TIDAK ikut dirakit) | sample (data ilustrasi) | folder berisi ego_alters.csv, ego_ties.csv, ego_altertie.csv")
    ap.add_argument("--allow-ego-static", action="store_true",
                    help="izinkan tab ego pada mode static (tanpa login). Hanya untuk dijalankan LOKAL, jangan diunggah ke server")
    ap.add_argument("--ego-komunitas", action="store_true",
                    help="sub-tab Komunitas DRNO (pencocokan alter ke komunitas). KHUSUS LOKAL: wajib bersama --allow-ego-static")
    ap.add_argument("--crawl-demo", action="store_true",
                    help="mode static: tampilkan menu Monitoring crawling dengan status CONTOH (read-only). Khusus lokal")
    ap.add_argument("--mode", choices=["php", "static"], default="php",
                    help="php = dengan halaman login (default, butuh PHP 7.4+ di hosting); static = tanpa login")
    a = ap.parse_args()
    if a.ego_komunitas and not (a.allow_ego_static and a.ego != "off"):
        sys.exit("--ego-komunitas khusus lokal: butuh --ego dan --allow-ego-static. Jangan dipakai untuk build server.")
    data, out = Path(a.data), Path(a.out)
    if out.exists():
        shutil.rmtree(out)
    (out / "assets").mkdir(parents=True)
    (out / "data").mkdir()
    for f in ["d3.v7.min.js", "drno-runtime.js", "drno-theme.css", "drno-logo.webp", "drno-logo.png", "drno-mark.png", "drno-icon.png", "drno-provinsi.geojson"]:
        shutil.copy(SRC / "assets" / f, out / "assets" / f)
    ver = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    body = (SRC / "assets" / "page_body.html").read_text(encoding="utf-8")
    ego_dir = None
    if a.ego != "off":
        ego_dir = ROOT / "deploy" / "ego-sample" if a.ego == "sample" else Path(a.ego)
        if a.mode == "static" and not a.allow_ego_static:
            sys.exit("Tab ego pada mode static tidak punya login. Pakai --mode php, atau --allow-ego-static khusus untuk dijalankan lokal.")
        need = ["ego_alters.csv", "ego_ties.csv", "ego_altertie.csv"]
        miss = [f for f in need if not (ego_dir / f).exists()]
        if miss:
            sys.exit(f"Berkas ego tidak lengkap di {ego_dir}: {miss}")
    body = body.replace("<!--EGO_NAV-->", ("<!--EGO_NAV:BEGIN-->\n" + (SRC / "assets" / "ego_nav.html").read_text(encoding="utf-8") + "<!--EGO_NAV:END-->") if ego_dir else "")
    body = body.replace("<!--EGO_PAGE-->", ("<!--EGO_PAGE:BEGIN-->\n" + (SRC / "assets" / "ego_page.html").read_text(encoding="utf-8") + "<!--EGO_PAGE:END-->") if ego_dir else "")
    # Tab Anonimitas akun: hanya agregat per kelas, terbuka untuk semua pengguna yang login
    body = body.replace("<!--ANON_PAGE-->", (SRC / "assets" / "anon_page.html").read_text(encoding="utf-8"))
    # Menu Monitoring crawling (khusus admin): selalu di mode php (index.php membuangnya untuk non-admin);
    # di mode static hanya dengan --crawl-demo (status contoh, tanpa penyimpanan) karena mode static tanpa login.
    crawl = a.mode == "php" or a.crawl_demo
    for slot, f in (("CRAWL_NAV", "crawl_nav.html"), ("CRAWL_PAGE", "crawl_page.html")):
        part = f"<!--ADMIN_{slot}:BEGIN-->\n" + (SRC / "assets" / f).read_text(encoding="utf-8") + f"<!--ADMIN_{slot}:END-->"
        body = body.replace(f"<!--{slot}-->", part if crawl else "")
    html = HTML.replace("{ver}", ver).replace("{body}", body)
    if a.mode == "php":
        html = html.replace('<script src="assets/d3.v7.min.js">',
                            '<link rel="stylesheet" href="assets/login.css?v=' + ver + '">\n<script>window.DRNO_DATA_URL = "data.php?f=";</script>\n<script src="assets/d3.v7.min.js">')
        html = html.replace('<div id="dash-root">', '<div id="dash-root">\n<!--DRNO_USERBAR-->')
        (out / "private").mkdir()
        (out / "private" / "app.html").write_text(html, encoding="utf-8")
        shutil.copy(SRC / "assets" / "login.css", out / "assets" / "login.css")
        for f in (SRC / "php").rglob("*.php"):
            dst = out / f.relative_to(SRC / "php")
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, dst)
        import secrets
        (out / "private" / "setup_key.txt").write_text(secrets.token_urlsafe(18) + "\n")
        (out / "private" / "crawl_meta.json").write_text(json.dumps(_crawl().meta(), ensure_ascii=False), encoding="utf-8")
        for d in ("private", "inc", "data"):
            shutil.copy(SRC / "deny_all.htaccess", out / d / ".htaccess")
    else:
        (out / "index.html").write_text(html, encoding="utf-8")
        if a.crawl_demo:  # status & metadata CONTOH (sintetis), dibaca crawl_page.html saat crawl_config.php tidak ada
            cc = _crawl()
            (out / "data" / "crawl_demo.json").write_text(json.dumps({"demo": True, "can_edit": False, "meta": cc.meta(), "config": {},
                                                                      "status": cc.demo_status()}, ensure_ascii=False), encoding="utf-8")
    missing, sets = [], []
    for d in DATASETS:
        src = data / f"{d}.csv"
        if not src.exists():
            missing.append(d)
            continue
        shutil.copy(src, out / "data" / src.name)
        sets.append({"id": d, "file": src.name})
    if not sets:
        sys.exit(f"Tidak ada dataset di {data} - situs tidak dirakit (mencegah dashboard kosong).")
    mode = "synthetic"
    ov = data / "overview.csv"
    if ov.exists():
        rows = list(csv.DictReader(ov.open(encoding="utf-8")))
        mode = (rows[0].get("data_mode") or "synthetic") if rows else "synthetic"
    if ego_dir:  # sengaja TIDAK masuk manifest: hanya dimuat tab ego, dan data.php hanya melayani admin
        sys.path.insert(0, str(ROOT / "backend"))
        from drno import ego as ego_mod
        ego_info = ego_mod.build(ego_dir, out / "data", include_komunitas=a.ego_komunitas)
        ego_info["sample"] = a.ego == "sample"
        (out / "data" / "ego_meta.json").write_text(json.dumps(ego_info), encoding="utf-8")
    json.dump({"generated_at": datetime.now(timezone.utc).isoformat(), "data_mode": mode, "datasets": sets},
              open(out / "data" / "manifest.json", "w"), ensure_ascii=False, indent=1)
    shutil.copy(SRC / ("htaccess_php.txt" if a.mode == "php" else "htaccess.txt"), out / ".htaccess")
    shutil.copy(SRC / "robots.txt", out / "robots.txt")
    leaked = [p.name for p in (out / "data").iterdir() if p.name in NEVER_PUBLISH]
    assert not leaked, f"Berkas sensitif ikut tersalin: {leaked}"
    info = {"out": str(out), "site_mode": a.mode, "ego": a.ego, "data_mode": mode, "datasets": len(sets), "missing": missing}
    if a.mode == "php":
        info["setup_key"] = (out / "private" / "setup_key.txt").read_text().strip()
    print(json.dumps(info, indent=1))


if __name__ == "__main__":
    main()

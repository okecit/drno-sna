import json
import shlex

import pytest

from drno import crawl_control as cc
from drno.keywords import DEFAULT_QUERY, KeywordDictionary, compile_query


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("DRNO_SITE_DIR", str(tmp_path))
    monkeypatch.setenv("DRNO_KEYWORD_REVIEW", str(tmp_path / "tidak_ada.json"))
    (tmp_path / "private").mkdir()
    return tmp_path


def _cfg(site, data):
    (site / "private" / "crawl_config.json").write_text(json.dumps(data), encoding="utf-8")


def test_no_config_means_defaults(site):
    cfg, errs, src = cc.effective()
    assert src == "bawaan" and errs == [] and cc.build_query(cfg) == DEFAULT_QUERY


def test_include_and_exclude_terms_change_query_and_dictionary(site):
    _cfg(site, {"version": 3, "include_terms": [{"term": "Zimmi", "group": "ideologis"}, {"term": "thaghut", "group": "ideologis"}],
                "exclude_terms": ["sinetron", "film horor"]})
    cfg, errs, src = cc.effective()
    assert errs == [] and src == "terbaru"
    assert cfg["include_terms"] == [{"term": "zimmi", "group": "ideologis"}]  # istilah inti tidak digandakan
    pred = compile_query(cc.build_query(cfg))
    assert pred("kafir zimmi") and not pred("teroris di sinetron") and not pred("resep rendang")
    kd = KeywordDictionary.baseline()
    assert kd.current.label == "v1.3-aturan-dashboard" and "zimmi" in kd.match("kafir zimmi")
    assert "zimmi" not in kd.versions[1].terms and "zimmi" not in kd.core_terms()  # relevansi inti tetap


def test_core_terms_cannot_be_excluded_and_bad_input_rejected(site):
    cfg, errs = cc.validate({"exclude_terms": ["terorisme"], "include_terms": [{"term": "memberikan", "group": "ideologis"},
                             {"term": "x", "group": "ideologis"}, {"term": "abc", "group": "palsu"}],
                             "limits": {"x_max": 5000, "yt_videos": "10"}, "platforms": {"tiktok": True, "youtube": "ya"},
                             "native": {"x": "a" * 513}})
    text = " | ".join(errs)
    for frag in ("istilah inti", "kata berita umum", "tidak valid: x", "Kelompok tidak dikenal", "x_max", "yt_videos",
                 "Platform tidak dikenal", "true/false", "maksimal 512"):
        assert frag in text, frag


def test_invalid_config_falls_back_to_last_good(site):
    _cfg(site, {"version": 1, "exclude_terms": ["sinetron"]})
    assert cc.effective()[2] == "terbaru"
    _cfg(site, {"version": 2, "exclude_terms": ["terorisme"]})
    cfg, errs, src = cc.effective()
    assert src == "terakhir-valid" and cfg["version"] == 1 and errs
    (site / "private" / "crawl_config.json").write_text("{rusak", encoding="utf-8")
    cfg, errs, src = cc.effective()
    assert src == "terakhir-valid" and "rusak" in errs[0]


def test_shell_lines_are_safely_quoted(site):
    _cfg(site, {"limits": {"x_max": 150}, "platforms": {"x_sc": False},
                "native": {"youtube": "radikalisasi|\"kontra narasi\" -lowongan; rm -rf /"}})
    lines = cc.shell_lines()
    env = dict(shlex.split(l)[1].split("=", 1) for l in lines if l.startswith("export "))
    assert env["DRNO_X_MAX"] == "150" and env["DRNO_ON_X_SC"] == "0" and env["DRNO_ON_YOUTUBE"] == "1"
    assert env["DRNO_YT_QUERY"].endswith("; rm -rf /")  # tetap satu nilai string, tidak dieksekusi
    yt = next(l for l in lines if "DRNO_YT_QUERY" in l)
    assert shlex.split(yt) == ["export", 'DRNO_YT_QUERY=radikalisasi|"kontra narasi" -lowongan; rm -rf /']
    assert "karakter terlarang" in " ".join(cc.validate({"native": {"x": "a`id`"}})[1])


# Contoh kunci PALSU dirakit saat tes berjalan agar pemindai rahasia tidak salah tangkap.
FAKE_G = "AI" + "zaSyA1234567890abcdefghijklmnopqrstu"
FAKE_FB = "EA" + "ABwzLixnjYBO1234567890abcdefghijk"
FAKE_SK = "sk_" + "live_abcdef123456"


@pytest.mark.parametrize("raw", [
    "HTTPStatusError(\"Client error '403 Forbidden' for url 'https://www.googleapis.com/youtube/v3/search?part=snippet&key=" + FAKE_G + "&q=x'\")",
    "headers={'x-api-key': '" + FAKE_SK + "'} Bearer AAAAAAAAAAAAAAAAAAAAAMLheAAAAAAA0%2BuSeid",
    "graph.facebook.com/v19.0/123?access_token=" + FAKE_FB,
])
def test_sanitize_never_leaks_secrets(raw):
    s = cc.sanitize_error(raw)
    for secret in (FAKE_G[:17], FAKE_SK[:14], "AAAAAAAAAAAAAAAAAAAAAMLhe", FAKE_FB[:14]):
        assert secret not in s


def test_status_classifies_tools(site, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "dummy")
    monkeypatch.setenv("SCRAPECREATORS_API_KEY", "dummy")
    _cfg(site, {"platforms": {"x": False}})
    runs = [{"run_id": 9, "tool": "x_sc", "at": "2026-12-10T17:30:07+00:00", "status": "failed", "fetched": 0, "inserted": 0,
             "duplicates": 0, "error": "HTTPStatusError(\"Client error '402 Payment Required' for url 'https://api.scrapecreators.com/v1/x?handle=a'\")"},
            {"run_id": 8, "tool": "youtube", "at": "2026-12-10T17:29:56+00:00", "status": "success", "fetched": 30, "inserted": 4, "duplicates": 0, "error": None}]
    st = cc.build_status(runs, {"phase": "analisis"}, 1765400000.0)
    by = {t["id"]: t for t in st["tools"]}
    assert by["youtube"]["state"] == "ok" and by["x_sc"]["state"] == "gagal"
    assert by["x_sc"]["last"]["problem"].startswith("Kredit/saldo habis")
    assert by["x"]["state"] == "nonaktif" and by["facebook"]["state"] == "belum_dikonfigurasi"
    assert by["instagram_sc"]["state"] == "belum_berjalan" and st["worker"]["phase"] == "analisis"
    assert {t["category"] for t in st["tools"]} == {"open_source", "api_resmi", "berbayar"}
    assert "dummy" not in json.dumps(st)


def _build(tmp_path, *extra):
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    out = tmp_path / "site"
    subprocess.run([sys.executable, str(root / "scripts" / "build_static_site.py"), "--data", str(root / "exports"), "--out", str(out), *extra],
                   check=True, capture_output=True)
    return out


def test_build_includes_crawl_menu_only_where_allowed(tmp_path):
    php = _build(tmp_path / "a")
    app = (php / "private" / "app.html").read_text(encoding="utf-8")
    assert "<!--ADMIN_CRAWL_NAV:BEGIN-->" in app and 'data-tab="crawl"' in app and (php / "crawl_config.php").exists()
    meta = json.loads((php / "private" / "crawl_meta.json").read_text(encoding="utf-8"))
    assert "terorisme" in meta["core_terms"] and {t["id"] for t in meta["tools"]} >= {"web", "youtube", "x_sc"}
    static = _build(tmp_path / "b", "--mode", "static")
    assert 'data-tab="crawl"' not in (static / "index.html").read_text(encoding="utf-8")  # situs statis publik: tanpa menu admin
    demo = _build(tmp_path / "c", "--mode", "static", "--crawl-demo")
    assert 'data-tab="crawl"' in (demo / "index.html").read_text(encoding="utf-8")
    d = json.loads((demo / "data" / "crawl_demo.json").read_text(encoding="utf-8"))
    assert d["demo"] and d["can_edit"] is False and d["status"]["runs"]


def test_exclusion_applies_to_platforms_without_boolean_query(site, monkeypatch):
    _cfg(site, {"exclude_terms": ["sinetron"]})
    x = cc.excluded_predicate()
    assert x("ulasan SINETRON baru") and not x("berita terorisme")


def test_meta_dictionary_roles():
    from drno.crawl_control import dictionary, meta
    d = dictionary()
    roles = {t["term"]: t["role"] for t in d["terms"]}
    assert roles["thaghut"] == "inti" and roles["jihad"] == "pembanding" and roles["demokrasi"] == "luas"
    assert len(d["versions"]) == 2 and len(roles) == len(meta()["core_terms"])
    assert all(t["groups"] for t in d["terms"])

"""Tab Ego-network: tidak ikut build kecuali diminta; data ego tidak masuk manifest; mode static ditolak."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_static_site.py"
DATA = ROOT / "exports"


def build(out, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), "--data", str(DATA), "--out", str(out), *extra],
                          capture_output=True, text=True)


def test_ego_mati_secara_bawaan(tmp_path):
    r = build(tmp_path / "s", "--mode", "php")
    assert r.returncode == 0, r.stderr
    html = (tmp_path / "s" / "private" / "app.html").read_text(encoding="utf-8")
    assert 'id="ego"' not in html and "EGO_" not in html
    assert not list((tmp_path / "s" / "data").glob("ego_*"))


def test_ego_sample_php_tidak_masuk_manifest(tmp_path):
    r = build(tmp_path / "s", "--mode", "php", "--ego", "sample")
    assert r.returncode == 0, r.stderr
    out = tmp_path / "s"
    assert 'id="ego"' in (out / "private" / "app.html").read_text(encoding="utf-8")
    assert {p.name for p in (out / "data").glob("ego_*")} == {"ego_alters.csv", "ego_ties.csv", "ego_altertie.csv", "ego_meta.json",
                                                              "ego_group_metrics.csv", "ego_group_informan.csv", "ego_pola.json"}
    assert not list((out / "data").glob("ego_kom*"))  # Komunitas DRNO tidak pernah ikut build server
    ids = {d["id"] for d in json.loads((out / "data" / "manifest.json").read_text())["datasets"]}
    assert not any(i.startswith("ego") for i in ids)


def test_ego_static_ditolak_tanpa_izin(tmp_path):
    r = build(tmp_path / "s", "--mode", "static", "--ego", "sample")
    assert r.returncode != 0 and "login" in (r.stderr + r.stdout)
    assert build(tmp_path / "t", "--mode", "static", "--ego", "sample", "--allow-ego-static").returncode == 0


def test_ego_folder_tidak_lengkap_ditolak(tmp_path):
    (tmp_path / "kosong").mkdir()
    r = build(tmp_path / "s", "--mode", "php", "--ego", str(tmp_path / "kosong"))
    assert r.returncode != 0

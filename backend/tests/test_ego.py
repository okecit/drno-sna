import json
import subprocess
import sys
from pathlib import Path

import pytest

from drno import ego

ROOT = Path(__file__).resolve().parents[2]


def test_metrics_basic():
    ties = [{"alter": a, "medium": m, "frekuensi": "3", "kedekatan": "3", "kepercayaan": "3", "sepaham": s}
            for a, m, s in [("A", "Luring", "1"), ("B", "Daring", "1"), ("C", "Daring + luring", "0"), ("D", "Luring", "0")]]
    m = ego.metrics(ties, [("A", "B")])
    assert m["alter"] == 4 and m["density"] == round(1 / 6, 4)
    assert m["ei"] == 0 and m["pct_daring"] == 50 and m["pct_campuran"] == 25
    # 5 pasangan tidak terhubung; A-B terhubung. Tidak ada alter bersama -> tiap pasangan 1
    assert m["betw"] == 5


def test_betweenness_shared_neighbour():
    pairs = {frozenset(p) for p in [("A", "C"), ("B", "C")]}
    assert ego.ego_betweenness(["A", "B", "C"], pairs) == 0.5  # A-B: jalur lewat ego dan lewat C


def test_wilson():
    lo, hi = ego.wilson(11, 13)
    assert 0.57 < lo < 0.59 and 0.95 < hi < 0.97


def test_rule_parse_and_match():
    c = ego.parse_rule("pct_daring:T2-T1>=30;pct_sepaham:T2>=65")
    pp = {"T1": {"pct_daring": 10, "pct_sepaham": 50}, "T2": {"pct_daring": 45, "pct_sepaham": 70}}
    assert ego.match_rule(c, pp)
    pp["T2"]["pct_sepaham"] = 60
    assert not ego.match_rule(c, pp)
    with pytest.raises(ValueError):
        ego.parse_rule("nama_akun:T2>=1")


def test_build_sample_and_hash(tmp_path):
    info = ego.build(ROOT / "deploy" / "ego-sample", tmp_path)
    assert info == {"individu": True, "kelompok": True, "pola": True, "komunitas": False}
    assert not (tmp_path / "ego_komunitas.json").exists()  # komunitas hanya bila diminta (lokal)
    pola = json.loads((tmp_path / "ego_pola.json").read_text(encoding="utf-8"))
    assert pola["sha256"] == pola["sha256_now"] == ego.rules_hash(pola["patterns"])
    assert "P1" in (tmp_path / "ego_group_informan.csv").read_text(encoding="utf-8").splitlines()[0]


def test_komunitas_no_accounts(tmp_path):
    ego.build(ROOT / "deploy" / "ego-sample", tmp_path, include_komunitas=True)
    raw = (tmp_path / "ego_komunitas.json").read_text(encoding="utf-8")
    k = json.loads(raw)
    assert k["rows"][-1]["komunitas"] == "TANPA TAUTAN DOMINAN"
    assert '"alter"' not in raw and '"informan": "I' not in raw  # hanya ringkasan komunitas
    for r in k["rows"]:
        if r["status"] == "Kandidat dua sumber":
            assert r["penghantar"] >= 2 and r["sinyal"] == "ya"


def test_build_refuses_komunitas_without_local_flag(tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_static_site.py"), "--data", str(ROOT / "exports"),
                        "--out", str(tmp_path / "o"), "--ego", "sample", "--ego-komunitas"], capture_output=True, text=True)
    assert r.returncode != 0 and "khusus lokal" in (r.stderr + r.stdout)


def test_worker_syncs_ego_json():
    # sync_site dulu hanya menyalin data/*.csv sehingga ego_meta.json/ego_pola.json tidak sampai ke situs
    assert 'data/ego_*.json' in (ROOT / "deploy/vps/worker_loop.sh").read_text(encoding="utf-8")


def test_server_scripts_never_enable_komunitas():
    for f in ["deploy/vps/worker_loop.sh", "deploy/vps/drno.sh"]:
        p = ROOT / f
        if p.exists():
            assert "ego-komunitas" not in p.read_text(encoding="utf-8")

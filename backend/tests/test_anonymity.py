import json
from pathlib import Path

from drno import anonymity as an
from drno.collectors.base import Collector, JobConfig
from drno.collectors.x_api import XCollector
from drno.storage import JsonlStore

ROOT = Path(__file__).resolve().parents[2]


def test_classes():
    assert an.assess({"handle": "budi_santoso", "name": "Budi Santoso", "default_photo": False})["anon_class"] == "tidak_ada_tanda"
    assert an.assess({"handle": "user83920471", "name": "", "default_photo": True})["anon_class"] == "anonim"
    assert an.assess({"handle": "xkcdqwrtzp", "name": "Rina", "default_photo": False})["anon_class"] == "tersamar"
    assert an.assess({"handle": "kominfo", "name": "Kominfo", "verified": True, "default_photo": True})["anon_class"] == "terverifikasi"
    assert an.assess({"handle": "abc"})["anon_class"] == "tidak_diketahui"  # hanya 1 ciri terukur


def test_new_account_and_month_rounding():
    r = an.assess({"handle": "a1", "name": "A", "default_photo": False, "created_at": "2026-11-20T08:00:00Z"}, "2026-12-10T00:00:00Z")
    assert r["akun_baru"] is True and "akun_baru" in r["anon_signals"] and r["account_created_month"] == "2026-11-01"
    old = an.assess({"handle": "a1", "name": "A", "created_at": "Wed Oct 10 20:19:24 +0000 2018"}, "2026-12-10T00:00:00Z")
    assert old["akun_baru"] is False and old["account_created_month"] == "2018-10-01"


def test_assess_never_returns_raw_identity():
    r = an.assess({"handle": "rahasia_handle", "name": "Nama Asli Orang", "default_photo": False})
    assert "rahasia" not in json.dumps(r) and "Nama Asli" not in json.dumps(r)


class _Fake(Collector):
    platform = "x"

    def fetch(self, job):
        yield {"id": "1", "author": "42", "ts": "2026-12-01T00:00:00Z", "text": "teks uji",
               "_profile": {"handle": "user99887766", "name": "", "default_photo": True}}

    def to_record(self, raw, job, matched):
        return self.base_record(native_post_id=raw["id"], native_author_id=raw["author"], ts=raw["ts"], text=raw["text"],
                                url=None, job=job, matched=matched)


def test_collector_attaches_only_derived_traits(tmp_path, monkeypatch):
    monkeypatch.setenv("DRNO_PSEUDONYM_KEY", "k" * 40)
    job = JobConfig("x", "uji", "2026-12-01", "2026-12-02", legal_basis="uji")
    recs, _, rep = _Fake().run(job, lambda t: True, lambda t: [])
    assert rep.status == "success" and recs[0]["anon_class"] == "anonim"
    assert "_profile" not in recs[0] and "user99887766" not in json.dumps(recs[0])
    st = JsonlStore(str(tmp_path))
    st.save(recs, [], rep, job)
    assert st.load_author_traits()[recs[0]["author_id_pseudonym"]]["anon_class"] == "anonim"
    assert "user99887766" not in (tmp_path / "author_traits.jsonl").read_text(encoding="utf-8")


def test_x_profile_parsing():
    p = XCollector.profile({"username": "u", "name": "N", "verified": False, "created_at": "2020-01-01T00:00:00.000Z",
                            "profile_image_url": "https://pbs.twimg.com/sticky/default_profile_images/default_profile_normal.png"})
    assert p["default_photo"] is True and XCollector.profile(None) is None


def test_summary_and_network_are_aggregate():
    posts = [{"post_id": f"p{i}", "platform": "x", "author_id_pseudonym": f"x_{i % 4}", "keyword_matched": ["t"] if i % 2 else [],
              "stance": "menolak" if i % 3 == 0 else "netral", "on_topic": i < 6} for i in range(8)]
    traits = {"x_0": {"anon_class": "anonim"}, "x_1": {"anon_class": "tidak_ada_tanda", "akun_baru": True}}
    rows = an.summary(posts, [p for p in posts if p["on_topic"]], traits, {"t"})
    s = {r["kelas"]: r for r in rows if r["platform"] == "semua"}
    assert s["anonim"]["akun_topik"] == 1 and s["tidak_diketahui"]["akun_topik"] == 2
    assert sum(r["unggahan_topik"] for r in s.values()) == 6
    assert all("x_" not in json.dumps(r) for r in rows)
    net = an.network({"x_0": {"degree": 1, "betweenness": 0.5}, "x_1": {"degree": 2, "betweenness": 0.1}}, traits)
    assert {r["kelas"] for r in net} == {"anonim", "tidak_ada_tanda"}


def test_agreement_kappa():
    rows = [{"kelas_otomatis": a, "penilaian_peneliti": b} for a, b in
            [("anonim", "anonim"), ("anonim", "tersamar"), ("tersamar", "tersamar"), ("tidak_ada_tanda", "tidak_ada_tanda"), ("anonim", "")]]
    r = an.agreement(rows)
    assert r["dinilai"] == 4 and r["akurasi"] == 0.75 and 0 < r["kappa"] < 1


def test_validation_file_never_published():
    src = (ROOT / "scripts" / "build_static_site.py").read_text(encoding="utf-8")
    assert '"anon_validation.csv"' in src.split("NEVER_PUBLISH")[1].split("\n")[0]
    assert '"anonymity", "anonymity_network"' in src


def test_name_equal_to_handle_is_not_a_hiding_signal():
    assert "tanpa_nama_tampilan" not in an.assess({"handle": "budi_santoso", "name": "Budi Santoso"})["anon_signals"]
    assert "tanpa_nama_tampilan" in an.assess({"handle": "budi", "name": "🔥🔥"})["anon_signals"]


def test_entities_carry_anon_class_for_accounts_only():
    from drno import explorer
    posts = [{"post_id": "1", "platform": "x", "timestamp": "2026-12-01", "author_id_pseudonym": "x_aaa", "keyword_matched": []},
             {"post_id": "2", "platform": "x", "timestamp": "2026-12-01", "author_id_pseudonym": "x_bbb", "keyword_matched": []},
             {"post_id": "3", "platform": "news", "timestamp": "2026-12-01", "author_id_pseudonym": "media:ANTARA", "keyword_matched": []}]
    rows = {r["entity_id"]: r for r in explorer.entities(posts, [], {}, set(), traits={"x_aaa": {"anon_class": "anonim"}})}
    assert rows["x_aaa"]["anon_class"] == "anonim" and rows["x_bbb"]["anon_class"] == "tidak_diketahui"
    assert rows["media:ANTARA"]["anon_class"] == ""


def test_page_review_php_exposes_only_rejected_counts():
    import pathlib
    php = (pathlib.Path(__file__).resolve().parents[2] / "deploy/static-site/php/page_review.php").read_text(encoding="utf-8")
    body = php.split("function pr_rejected()")[1].split("function pr_out")[0]
    assert "'pid'" not in body and "$k" not in body  # hanya hitungan per jenis, tanpa pseudonim


def test_platform_summary_keeps_filtered_platforms(tmp_path):
    import csv
    from drno.analyze import export_dashboard
    from drno.synthetic import generate
    d = generate(seed=7)
    for p in d["posts"]:
        if p["platform"] == "facebook":
            p["text"], p["keyword_matched"], p["reply_to"] = "doa pagi dan kajian fiqih", [], None
    export_dashboard(d["posts"], d["interactions"], str(tmp_path), mode="synthetic", relevance="topic")
    rows = {r["platform"]: r for r in csv.DictReader(open(tmp_path / "platform_summary.csv", encoding="utf-8"))}
    assert rows["facebook"]["posts"] == "0" and int(rows["facebook"]["off_topic"]) > 0
    assert int(rows["facebook"]["collected"]) == int(rows["facebook"]["off_topic"])

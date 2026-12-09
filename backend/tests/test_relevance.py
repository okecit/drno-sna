"""Relevansi data crawling: unggahan di luar topik tidak boleh ikut dihitung di dashboard."""
import csv
import json

from drno.analyze import export_dashboard
from drno.discovery import STOPWORDS, associated_terms
from drno.keywords import GENERIC_FORMAL, KeywordDictionary, load_review, mark_on_topic


def post(pid, text, kd, reply_to=None, author="u1"):
    return {"post_id": pid, "platform": "facebook", "timestamp": "2026-10-19T00:00:00Z", "text": text, "url": "",
            "author_id_pseudonym": author, "language": "id", "keyword_matched": kd.match(text), "reply_to": reply_to,
            "repost_of": None, "engagement_count": 0, "source_method": "t", "is_synthetic": False}


def test_core_terms_exclude_baseline_and_broad_terms():
    core = KeywordDictionary.baseline().core_terms()
    assert {"terorisme", "radikalisasi", "thaghut", "isis"} <= core
    assert not ({"hijrah", "dakwah", "jihad", "toleransi", "demokrasi"} & core)  # pembanding / terlalu luas


def test_on_topic_by_own_term_and_by_conversation():
    kd = KeywordDictionary.baseline()
    posts = [
        post("facebook:1", "Densus tangkap jaringan terorisme", kd),
        post("facebook:2", "setuju sekali", kd, reply_to="facebook:1"),            # komentar pada posting di topik
        post("facebook:3", "betul", kd, reply_to="facebook:2"),                    # balasan atas komentar itu
        post("facebook:4", "promo diskon akhir tahun", kd),                        # posting lain di luar topik
        post("facebook:5", "mantap kak", kd, reply_to="facebook:4"),               # komentar di posting luar topik
        post("facebook:6", "kajian hijrah malam ini", kd),                         # hanya istilah pembanding
    ]
    mark_on_topic(posts, kd.core_terms())
    got = {p["post_id"]: (p["on_topic"], p["topic_via"]) for p in posts}
    assert got["facebook:1"] == (True, "sendiri")
    assert got["facebook:2"] == (True, "percakapan")
    assert got["facebook:3"] == (True, "percakapan")
    assert got["facebook:4"] == (False, "")
    assert got["facebook:5"] == (False, "")
    assert got["facebook:6"] == (False, "")


def test_generic_news_words_are_stopwords_and_cannot_be_accepted(tmp_path):
    assert {"memberikan", "memiliki", "seluruh", "kembali", "anggota", "menyatakan"} <= GENERIC_FORMAL <= STOPWORDS
    f = tmp_path / "review.json"
    f.write_text(json.dumps({"decisions": [{"term": "seluruh", "decision": "accept", "group": "jaringan_ekstrem"},
                                           {"term": "thogutiyah", "decision": "accept", "group": "ideologis"}]}))
    accepted, _ = load_review(str(f))
    assert "seluruh" not in accepted and accepted == {"thogutiyah": "ideologis"}


def test_associated_terms_drops_ubiquitous_words_in_large_corpus():
    kd = KeywordDictionary.baseline()
    texts = (["thaghut gaya bahasa umum"] * 40 + ["gaya bahasa umum resep nasi goreng"] * 260 + ["thaghut kafir dikufuri harus"] * 12)
    posts = [{"text": t, "platform": "facebook", "timestamp": "2026-10-30T00:00:00Z", "keyword_matched": kd.match(t)} for t in texts]
    terms = {r["term"] for r in associated_terms(posts, kd)}
    assert "dikufuri" in terms
    assert "umum" not in terms and "bahasa" not in terms  # ada di > 15% unggahan


def read(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_export_topic_counts_only_on_topic_and_reports_off_topic(tmp_path):
    kd = KeywordDictionary.baseline()
    posts = [post("facebook:1", "Densus tangkap jaringan terorisme", kd, author="page:A"),
             post("facebook:2", "setuju sekali", kd, reply_to="facebook:1", author="u2")]
    posts += [post(f"facebook:x{i}", "promo diskon akhir tahun", kd, author="page:B") for i in range(8)]
    inter = [{"source": "u2", "target": "page:A", "type": "comment", "post_id": "facebook:2", "timestamp": "2026-10-19T00:00:00Z", "platform": "facebook"},
             {"source": "u3", "target": "page:B", "type": "comment", "post_id": "facebook:x0", "timestamp": "2026-10-19T00:00:00Z", "platform": "facebook"}]

    res = export_dashboard([dict(p) for p in posts], list(inter), tmp_path / "topic", "real", relevance="topic")
    assert res["posts"] == 2 and res["interactions"] == 1
    ov = read(tmp_path / "topic" / "overview.csv")[0]
    assert (ov["total_posts"], ov["total_collected"], ov["off_topic_posts"], ov["relevance"]) == ("2", "10", "8", "topic")
    assert float(ov["off_topic_share"]) == 0.8
    assert sum(int(r["posts"]) for r in read(tmp_path / "topic" / "context_counts.csv")) == 2

    res_all = export_dashboard([dict(p) for p in posts], list(inter), tmp_path / "all", "real")  # perilaku lama tetap
    assert res_all["posts"] == 10
    ov_all = read(tmp_path / "all" / "overview.csv")[0]
    assert (ov_all["total_posts"], ov_all["off_topic_posts"], ov_all["relevance"]) == ("10", "8", "all")

import json
import os

import httpx

os.environ.setdefault("DRNO_PSEUDONYM_KEY", "k" * 40)

from drno.collectors.apify_fb import ApifyFacebookCollector
from drno.collectors.base import JobConfig
from drno.page_discovery import ApifyPageDiscovery, discover

POSTS = [{"postId": "111", "url": "https://www.facebook.com/lembagacontoh/posts/111", "time": "2026-12-05T10:00:00.000Z",
          "text": "Pemerintah thaghut dan demokrasi syirik", "likes": 10, "comments": 3, "shares": 1,
          "pageName": "lembagacontoh", "user": {"id": "900", "name": "Lembaga Contoh"}, "facebookUrl": "https://www.facebook.com/lembagacontoh"}]
COMMENTS = [
    {"facebookUrl": "https://www.facebook.com/lembagacontoh/posts/111", "commentId": "Y29tbWVudDox", "id": "501", "date": "2026-12-05T11:00:00.000Z",
     "text": "setuju", "profileId": "7001", "profileName": "Budi Rahasia", "profileUrl": "https://www.facebook.com/budi.rahasia", "likesCount": "4",
     "threadingDepth": 0},
    {"facebookUrl": "https://www.facebook.com/lembagacontoh/posts/111", "commentId": "Y29tbWVudDoy", "id": "502", "date": "2026-12-05T12:00:00.000Z",
     "text": "tidak setuju", "profileId": "7002", "profileName": "Ani Rahasia", "profileUrl": "https://www.facebook.com/profile.php?id=7002",
     "likesCount": "1", "replyToCommentId": "Y29tbWVudDox", "threadingDepth": 1},
]


def _transport(seen, datasets):
    def handler(req):
        seen.append((req.method, req.url.path, dict(req.url.params), req.headers.get("authorization")))
        if req.method == "POST" and req.url.path.endswith("/runs"):
            actor = req.url.path.split("/")[3]
            seen.append(("input", actor, json.loads(req.content)))
            return httpx.Response(201, json={"data": {"id": f"run-{actor}", "status": "SUCCEEDED", "defaultDatasetId": actor}})
        if "/datasets/" in req.url.path:
            return httpx.Response(200, json=datasets[req.url.path.split("/")[3]])
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def _job():
    return JobConfig(platform="facebook_apify", query="x", date_from="2026-12-01", date_to="2026-12-11", legal_basis="uji")


def test_apify_collector_maps_posts_comments_and_threads():
    seen = []
    col = ApifyFacebookCollector(token="tok", pages=["https://www.facebook.com/lembagacontoh/"],
                                 transport=_transport(seen, {"apify~facebook-posts-scraper": POSTS, "apify~facebook-comments-scraper": COMMENTS}))
    recs, inter, rep = col.run(_job(), lambda t: True, lambda t: [])
    assert rep.status == "success" and len(recs) == 3
    post = next(r for r in recs if r["post_id"] == "facebook:111")
    assert post["author_id_pseudonym"] == "page:lembagacontoh" and post["source_method"] == "apify"
    c1, c2 = (next(r for r in recs if r["post_id"] == f"facebook:{k}") for k in ("Y29tbWVudDox", "Y29tbWVudDoy"))
    assert c1["reply_to"] == "facebook:111" and c2["reply_to"] == "facebook:Y29tbWVudDox"
    types = sorted((i["type"], i["target"]) for i in inter)
    assert types == sorted([("comment", "page:lembagacontoh"), ("comment_reply", c1["author_id_pseudonym"])])
    dump = json.dumps(recs)
    assert "Budi Rahasia" not in dump and "budi.rahasia" not in dump and "7001" not in dump  # identitas hanya lewat HMAC
    # token di header, bukan URL; batas biaya & tanggal diteruskan
    assert all("tok" not in json.dumps(p) for _, _, p, _ in [s for s in seen if s[0] in ("GET", "POST")])
    assert any(a == "Bearer tok" for m, _, _, a in seen if m in ("GET", "POST"))
    inputs = {s[1]: s[2] for s in seen if s[0] == "input"}
    assert inputs["apify~facebook-posts-scraper"]["onlyPostsNewerThan"] == "2026-12-01"
    assert inputs["apify~facebook-comments-scraper"]["startUrls"] == [{"url": POSTS[0]["url"]}]
    assert any(p.get("maxTotalChargeUsd") for m, path, p, _ in seen if m == "POST")


def test_apify_discovery_pages_only_and_rejected_without_identity(tmp_path, monkeypatch):
    # Bentuk nyata mode "pages": hanya id/nama/url (tanpa pengikut & posting); profile.php?id= = Page tanpa nama pengguna
    S = "https://www.facebook.com/search/pages?q=hukum%20thaghut"
    items = [
        {"facebookUrl": S, "id": "1001", "name": "Page Takfiri", "url": "https://www.facebook.com/PageTakfiri", "isVerified": False},
        {"facebookUrl": S, "id": "1002", "name": "Page Baru", "url": "https://www.facebook.com/profile.php?id=1002", "isVerified": False},
        {"facebookUrl": S, "id": "1003", "name": "Page Netral", "url": "https://www.facebook.com/PageNetral"},
        {"facebookUrl": S, "id": "1004", "name": "Page Kecil", "url": "https://www.facebook.com/PageKecil", "followers": 200},
        {"facebookUrl": S, "url": "https://www.facebook.com/orang.biasa", "name": "Orang Biasa", "personalProfile": {"id": "1"}, "id": "8888"},
    ]
    posts = [{"inputUrl": "https://www.facebook.com/PageTakfiri", "text": "pemerintah thogut wajib dijauhi"},
             {"inputUrl": "https://www.facebook.com/PageTakfiri", "text": "doa pagi"},
             {"inputUrl": "https://www.facebook.com/profile.php?id=1002", "text": "demokrasi syirik, hukum thaghut"},
             {"inputUrl": "https://www.facebook.com/PageNetral", "text": "kajian fiqih"}]
    seen = []
    monkeypatch.setenv("FB_SC_PAGES", "")
    monkeypatch.delenv("DRNO_PAGE_MIN_FOLLOWERS", raising=False)
    cand, rev, rej = tmp_path / "c.json", tmp_path / "r.json", tmp_path / "x.json"
    res = discover(str(cand), str(rev), str(rej), token="tok", queries=['"hukum thaghut"'],
                   transport=_transport(seen, {"apify~facebook-search-scraper": items, "apify~facebook-posts-scraper": posts}))
    inputs = {s[1]: s[2] for s in seen if s[0] == "input"}
    assert inputs["apify~facebook-search-scraper"]["searchType"] == "pages"
    assert {"url": "https://www.facebook.com/profile.php?id=1002"} in inputs["apify~facebook-posts-scraper"]["startUrls"]
    got = {c["handle"]: c for c in json.loads(cand.read_text(encoding="utf-8"))["candidates"]}
    assert set(got) == {"PageTakfiri", "1002"} and got["1002"]["url"].endswith("profile.php?id=1002")
    assert got["PageTakfiri"]["followers_known"] is False  # pengikut tak diketahui: tidak ditolak, ditandai
    raw = rej.read_text(encoding="utf-8")
    assert "orang.biasa" not in raw and "Orang Biasa" not in raw and "PageKecil" not in raw
    assert sorted(i["jenis"] for i in json.loads(raw)["items"].values()) == ["nada_lain", "page_kecil", "profil_pribadi"]
    assert res["new_candidates"] == 2
    assert isinstance(ApifyPageDiscovery(token="t", transport=_transport([], {})), ApifyPageDiscovery)


def test_page_url_and_handle_roundtrip():
    from drno.collectors.scrapecreators_fb import page_handle, page_url
    assert page_url("1002") == "https://www.facebook.com/profile.php?id=1002" and page_handle(page_url("1002")) == "1002"
    assert page_url("bnptri") == "https://www.facebook.com/bnptri" and page_handle("https://www.facebook.com/bnptri/") == "bnptri"


def test_people_urls_are_pages_and_evaluated_pages_skipped(tmp_path, monkeypatch):
    S = "https://www.facebook.com/search/pages?q=hukum%20thaghut"
    items = [{"facebookUrl": S, "id": "61550000000001", "name": "Page A", "url": "https://www.facebook.com/people/Page-A/61550000000001/"},
             {"facebookUrl": S, "id": "61550000000002", "name": "Page B", "url": "https://www.facebook.com/people/Page-B/61550000000002/"}]
    posts = [{"inputUrl": "https://www.facebook.com/profile.php?id=61550000000001", "text": "hukum thaghut"},
             {"inputUrl": "https://www.facebook.com/profile.php?id=61550000000002", "text": "resep kue"}]
    monkeypatch.setenv("FB_SC_PAGES", "")
    cand, rev, rej = tmp_path / "c.json", tmp_path / "r.json", tmp_path / "x.json"
    ds = {"apify~facebook-search-scraper": items, "apify~facebook-posts-scraper": posts}
    discover(str(cand), str(rev), str(rej), token="t", queries=['"hukum thaghut"'], transport=_transport([], ds))
    assert [c["handle"] for c in json.loads(cand.read_text(encoding="utf-8"))["candidates"]] == ["61550000000001"]
    assert [i["jenis"] for i in json.loads(rej.read_text(encoding="utf-8"))["items"].values()] == ["nada_lain"]
    seen = []
    discover(str(cand), str(rev), str(rej), token="t", queries=['"hukum thaghut"'], transport=_transport(seen, ds))
    assert not [s for s in seen if s[0] == "input" and s[1] == "apify~facebook-posts-scraper"]  # tidak dinilai ulang


def test_search_collector_pseudonymizes_all_authors_and_excludes_pages(monkeypatch):
    from drno.collectors.apify_fb import ApifyFacebookSearchCollector
    monkeypatch.setenv("DRNO_FB_EXCLUDE_PAGES", "https://www.facebook.com/FK.FatwaKehidupan")
    found = [
        {"postId": "501", "url": "https://www.facebook.com/budi.orang/posts/501", "time": "2026-12-10T05:00:00.000Z",
         "user": {"id": "100071", "name": "Budi Orang"}, "text": "pemerintah thaghut", "likes": 2, "comments": 1, "shares": 0},
        {"postId": "502", "url": "https://www.facebook.com/FK.FatwaKehidupan/posts/502", "time": "2026-12-10T05:00:00.000Z",
         "user": {"id": "200", "name": "FK"}, "text": "takfir", "comments": 3},
        {"postId": "501", "url": "https://www.facebook.com/budi.orang/posts/501", "time": "2026-12-10T05:00:00.000Z",
         "user": {"id": "100071", "name": "Budi Orang"}, "text": "pemerintah thaghut", "comments": 1},
    ]
    comments = [{"facebookUrl": "https://www.facebook.com/budi.orang/posts/501", "commentId": "c1", "date": "2026-12-10T06:00:00.000Z",
                 "text": "setuju", "profileId": "300", "profileName": "Ani"}]
    seen = []
    col = ApifyFacebookSearchCollector(token="tok", terms=["thaghut", "takfir"],
                                       transport=_transport(seen, {"apify~facebook-search-scraper": found, "apify~facebook-comments-scraper": comments}))
    recs, inter, rep = col.run(_job(), lambda t: True, lambda t: [])
    assert rep.status == "success"
    ids = sorted(r["post_id"] for r in recs)
    assert ids == ["facebook:501", "facebook:c1"] and col.skipped_excluded == 2  # FK dibuang di kedua run istilah
    post = next(r for r in recs if r["post_id"] == "facebook:501")
    assert post["author_id_pseudonym"].startswith("fa_") and post["source_method"] == "apify_search"
    raw = json.dumps(recs + inter, default=str)
    assert "Budi Orang" not in raw and "100071" not in raw and "Ani" not in raw and "FatwaKehidupan" not in raw
    searches = [s[2] for s in seen if s[0] == "input" and s[1] == "apify~facebook-search-scraper"]
    assert [s["categories"] for s in searches] == [["thaghut"], ["takfir"]] and {s["searchType"] for s in searches} == {"posts"}
    assert [(i["target"], i["type"]) for i in inter] == [(post["author_id_pseudonym"], "comment")]  # komentar -> penulis posting


def test_page_collector_skips_excluded_and_ignores_sc_pages(monkeypatch):
    import pytest
    from drno.collectors.base import NotConfigured
    monkeypatch.setenv("FB_SC_PAGES", "https://www.facebook.com/FK.FatwaKehidupan")
    monkeypatch.setenv("FB_APIFY_PAGES", "")
    monkeypatch.setenv("DRNO_PAGE_REVIEW", "tidak-ada.json")
    with pytest.raises(NotConfigured):
        ApifyFacebookCollector(token="tok")
    monkeypatch.setenv("DRNO_FB_EXCLUDE_PAGES", "FK.FatwaKehidupan")
    with pytest.raises(NotConfigured):
        ApifyFacebookCollector(token="tok", pages=["https://www.facebook.com/FK.FatwaKehidupan/"])


def test_search_terms_default_groups(monkeypatch):
    from drno.collectors.apify_fb import search_terms
    monkeypatch.delenv("DRNO_APIFY_FB_SEARCH_GROUPS", raising=False)
    monkeypatch.delenv("DRNO_APIFY_FB_SEARCH_EXTRA", raising=False)
    monkeypatch.setenv("DRNO_APIFY_FB_SEARCH_SKIP", "negara islam indonesia")
    t = search_terms()
    assert {"thaghut", "takfir", "isis", "bom bunuh diri", "mujahidin indonesia timur"} <= set(t)
    assert {"negara islam", "khilafah", "daulah"} <= set(t)
    assert "negara islam indonesia" not in t and "jihad" not in t and "radikalisasi" not in t and "demokrasi" not in t


def test_search_terms_ignore_reviewed_hidden_terms_and_budget_holds(tmp_path, monkeypatch):
    from drno.collectors.apify_fb import ApifyFacebookSearchCollector, search_terms
    rev = tmp_path / "kr.json"
    rev.write_text(json.dumps({"decisions": [{"term": "kapolri", "group": "ideologis", "decision": "accept"}]}), encoding="utf-8")
    monkeypatch.setenv("DRNO_KEYWORD_REVIEW", str(rev))
    assert "kapolri" not in search_terms()
    # usageTotalUsd kosong -> taksiran dipakai; 0,10 cukup untuk 3 run x 0,025, sisanya dilewati
    found = [{"postId": "1", "url": "https://www.facebook.com/a/posts/1", "time": "2026-12-10T05:00:00.000Z", "user": {"id": "9"}, "text": "x"}]
    col = ApifyFacebookSearchCollector(token="t", terms=[f"t{i}" for i in range(8)], per_term=4, max_usd=0.10,
                                       transport=_transport([], {"apify~facebook-search-scraper": found, "apify~facebook-comments-scraper": []}))
    col.run(_job(), lambda t: True, lambda t: [])
    assert len([r for r in col.client.runs if r["actor"] == "apify/facebook-search-scraper"]) <= 4 and col.skipped_terms

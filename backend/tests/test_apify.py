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
    items = [
        {"facebookUrl": "https://www.facebook.com/search/pages?q=hukum%20thaghut", "pageUrl": "https://www.facebook.com/PageTakfiri", "title": "Page Takfiri",
         "followers": 5000, "categories": ["Komunitas"], "posts": [{"text": "pemerintah thogut wajib dijauhi"}, {"text": "doa pagi"}]},
        {"facebookUrl": "https://www.facebook.com/search/pages?q=hukum%20thaghut", "pageUrl": "https://www.facebook.com/PageKecil", "title": "Page Kecil",
         "followers": 200, "posts": [{"text": "thaghut"}]},
        {"facebookUrl": "https://www.facebook.com/search/pages?q=hukum%20thaghut", "url": "https://www.facebook.com/orang.biasa", "name": "Orang Biasa",
         "personalProfile": {"id": "1"}, "id": "8888"},
    ]
    seen = []
    monkeypatch.setenv("FB_SC_PAGES", "")
    monkeypatch.delenv("DRNO_PAGE_MIN_FOLLOWERS", raising=False)
    cand, rev, rej = tmp_path / "c.json", tmp_path / "r.json", tmp_path / "x.json"
    res = discover(str(cand), str(rev), str(rej), token="tok", transport=_transport(seen, {"apify~facebook-search-scraper": items}),
                   queries=['"hukum thaghut"'])
    inp = next(s[2] for s in seen if s[0] == "input")
    assert inp["searchType"] == "pages" and inp["categories"] == ["hukum thaghut"]
    assert [c["handle"] for c in json.loads(cand.read_text(encoding="utf-8"))["candidates"]] == ["PageTakfiri"]
    raw = rej.read_text(encoding="utf-8")
    assert "orang.biasa" not in raw and "Orang Biasa" not in raw and "PageKecil" not in raw
    assert sorted(i["jenis"] for i in json.loads(raw)["items"].values()) == ["page_kecil", "profil_pribadi"]
    assert res["new_candidates"] == 1
    assert isinstance(ApifyPageDiscovery(token="t", transport=_transport([], {})), ApifyPageDiscovery)

"""Facebook Page publik lewat Apify (aktor resmi apify/facebook-posts-scraper + apify/facebook-comments-scraper).

Platform scraping PIHAK KETIGA, bukan API resmi Meta. Batasan yang sama dengan konektor ScrapeCreators:
- Hanya Page publik pilihan peneliti (FB_SC_PAGES / FB_APIFY_PAGES) dan Page yang diterima di dashboard.
  Tidak ada pencarian posting, profil pribadi, atau grup.
- Identitas komentator (ID/URL profil) hanya masukan HMAC pseudonim; nama tidak disimpan.
- source_method = "apify"; dasar hukum DRNO_LEGAL_BASIS_FACEBOOK_APIFY wajib diisi.
- Biaya dibatasi per siklus: DRNO_APIFY_MAX_USD dibagi untuk run posting (35%) dan komentar (65%).
"""
from __future__ import annotations

import os
import re

from ..privacy import pseudonymize
from .apify import ApifyClient
from .base import Collector, JobConfig, NotConfigured
from .scrapecreators_fb import _ts, page_handle, resolve_share_link

POSTS_ACTOR = "apify/facebook-posts-scraper"
COMMENTS_ACTOR = "apify/facebook-comments-scraper"


def _int(v) -> int:
    try:
        return int(float(str(v).replace(",", "").strip() or 0))
    except (TypeError, ValueError):
        return 0


def _profile_handle(url) -> str | None:
    if isinstance(url, dict):
        url = url.get("url")
    m = re.match(r"^https?://(?:www\.|m\.|web\.)?facebook\.com/([A-Za-z0-9.\-_]{2,80})/?(?:\?|$)", str(url or ""))
    return m.group(1) if m and m.group(1).lower() not in {"profile.php", "people"} else None


class ApifyFacebookCollector(Collector):
    platform = "facebook"
    source_method = "apify"

    def __init__(self, token=None, pages=None, transport=None, posts_per_page=None, comments_per_post=None, max_usd=None, **kw):
        super().__init__(**kw)
        token = token or os.environ.get("APIFY_TOKEN")
        if pages is None:
            from ..page_discovery import accepted_pages
            raw = os.environ.get("FB_APIFY_PAGES") or os.environ.get("FB_SC_PAGES", "")
            pages = [p for p in raw.split(",") if p.strip()] + accepted_pages()
        if not (token and pages):
            raise NotConfigured("APIFY_TOKEN dan FB_SC_PAGES / Page yang diterima belum tersedia")
        self.client = ApifyClient(token=token, transport=transport)
        self.pages = list(dict.fromkeys(resolve_share_link(p.strip()) for p in pages))
        self.posts_per_page = int(posts_per_page or os.environ.get("DRNO_APIFY_POSTS_PER_PAGE", 10))
        self.comments_per_post = int(comments_per_post or os.environ.get("DRNO_APIFY_COMMENTS_PER_POST", 30))
        self.max_usd = float(max_usd or os.environ.get("DRNO_APIFY_MAX_USD", 0.15))
        self.names: dict[str, str] = {}

    @staticmethod
    def _url(page: str) -> str:
        return page if page.startswith("http") else f"https://www.facebook.com/{page}"

    def fetch(self, job: JobConfig):
        posts = self.client.run(POSTS_ACTOR, {
            "startUrls": [{"url": self._url(p)} for p in self.pages], "resultsLimit": self.posts_per_page, "captionText": False,
            "onlyPostsNewerThan": job.date_from, "onlyPostsOlderThan": job.date_to}, max_usd=round(self.max_usd * 0.35, 2),
            limit=self.posts_per_page * len(self.pages) + 10)
        by_url: dict[str, tuple[str, str]] = {}  # url posting -> (id posting, handle Page)
        for p in posts:
            ts = _ts(p.get("time") or p.get("timestamp"))
            pid, url = str(p.get("postId") or ""), p.get("url") or p.get("topLevelUrl")
            if not (ts and pid and url):
                continue
            handle = page_handle(p.get("inputUrl") or p.get("facebookUrl") or url)
            pn = p.get("pageName")
            name = (pn.get("name") if isinstance(pn, dict) else pn) or (p.get("user") or {}).get("name")
            if name:
                self.names[handle] = str(name)
            by_url[url] = (pid, handle)
            yield {"id": pid, "author": f"page::{handle}", "ts": ts, "text": p.get("text") or "", "url": url,
                   "likes": _int(p.get("likes")) + _int(p.get("comments")) + _int(p.get("shares")), "page": handle}
        if not by_url or self.comments_per_post <= 0:
            return
        comments = self.client.run(COMMENTS_ACTOR, {
            "startUrls": [{"url": u} for u in by_url], "resultsLimit": self.comments_per_post, "includeNestedComments": True,
            "viewOption": "RANKED_UNFILTERED", "onlyCommentsNewerThan": job.date_from}, max_usd=round(self.max_usd * 0.65, 2),
            limit=self.comments_per_post * len(by_url) * 2 + 10)
        yield from self._comments(comments, by_url)

    @staticmethod
    def _ident(c: dict):
        # identitas komentator -> kunci HMAC saja; nama tampilan tidak pernah disimpan di record
        return c.get("profileId") or _profile_handle(c.get("profileUrl")) or (f"name:{c['profileName']}" if c.get("profileName") else None)

    def _post_of(self, c: dict, by_url: dict):
        u = c.get("facebookUrl") or c.get("inputUrl") or ""
        if u in by_url:
            return by_url[u]
        for url, (pid, h) in by_url.items():  # bentuk URL bisa berbeda; cocokkan lewat ID posting
            if pid and (pid in u or pid in str(c.get("commentUrl") or "")):
                return pid, h
        return None

    def _comments(self, comments: list[dict], by_url: dict):
        own = {}  # id komentar (dua bentuk) -> (id asli, identitas penulis)
        for c in comments:
            cid = str(c.get("commentId") or c.get("id") or "")
            if cid:
                for k in (c.get("commentId"), c.get("id")):
                    if k:
                        own[str(k)] = (cid, self._ident(c))
        for c in comments:
            post = self._post_of(c, by_url)
            ts = _ts(c.get("date"))
            cid = str(c.get("commentId") or c.get("id") or "")
            if not (post and ts and cid):
                continue
            pid, handle = post
            ident = self._ident(c)
            parent = own.get(str(c.get("replyToCommentId") or ""))
            if parent:
                reply_to, target, itype = f"facebook:{parent[0]}", parent[1] or "fb_unknown_commenter", "comment_reply"
            else:
                reply_to, target, itype = f"facebook:{pid}", f"page::{handle}", "comment"
            yield {"id": cid, "author": ident or "fb_unknown_commenter", "ts": ts, "text": c.get("text") or "",
                   "url": c.get("commentUrl") or c.get("facebookUrl"), "likes": _int(c.get("likesCount")),
                   "reply_to": reply_to, "_thread": pid,
                   "_interactions": [(target, itype)] if ident and target != "fb_unknown_commenter" else [],
                   # ciri profil dinilai di memori (drno.anonymity) lalu dibuang; tidak disimpan
                   "_profile": {"handle": _profile_handle(c.get("profileUrl")), "name": c.get("profileName")}}

    def author_key(self, native_author_id) -> str:
        sid = str(native_author_id)
        if sid.startswith("page::"):
            return f"page:{sid[6:]}"
        if sid == "fb_unknown_commenter":
            return sid
        return pseudonymize("facebook", sid)

    def to_record(self, raw, job, matched):
        rec = self.base_record(native_post_id=raw["id"], native_author_id=raw["author"], ts=raw["ts"], text=raw["text"],
                               url=raw["url"], job=job, matched=matched, reply_to=raw.get("reply_to"), engagement_count=raw.get("likes", 0))
        if raw.get("page"):
            rec["author_type"] = "organization_public"
            rec["public_entity_name"] = self.names.get(raw["page"]) or raw["page"]
        return rec

"""Facebook Page publik lewat Apify (aktor resmi apify/facebook-posts-scraper + apify/facebook-comments-scraper).

Platform scraping PIHAK KETIGA, bukan API resmi Meta. Batasan yang sama dengan konektor ScrapeCreators:
- ApifyFacebookCollector: hanya Page publik pilihan peneliti (FB_APIFY_PAGES) dan Page yang diterima di dashboard.
- ApifyFacebookSearchCollector: pencarian posting publik per kata kunci (Page + profil pribadi, keputusan peneliti
  11-12-2026). Semua penulis hasil pencarian dipseudonimkan (HMAC), termasuk Page, karena keduanya tidak bisa
  dibedakan dengan pasti dari keluaran aktor. Grup tidak diambil.
- Page di DRNO_FB_EXCLUDE_PAGES (dipisah koma) tidak pernah diambil oleh kedua collector.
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
from .scrapecreators_fb import _ts, page_handle, page_url, resolve_share_link

POSTS_ACTOR = "apify/facebook-posts-scraper"
SEARCH_ACTOR = "apify/facebook-search-scraper"
COMMENTS_ACTOR = "apify/facebook-comments-scraper"


def _int(v) -> int:
    try:
        return int(float(str(v).replace(",", "").strip() or 0))
    except (TypeError, ValueError):
        return 0


def excluded_pages() -> set[str]:
    return {page_handle(p).lower() for p in os.environ.get("DRNO_FB_EXCLUDE_PAGES", "").split(",") if p.strip()}


def _is_excluded(url: str, excl: set[str]) -> bool:
    return bool(excl) and page_handle(str(url or "")).lower() in excl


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
            raw = os.environ.get("FB_APIFY_PAGES", "")
            pages = [p for p in raw.split(",") if p.strip()] + accepted_pages()
        excl = excluded_pages()
        pages = [p for p in pages if not _is_excluded(p, excl)]
        if not (token and pages):
            raise NotConfigured("APIFY_TOKEN dan FB_APIFY_PAGES / Page yang diterima belum tersedia")
        self.client = ApifyClient(token=token, transport=transport)
        self.pages = list(dict.fromkeys(resolve_share_link(p.strip()) for p in pages))
        self.posts_per_page = int(posts_per_page or os.environ.get("DRNO_APIFY_POSTS_PER_PAGE", 10))
        self.comments_per_post = int(comments_per_post or os.environ.get("DRNO_APIFY_COMMENTS_PER_POST", 30))
        self.max_usd = float(max_usd or os.environ.get("DRNO_APIFY_MAX_USD", 0.15))
        self.names: dict[str, str] = {}

    @staticmethod
    def _url(page: str) -> str:
        return page_url(page)

    def fetch(self, job: JobConfig):
        posts = self.client.run(POSTS_ACTOR, {
            "startUrls": [{"url": self._url(p)} for p in self.pages], "resultsLimit": self.posts_per_page, "captionText": False,
            "onlyPostsNewerThan": job.date_from, "onlyPostsOlderThan": job.date_to}, max_usd=round(self.max_usd * 0.35, 2),
            limit=self.posts_per_page * len(self.pages) + 10)
        by_url: dict[str, tuple[str, str]] = {}  # url posting -> (id posting, penulis posting = sasaran komentar)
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
            by_url[url] = (pid, f"page::{handle}")
            yield {"id": pid, "author": f"page::{handle}", "ts": ts, "text": p.get("text") or "", "url": url,
                   "likes": _int(p.get("likes")) + _int(p.get("comments")) + _int(p.get("shares")), "page": handle}
        yield from self._fetch_comments(by_url, round(self.max_usd * 0.65, 2), job.date_from)

    def _fetch_comments(self, by_url: dict, max_usd: float, newer_than=None):
        if not by_url or self.comments_per_post <= 0 or max_usd <= 0:
            return
        inp = {"startUrls": [{"url": u} for u in by_url], "resultsLimit": self.comments_per_post, "includeNestedComments": True,
               "viewOption": "RANKED_UNFILTERED"}
        if newer_than:
            inp["onlyCommentsNewerThan"] = newer_than
        comments = self.client.run(COMMENTS_ACTOR, inp, max_usd=max_usd, limit=self.comments_per_post * len(by_url) * 2 + 10)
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
            pid, post_author = post
            ident = self._ident(c)
            parent = own.get(str(c.get("replyToCommentId") or ""))
            if parent:
                reply_to, target, itype = f"facebook:{parent[0]}", parent[1] or "fb_unknown_commenter", "comment_reply"
            else:
                reply_to, target, itype = f"facebook:{pid}", post_author, "comment"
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


def search_terms() -> list[str]:
    """Istilah kamus aktif (termasuk tambahan dashboard) dari kelompok DRNO_APIFY_FB_SEARCH_GROUPS
    (bawaan: ideologis = Penanda ideologis, jaringan_ekstrem = Jaringan/aksi), ditambah istilah kamus di
    DRNO_APIFY_FB_SEARCH_EXTRA (bawaan: negara islam, khilafah, daulah), dikurangi DRNO_APIFY_FB_SEARCH_SKIP."""
    from ..keywords import KeywordDictionary
    groups = {g.strip() for g in os.environ.get("DRNO_APIFY_FB_SEARCH_GROUPS", "ideologis,jaringan_ekstrem").split(",") if g.strip()}
    skip = {t.strip().lower() for t in os.environ.get("DRNO_APIFY_FB_SEARCH_SKIP", "").split(",") if t.strip()}
    extra = {t.strip().lower() for t in os.environ.get("DRNO_APIFY_FB_SEARCH_EXTRA", "negara islam,khilafah,daulah").split(",") if t.strip()}
    # Hanya kamus terkunci v1.0-v1.1 + istilah tambahan dari menu Monitoring crawling. Istilah hasil tinjauan
    # "kata kunci tersembunyi" (v1.2) TIDAK dipakai: sering berupa kata umum (mis. nama pejabat) dan tiap istilah berbayar.
    from ..crawl_control import accepted_terms
    kd = KeywordDictionary.baseline()
    base = kd.versions[1] if len(kd.versions) > 1 else kd.versions[0]
    pool = {t: set(e["groups"]) for t, e in base.terms.items()}
    for t, g in accepted_terms().items():
        pool.setdefault(t.strip().lower(), set()).add(g)
    return sorted(t for t, gs in pool.items() if (groups & gs or t in extra) and t not in skip)


class ApifyFacebookSearchCollector(ApifyFacebookCollector):
    """Pencarian posting publik Facebook per kata kunci (apify/facebook-search-scraper, searchType "posts").

    Kata kunci bawaan: search_terms() (Penanda ideologis + Jaringan/aksi), atau DRNO_APIFY_FB_SEARCH_TERMS (dipisah koma). Satu run per istilah (DRNO_APIFY_SEARCH_PER_TERM hasil, bawaan 6);
    komentar diambil untuk posting yang punya komentar. Biaya per siklus: DRNO_APIFY_SEARCH_MAX_USD (bawaan 0,30),
    50% pencarian, 50% komentar."""
    source_method = "apify_search"

    def __init__(self, token=None, terms=None, transport=None, per_term=None, comments_per_post=None, max_usd=None, **kw):
        Collector.__init__(self, **kw)
        token = token or os.environ.get("APIFY_TOKEN")
        if terms is None:
            raw = os.environ.get("DRNO_APIFY_FB_SEARCH_TERMS", "")
            if raw.strip():
                terms = [t.strip() for t in raw.split(",") if t.strip()]
            else:
                terms = search_terms()
        if not (token and terms):
            raise NotConfigured("APIFY_TOKEN atau kata kunci pencarian belum tersedia")
        self.client = ApifyClient(token=token, transport=transport)
        self.terms = list(dict.fromkeys(terms))
        self.per_term = int(per_term or os.environ.get("DRNO_APIFY_SEARCH_PER_TERM", 6))
        self.comments_per_post = int(comments_per_post if comments_per_post is not None else os.environ.get("DRNO_APIFY_COMMENTS_PER_POST", 30))
        self.max_usd = float(max_usd or os.environ.get("DRNO_APIFY_SEARCH_MAX_USD", 0.30))
        self.excl = excluded_pages()
        self.names = {}
        self.skipped_excluded = 0
        self.skipped_terms: list[str] = []

    def fetch(self, job: JobConfig):
        # tiap run cukup untuk per_term hasil (~US$0,007/hasil); total pencarian + komentar tetap <= max_usd
        per_run = round(max(self.max_usd * 0.5 / len(self.terms), self.per_term * 0.006 + 0.002), 3)
        est = self.per_term * 0.006 + 0.001  # US$0,006/hasil + US$0,001/start (tarif Free)
        # usageTotalUsd sering belum terisi saat run selesai: pakai taksiran bila kosong agar batas tetap berlaku
        spent = lambda: sum(float(r.get("usd") or 0) or (est if r.get("actor") == SEARCH_ACTOR else 0) for r in self.client.runs)  # noqa: E731
        by_url: dict[str, tuple[str, str]] = {}
        seen: set[str] = set()
        for term in self.terms:
            if spent() + per_run > self.max_usd:
                self.skipped_terms = self.skipped_terms + [term]
                continue
            posts = self.client.run(SEARCH_ACTOR, {"categories": [term], "searchType": "posts", "resultsLimit": self.per_term,
                                                   "locations": ["Indonesia"]}, max_usd=per_run, limit=self.per_term + 5)
            for p in posts:
                ts = _ts(p.get("time") or p.get("timestamp"))
                pid, url = str(p.get("postId") or ""), p.get("url") or p.get("topLevelUrl")
                user = p.get("user") if isinstance(p.get("user"), dict) else {}
                pn = p.get("pageName") if isinstance(p.get("pageName"), dict) else {}
                author = user.get("id") or pn.get("id")
                if not (ts and pid and url and author) or pid in seen:
                    continue
                if _is_excluded(url, self.excl):
                    self.skipped_excluded += 1
                    continue
                seen.add(pid)
                if _int(p.get("comments")) > 0:
                    by_url[url] = (pid, str(author))
                yield {"id": pid, "author": str(author), "ts": ts, "text": p.get("text") or "", "url": url,
                       "likes": _int(p.get("likes")) + _int(p.get("comments")) + _int(p.get("shares")), "search_term": term,
                       # ciri profil dinilai di memori (drno.anonymity) lalu dibuang; nama tidak disimpan
                       "_profile": {"handle": None, "name": user.get("name") or pn.get("name")}}
        yield from self._fetch_comments(by_url, round(min(self.max_usd * 0.5, self.max_usd - spent()), 2))

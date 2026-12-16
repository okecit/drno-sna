"""Klien kecil Apify (platform scraping PIHAK KETIGA) untuk aktor resmi `apify/*`.

Alur asinkron (bukan run-sync yang dibatasi 300 detik): mulai run -> tunggu selesai -> ambil item dataset.
Biaya dibatasi per run lewat `maxTotalChargeUsd` (aktor pay-per-event) dan batas hasil di input aktor.
Token dikirim di header Authorization, tidak pernah di URL atau log.
"""
from __future__ import annotations

import os

import httpx

from .http import check

API = "https://api.apify.com/v2"
TERMINAL = {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}


class ApifyClient:
    def __init__(self, token: str | None = None, transport=None, wait_s: int | None = None):
        self.token = token or os.environ.get("APIFY_TOKEN")
        if not self.token:
            raise RuntimeError("APIFY_TOKEN belum tersedia")
        self.http = httpx.Client(timeout=90, transport=transport, headers={"Authorization": f"Bearer {self.token}"})
        self.wait_s = int(wait_s or os.environ.get("DRNO_APIFY_WAIT_S", 900))
        self.runs: list[dict] = []  # ringkasan run (id, status, biaya bila dilaporkan) untuk laporan crawl

    def last_items(self, actor: str, limit: int = 1000) -> list[dict]:
        """Item dataset dari run terakhir aktor ini (memakai ulang hasil yang sudah dibayar)."""
        run = check(self.http.get(f"{API}/acts/{actor.replace('/', '~')}/runs/last"))["data"]
        self.runs.append({"actor": actor, "id": run.get("id"), "status": run.get("status"), "usd": 0, "reused": True})
        items = check(self.http.get(f"{API}/datasets/{run['defaultDatasetId']}/items", params={"clean": "true", "format": "json", "limit": limit}))
        return [i for i in items if isinstance(i, dict) and not i.get("error")] if isinstance(items, list) else []

    def run(self, actor: str, run_input: dict, max_usd: float | None = None, limit: int = 1000) -> list[dict]:
        """Jalankan aktor dan kembalikan item dataset. Run yang melewati batas waktu dihentikan; item yang sudah ada tetap diambil."""
        params = {"waitForFinish": 60}
        if max_usd:
            params["maxTotalChargeUsd"] = f"{max_usd:.2f}"
        run = check(self.http.post(f"{API}/acts/{actor.replace('/', '~')}/runs", params=params, json=run_input))["data"]
        waited = 60
        while run.get("status") not in TERMINAL and waited < self.wait_s:
            run = check(self.http.get(f"{API}/actor-runs/{run['id']}", params={"waitForFinish": 60}))["data"]
            waited += 60
        if run.get("status") not in TERMINAL:
            try:
                run = check(self.http.post(f"{API}/actor-runs/{run['id']}/abort"))["data"]
            except httpx.HTTPError:
                pass
        self.runs.append({"actor": actor, "id": run.get("id"), "status": run.get("status"), "usd": run.get("usageTotalUsd")})
        ds = run.get("defaultDatasetId")
        if not ds:
            return []
        items = check(self.http.get(f"{API}/datasets/{ds}/items", params={"clean": "true", "format": "json", "limit": limit}))
        return [i for i in items if isinstance(i, dict) and not i.get("error")] if isinstance(items, list) else []

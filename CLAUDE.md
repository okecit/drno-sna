# DRNO (Digital Radicalization Network Observatory) — konteks untuk Claude Code

Sistem riset akademik untuk analisis jaringan sosial (SNA) wacana radikalisasi digital. Pemilik: Muhammad Rosyid
(disertasi S3 KPI, UIN Syarif Hidayatullah Jakarta). Produksi: drno.site (VPS Rumahweb, Docker Compose, login PHP).

## Aturan yang tidak boleh dilanggar
- Data akun berpseudonim (HMAC). Tidak ada peringkat individu. Jangan mencetak atau mengirim rahasia (`.env`, kunci, kata sandi).
- Data ego-network dari wawancara nyata TIDAK boleh masuk repo atau VPS. Tab Ego-network hanya admin, data ilustrasi saja di server.
- Scrapling hanya mode sopan (robots.txt, User-Agent jujur, berhenti saat CAPTCHA). Tidak ada anti-bot bypass.
- Perintah yang menyentuh server produksi (`update`, `restore`, `harden.sh`): jelaskan dulu, minta persetujuan, jangan jalankan diam-diam.

## Struktur dan perintah
- `backend/` Python (FastAPI/Celery/Postgres). Uji: `cd backend && python -m pytest -q tests` (jalankan dari `backend/`).
- `scripts/build_static_site.py` merakit situs. Tab ego: `--ego off|sample|<folder>` (bawaan off); mode `static` + ego butuh `--allow-ego-static` (khusus lokal).
- `deploy/vps/drno.sh`: `check | up | update | run-now | logs [svc] | backup | restore F | verify`. `update` membuat backup lalu build ulang.
- `python -m drno.analyze --relevance topic|all` (bawaan topic untuk data nyata): hanya unggahan di topik yang dihitung; sisanya tetap di database dan dilaporkan di `overview.csv`.

## Status cabang (Des 2026)
- `perbaikan-relevansi`: filter relevansi + kartu "Di luar topik" + pembersihan kata kunci umum (80 tes lolos di cabang berikutnya).
- `fitur-ego-network` (turunan dari di atas): tab Ego-network (admin), `data.php` menolak `ego_*` untuk viewer, tab dibuang dari HTML non-admin.
- Tab ego di VPS diaktifkan lewat `DRNO_EGO=sample` di `.env`, lalu `./deploy/vps/drno.sh update` dan `run-now` (worker meneruskan `--ego sample`). Bawaan `off`.
- Belum di-deploy ke VPS. Angka dashboard akan turun drastis setelah filter relevansi aktif; kabari pengguna laporan lebih dulu.

## Gaya kerja pemilik
Untuk ide atau rencana besar: analisis kritis dulu (kekhawatiran utama, asumsi terlemah, argumen penyanggah, yang perlu diverifikasi,
versi lebih baik, rekomendasi) sebelum mengeksekusi. Jangan setuju otomatis. Jawab dalam bahasa Indonesia, istilah teknis boleh tetap Inggris.

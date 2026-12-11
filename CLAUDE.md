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
- Menu "Monitoring crawling" (admin): `crawl_config.php` menulis `private/crawl_config.json`; worker memuatnya tiap siklus lewat
  `python -m drno.crawl_control shell` (tidak valid -> versi valid terakhir) dan menulis `private/crawl_status.json`. Istilah inti
  v1.0-v1.1 terkunci; tambahan = kamus v1.3; pesan galat disaring (`sanitize_error`) agar kunci API tidak tampil.
- Tab Ego-network punya 4 sub-tab (Individu, Kelompok, Pola jaringan, Komunitas DRNO). `backend/drno/ego.py` menghitung metrik
  kelompok, mengevaluasi aturan pola pra-registrasi (sidik SHA-256, diperiksa ulang di browser) dan ringkasan komunitas;
  `python -m drno.ego synth --out deploy/ego-sample` membuat data BUATAN. Komunitas DRNO khusus lokal: `--ego-komunitas`
  wajib bersama `--allow-ego-static`, dan skrip server tidak pernah memakainya (dijaga tes).
- Tab "Anonimitas akun": `backend/drno/anonymity.py` menilai profil di memori saat crawling (X lengkap, Instagram sebagian,
  YouTube/Facebook umumnya "tidak_diketahui"); disimpan hanya kelas turunan + kode tanda + bulan pembuatan akun (kolom author,
  ALTER otomatis). Dashboard hanya agregat dengan pembanding di luar topik. `anon_validation.csv` PRIVAT (NEVER_PUBLISH) untuk
  validasi manual (`python -m drno.anonymity agreement`). Anonimitas = variabel uji, bukan penanda; tidak ada pelacakan akun sinonim.
- `python -m drno.analyze --relevance topic|all` (bawaan topic untuk data nyata): hanya unggahan di topik yang dihitung; sisanya tetap di database dan dilaporkan di `overview.csv`.

## Status cabang (Des 2026)
- `perbaikan-relevansi`: filter relevansi + kartu "Di luar topik" + pembersihan kata kunci umum (80 tes lolos di cabang berikutnya).
- `fitur-ego-network` (turunan dari di atas): tab Ego-network (admin), `data.php` menolak `ego_*` untuk viewer, tab dibuang dari HTML non-admin.
- Tab ego di VPS diaktifkan lewat `DRNO_EGO=sample` di `.env`, lalu `./deploy/vps/drno.sh update` dan `run-now` (worker meneruskan `--ego sample`). Bawaan `off`.
- Belum di-deploy ke VPS. Angka dashboard akan turun drastis setelah filter relevansi aktif; kabari pengguna laporan lebih dulu.

## Gaya kerja pemilik
Untuk ide atau rencana besar: analisis kritis dulu (kekhawatiran utama, asumsi terlemah, argumen penyanggah, yang perlu diverifikasi,
versi lebih baik, rekomendasi) sebelum mengeksekusi. Jangan setuju otomatis. Jawab dalam bahasa Indonesia, istilah teknis boleh tetap Inggris.

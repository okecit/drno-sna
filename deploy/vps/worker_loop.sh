#!/usr/bin/env bash
# Worker produksi: crawl -> analisis -> rakit situs -> salin ke volume web, berkala.
# Tidak pernah menimpa akun/log di /site/private. Gagal satu siklus tidak menghentikan worker.
# Catatan: `set -e` tidak berlaku di fungsi yang dipanggil dalam if/&&/||, jadi setiap langkah
# kritis diperiksa eksplisit dengan `|| return 1`.
set -u
APP=${DRNO_APP_DIR:-/app}
SITE=${DRNO_SITE_DIR:-/site}
INTERVAL=${DRNO_INTERVAL_HOURS:-6}
WWW_UID=${DRNO_WWW_UID:-33}   # www-data pada image php:apache
# Keputusan tinjauan istilah ditulis dashboard (review.php) ke volume situs; dibaca kamus & crawl
export DRNO_KEYWORD_REVIEW=${DRNO_KEYWORD_REVIEW:-$SITE/private/keyword_review.json}
# Kandidat Page sejenis (discover-pages) & keputusan tinjauannya (page_review.php)
export DRNO_PAGE_CANDIDATES=${DRNO_PAGE_CANDIDATES:-$SITE/private/page_candidates.json}
export DRNO_PAGE_REVIEW=${DRNO_PAGE_REVIEW:-$SITE/private/page_review.json}
log() { echo "[$(date '+%F %T')] $*"; }
# Menu "Monitoring crawling": fase siklus & status alat ditulis ke /site/private (dibaca crawl_config.php, admin saja)
export DRNO_SITE_DIR=$SITE DRNO_APP_DIR=$APP
phase()  { (cd "$APP/backend" && python -m drno.crawl_control phase "$*") >/dev/null 2>&1 || true; }
status() { (cd "$APP/backend" && python -m drno.crawl_control status) >/dev/null 2>&1 || log "status crawling gagal ditulis"; }
on()     { local v="DRNO_ON_${1^^}"; [ "${!v:-1}" = "1" ] || { log "$1 dinonaktifkan dari dashboard"; return 1; }; }
# Jalankan satu crawl: catat fase sebelum, status sesudah (berhasil atau gagal)
crawl()  { local name=$1; shift; phase "crawl $name"; python -m drno.crawl "$@"; local rc=$?; status; return $rc; }

fix_site_permissions() {
  # Apache berjalan sebagai www-data (uid 33). Berkas publik boleh dibaca,
  # sedangkan akun, log, dan setup key tetap hanya untuk www-data.
  chmod 755 "$SITE" || return 1
  local item
  for item in index.php login.php logout.php data.php review.php page_review.php crawl_config.php setup.php users.php robots.txt .htaccess; do
    [ ! -e "$SITE/$item" ] || chmod 644 "$SITE/$item" || return 1
  done
  for item in assets inc data; do
    [ ! -d "$SITE/$item" ] || find "$SITE/$item" -type d -exec chmod 755 {} + || return 1
    [ ! -d "$SITE/$item" ] || find "$SITE/$item" -type f -exec chmod 644 {} + || return 1
  done
  if [ -d "$SITE/private" ]; then
    chown -R "$WWW_UID:$WWW_UID" "$SITE/private" || return 1
    find "$SITE/private" -type d -exec chmod 750 {} + || return 1
    find "$SITE/private" -type f -exec chmod 640 {} + || return 1
  fi
}

sync_site() {
  local src=$1
  # Jangan pernah menayangkan paket rusak: wajib ada manifest dengan dataset
  python3 -c "import json,sys; m=json.load(open('$src/data/manifest.json')); sys.exit(0 if m['datasets'] else 1)" 2>/dev/null \
    || { log "paket situs tidak valid (manifest kosong) - dibatalkan"; return 1; }
  mkdir -p "$SITE/private" "$SITE/data" || return 1
  local item
  for item in index.php login.php logout.php data.php review.php page_review.php crawl_config.php setup.php users.php robots.txt .htaccess assets inc; do
    rm -rf "$SITE/$item.new" && cp -r "$src/$item" "$SITE/$item.new" && rm -rf "$SITE/$item" && mv "$SITE/$item.new" "$SITE/$item" || return 1
  done
  cp "$src/private/app.html" "$src/private/.htaccess" "$src/private/crawl_meta.json" "$SITE/private/" || return 1
  [ -f "$SITE/private/users.php" ] || cp "$src/private/setup_key.txt" "$SITE/private/setup_key.txt"
  cp "$src"/data/*.csv "$src/data/.htaccess" "$SITE/data/" || return 1
  for f in "$src"/data/ego_*.json; do [ -e "$f" ] && { cp "$f" "$SITE/data/" || return 1; }; done  # ego_meta/ego_pola (tab Ego-network)
  cp "$src/data/manifest.json" "$SITE/data/manifest.json.new" && mv "$SITE/data/manifest.json.new" "$SITE/data/manifest.json" || return 1
  fix_site_permissions
}

# Semua crawl dalam SUBSHELL: aturan dari dashboard (crawl_config.json) dimuat ulang tiap siklus dan tidak
# tertinggal di lingkungan worker bila kemudian dihapus dari dashboard.
crawl_all() (
  cd "$APP/backend" || exit 1
  # Aturan dashboard: DRNO_QUERY (query inti + tambahan/pengecualian), batas, query asli, DRNO_ON_<alat>.
  # Konfigurasi tidak valid -> crawl_control memakai versi valid terakhir; crawling tidak pernah berhenti karenanya.
  eval "$(python -m drno.crawl_control shell)" || log "aturan dashboard gagal dimuat; memakai bawaan"
  [ -n "${DRNO_CFG_VERSION:-}" ] && log "aturan crawling dashboard v${DRNO_CFG_VERSION} (${DRNO_CFG_SOURCE:-bawaan})"
  FROM=$(date -d "-7 days" +%F); TO=$(date +%F)
  # Satu sumber kebenaran: crawl_control (default_query() di drno/keywords.py + aturan dashboard)
  Q=${DRNO_QUERY:-$(python -c 'from drno.keywords import default_query; print(default_query())')}
  # YouTube tidak memahami AND/OR/NOT: pakai sintaks aslinya (| = OR, - = NOT)
  YQ=${DRNO_YT_QUERY:-'radikalisasi|terorisme|ekstremisme|deradikalisasi|"kontra narasi" -lowongan'}
  # Penanda ideologis berejaan khas Indonesia; diurutkan menurut relevansi karena istilahnya jarang
  YQI=${DRNO_YT_QUERY_IDEO:-'thogut|"pemerintah thaghut"|"aparat thaghut"|"kafir harbi"|"anshorut daulah"|"ansharut daulah"|"jamaah islamiyah"|"simpatisan ISIS"|"eks napiter"|"paham takfiri"|"mantan teroris" -lowongan -film -movie -horor'}
  # Kegagalan satu platform tidak menggagalkan siklus
  if [ -n "${YOUTUBE_API_KEY:-}" ] && on youtube; then
    crawl youtube youtube --query "$Q" --native-query "$YQ" --from "$FROM" --to "$TO" --max-videos "${DRNO_YT_VIDEOS:-20}" || log "youtube gagal"
    DRNO_YT_ORDER=relevance crawl "youtube (ideologis)" youtube --query "$Q" --native-query "$YQI" --from "$FROM" --to "$TO" --max-videos "${DRNO_YT_VIDEOS:-20}" || log "youtube (ideologis) gagal"
    # Nama publik hanya untuk kanal >= DRNO_PUBLIC_CHANNEL_MIN_SUBS subscriber; sisanya tetap pseudonim
    python -m drno.maintenance label-channels >/dev/null || log "label kanal gagal"
  fi
  # X API resmi (recent search, maks. 7 hari): kueri khusus istilah tersamar/takfiri dalam sintaks X (<=512 karakter)
  XQ=${DRNO_X_QUERY:-'(thoghut OR thaghut OR taghut OR toghut OR thogut OR "demokrasi syirik" OR "hukum thaghut" OR "ansharut daulah" OR "anshor daulah" OR muwahhid OR "kafir harbi" OR "daulah islamiyah" OR "tauhid wal jihad" OR "pemilu syirik" OR takfiri OR "khilafah islamiyah") lang:in -is:retweet'}
  if [ -n "${X_BEARER_TOKEN:-}" ] && on x; then crawl x x --query "$Q" --native-query "$XQ" --from "$(date -d '-6 days' +%F)" --to "$TO" --max "${DRNO_X_MAX:-200}" || log "x gagal"; fi
  if [ -n "${META_ACCESS_TOKEN:-}" ] && [ -n "${FB_PAGE_IDS:-}" ] && on facebook; then crawl facebook facebook --query "$Q" --from "$FROM" --to "$TO" || log "facebook gagal"; fi
  # Alternatif sementara (pihak ketiga, bukan API resmi Meta); kredit dibatasi DRNO_SC_MAX_CALLS per run
  if [ -n "${SCRAPECREATORS_API_KEY:-}" ] && { [ -n "${FB_SC_PAGES:-}" ] || [ -f "$DRNO_PAGE_REVIEW" ]; } && on facebook_sc; then crawl "facebook (scrapecreators)" facebook_sc --query "$Q" --from "$FROM" --to "$TO" || log "facebook (scrapecreators) gagal"; fi
  # Facebook via Apify (pihak ketiga): sekali per DRNO_APIFY_EVERY_HOURS (bawaan 24 jam) agar kredit bulanan cukup
  #   - pencarian posting per kata kunci (Page + profil pribadi, penulis dipseudonimkan)
  #   - Page pilihan: hanya FB_APIFY_PAGES atau Page yang diterima di dashboard (FB_SC_PAGES tidak lagi dipakai)
  if [ -n "${APIFY_TOKEN:-}" ]; then
    alast=$(cat "$SITE/private/.last_apify" 2>/dev/null || echo 0); anow=$(date +%s)
    if [ $((anow - alast)) -ge $((${DRNO_APIFY_EVERY_HOURS:-24} * 3600 - 900)) ]; then
      aok=0
      if on facebook_apify_search; then crawl "facebook (apify, kata kunci)" facebook_apify_search --query "$Q" --from "$FROM" --to "$TO" && aok=1 || log "facebook (apify, kata kunci) gagal"; fi
      if on facebook_apify && { [ -n "${FB_APIFY_PAGES:-}" ] || grep -q '"accept"' "$DRNO_PAGE_REVIEW" 2>/dev/null; }; then
        crawl "facebook (apify)" facebook_apify --query "$Q" --from "$FROM" --to "$TO" && aok=1 || log "facebook (apify) gagal"
      fi
      [ "$aok" = 1 ] && echo "$anow" > "$SITE/private/.last_apify"
    fi
  fi
  # X & Instagram via ScrapeCreators; pilih platform lewat DRNO_SC_PLATFORMS (default facebook,x,instagram)
  if [ -n "${SCRAPECREATORS_API_KEY:-}" ]; then
    case ",${DRNO_SC_PLATFORMS:-facebook,x,instagram}," in *,x,*) if [ -n "${X_SC_ACCOUNTS:-}${DRNO_SC_X_QUERIES:-}" ] && on x_sc; then crawl "x (scrapecreators)" x_sc --query "$Q" --from "$(date -d "-${DRNO_SC_X_DAYS:-1095} days" +%F)" --to "$TO" || log "x (scrapecreators) gagal"; fi;; esac
    case ",${DRNO_SC_PLATFORMS:-facebook,x,instagram}," in *,instagram,*) if on instagram_sc; then crawl "instagram (scrapecreators)" instagram_sc --from "$FROM" --to "$TO" || log "instagram (scrapecreators) gagal"; fi;; esac
  fi
  if [ -n "${META_ACCESS_TOKEN:-}" ] && [ -n "${IG_USER_ID:-}" ] && on instagram; then crawl instagram instagram --hashtags "${IG_HASHTAGS:-}" --from "$(date -d '-1 days' +%F)" --to "$TO" || log "instagram gagal"; fi
  # Portal berita & situs publik (Scrapling, mode sopan): sekali per DRNO_SCRAPE_EVERY_HOURS (default 24 jam)
  if [ -f "$APP/config/sources.json" ] && on web; then
    last=$(cat "$SITE/private/.last_scrape" 2>/dev/null || echo 0); now=$(date +%s); every=${DRNO_SCRAPE_EVERY_HOURS:-24}
    if [ $((now - last)) -ge $((every * 3600 - 900)) ]; then
      if crawl "web (scrapling)" web --query "$Q" --from "$(date -d '-2 days' +%F)" --to "$TO" --max "${DRNO_WEB_MAX:-500}" --sources "$APP/config/sources.json"; then
        echo "$now" > "$SITE/private/.last_scrape"
      else
        log "web (scrapling) gagal"
      fi
    fi
  fi
  exit 0
)

run_cycle() {
  phase "siklus dimulai"
  crawl_all || log "tahap crawling gagal"
  cd "$APP/backend" || return 1
  if [ "$(date +%F)" != "$LAST_RETENTION" ]; then
    if python -m drno.maintenance retention; then LAST_RETENTION=$(date +%F); else log "retensi gagal"; fi
  fi
  if ! python -m drno.maintenance has-data; then
    log "belum ada data nyata; situs tetap menampilkan tampilan sebelumnya"
    return 0
  fi
  rm -rf /tmp/exports_real /tmp/site_new
  phase "analisis"
  python -m drno.analyze --out /tmp/exports_real || { log "analisis gagal"; return 1; }
  cd "$APP" || return 1
  phase "rakit situs"
  python scripts/build_static_site.py --data /tmp/exports_real --out /tmp/site_new "${EGO_ARGS[@]}" >/dev/null || { log "perakitan situs gagal"; return 1; }
  sync_site /tmp/site_new || { log "penyalinan situs gagal"; return 1; }
  log "situs diperbarui dengan data nyata"
}

# Tab Ego-network (admin saja). Mati bawaan; hanya "sample" (data ILUSTRASI) yang boleh diaktifkan dari .env.
# Data ego nyata tidak pernah dirakit di server: lihat docs/crawling_nyata.md (versi lokal).
EGO_ARGS=()
if [ "${DRNO_EGO:-off}" = "sample" ]; then EGO_ARGS=(--ego sample); log "tab Ego-network aktif (data ilustrasi, admin saja)"; fi
log "worker mulai; interval ${INTERVAL} jam"
if [ -z "${DRNO_PSEUDONYM_KEY:-}" ] || [ "${#DRNO_PSEUDONYM_KEY}" -lt 32 ]; then
  log "FATAL: DRNO_PSEUDONYM_KEY kosong/terlalu pendek (min. 32)"; sleep 600; exit 1
fi
cd "$APP/backend" && python -m drno.maintenance wait-db || { log "FATAL: database tidak siap"; exit 1; }
if [ ! -f "$SITE/data/manifest.json" ]; then
  log "situs belum ada: tayangkan data sintetis sebagai tampilan awal"
  cd "$APP" && python scripts/build_static_site.py --data exports --out /tmp/site_init "${EGO_ARGS[@]}" >/dev/null && sync_site /tmp/site_init || log "gagal merakit tampilan awal"
fi
fix_site_permissions || log "gagal menormalkan izin volume situs"
[ -f "$SITE/private/setup_key.txt" ] && log "Kode setup admin sudah dibuat. Ambil dengan: ./deploy/vps/drno.sh setup-key"

LAST_RETENTION=""
while true; do
  log "siklus pembaruan dimulai"
  if run_cycle; then log "siklus selesai"; phase "menunggu siklus berikutnya"; else log "siklus gagal; situs lama tetap tayang"; phase "siklus gagal, menunggu siklus berikutnya"; fi
  date +%s > "$SITE/private/.heartbeat"
  status
  [ "${DRNO_RUN_ONCE:-0}" = "1" ] && break
  sleep $((INTERVAL * 3600))
done

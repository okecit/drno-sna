<?php
// Menu "Monitoring crawling" (KHUSUS ADMIN): membaca status crawling yang ditulis worker
// (private/crawl_status.json) dan menyimpan aturan crawling (private/crawl_config.json).
// Validasi di sini menolak input yang jelas salah; validasi lengkap (parser Boolean) dilakukan worker,
// yang memakai versi valid terakhir bila berkas ini tidak valid. Setiap perubahan dicatat di access_log
// dan di riwayat berkas (versi, oleh siapa, kapan, catatan).
require __DIR__ . '/inc/auth.php';
$me = drno_require_login(true);
drno_headers();
header('Content-Type: application/json; charset=utf-8');
$users = drno_users();
if (($users[$me]['role'] ?? '') !== 'admin') { http_response_code(403); echo '{"error":"Menu ini khusus admin."}'; exit; }

define('DRNO_CRAWL_CFG', DRNO_PRIVATE . '/crawl_config.json');
define('DRNO_CRAWL_STATUS', DRNO_PRIVATE . '/crawl_status.json');
define('DRNO_CRAWL_META', DRNO_PRIVATE . '/crawl_meta.json');
define('DRNO_CRAWL_HISTORY_MAX', 30);

function cc_json($path) {
  $raw = @file_get_contents($path);
  $d = $raw ? json_decode($raw, true) : null;
  return is_array($d) ? $d : null;
}
function cc_out($cfg, $meta) {
  echo json_encode(['can_edit' => true, 'meta' => $meta, 'config' => $cfg ?: new stdClass(), 'status' => cc_json(DRNO_CRAWL_STATUS)],
                   JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
}
function cc_fail($msg, $code = 400) { http_response_code($code); echo json_encode(['error' => $msg], JSON_UNESCAPED_UNICODE); exit; }
function cc_term($t) { return preg_replace('/\s+/u', ' ', mb_strtolower(trim((string) $t), 'UTF-8')); }

$meta = cc_json(DRNO_CRAWL_META);
if (!$meta) cc_fail('Metadata crawling belum tersedia; tunggu worker merakit ulang situs.', 503);
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
if ($method === 'GET') { cc_out(cc_json(DRNO_CRAWL_CFG), $meta); exit; }
if ($method !== 'POST') { http_response_code(405); exit; }

$in = json_decode((string) file_get_contents('php://input'), true);
if (!is_array($in) || !drno_check_csrf($in['csrf'] ?? '')) cc_fail('Sesi kedaluwarsa. Muat ulang halaman.');
$c = $in['config'] ?? null;
if (!is_array($c)) cc_fail('Konfigurasi tidak valid.');
$note = mb_substr(trim((string) ($in['note'] ?? '')), 0, 200, 'UTF-8');
$termRe = "/^[\\p{L}\\p{N}_@$][\\p{L}\\p{N}_ '\\-@$]{1,59}$/u";
$core = array_flip($meta['core_terms'] ?? []);
$max = (int) ($meta['max_terms'] ?? 60);

$inc = []; $seen = [];
foreach ((array) ($c['include_terms'] ?? []) as $x) {
  $t = cc_term($x['term'] ?? ''); $g = (string) ($x['group'] ?? '');
  if (!preg_match($termRe, $t)) cc_fail("Istilah tambahan tidak valid: $t");
  if (!in_array($g, $meta['groups'] ?? [], true)) cc_fail("Kelompok tidak dikenal untuk '$t'.");
  if (isset($core[$t])) cc_fail("'$t' sudah termasuk istilah inti kamus.");
  if (isset($seen[$t])) continue;
  $seen[$t] = 1; $inc[] = ['term' => $t, 'group' => $g];
}
$exc = [];
foreach ((array) ($c['exclude_terms'] ?? []) as $x) {
  $t = cc_term($x);
  if (!preg_match($termRe, $t)) cc_fail("Istilah pengecualian tidak valid: $t");
  if (isset($core[$t])) cc_fail("'$t' adalah istilah inti kamus (v1.0-v1.1) dan tidak boleh dikecualikan.");
  if (isset($seen[$t])) cc_fail("'$t' ada di daftar tambahan sekaligus pengecualian.");
  if (!in_array($t, $exc, true)) $exc[] = $t;
}
if (count($inc) > $max || count($exc) > $max) cc_fail("Maksimal $max istilah per daftar.");

$tools = array_column($meta['tools'] ?? [], 'id');
$plat = [];
foreach ((array) ($c['platforms'] ?? []) as $k => $v) {
  if (!in_array($k, $tools, true) || !is_bool($v)) cc_fail("Pengaturan platform tidak valid: $k");
  $plat[$k] = $v;
}
$lim = [];
foreach ((array) ($c['limits'] ?? []) as $k => $v) {
  if (!isset($meta['limits'][$k])) cc_fail("Batas tidak dikenal: $k");
  if ($v === null || $v === '') continue;
  $b = $meta['limits'][$k];
  if (!is_int($v) || $v < $b['min'] || $v > $b['max']) cc_fail("Batas $k harus bilangan bulat {$b['min']}-{$b['max']}.");
  $lim[$k] = $v;
}
$nat = [];
foreach ((array) ($c['native'] ?? []) as $k => $v) {
  if (!isset($meta['native'][$k])) cc_fail("Query asli tidak dikenal: $k");
  $v = trim((string) $v);
  if ($v === '') continue;
  if (mb_strlen($v, 'UTF-8') > $meta['native'][$k]['max']) cc_fail("Query $k melebihi {$meta['native'][$k]['max']} karakter.");
  if (preg_match('/[\r\n\x00`$]/', $v)) cc_fail("Query $k memuat karakter terlarang.");
  $nat[$k] = $v;
}

$fh = fopen(DRNO_CRAWL_CFG, 'c+');
if (!$fh || !flock($fh, LOCK_EX)) cc_fail('Berkas konfigurasi tidak dapat dikunci.', 500);
$old = json_decode((string) stream_get_contents($fh), true);
$old = is_array($old) ? $old : [];
$ver = (int) ($old['version'] ?? 0) + 1;
$oldInc = array_column($old['include_terms'] ?? [], 'term');
$summary = [
  'tambah_istilah' => array_values(array_diff(array_column($inc, 'term'), $oldInc)),
  'hapus_istilah' => array_values(array_diff($oldInc, array_column($inc, 'term'))),
  'tambah_pengecualian' => array_values(array_diff($exc, $old['exclude_terms'] ?? [])),
  'hapus_pengecualian' => array_values(array_diff($old['exclude_terms'] ?? [], $exc)),
];
$hist = array_slice($old['history'] ?? [], -(DRNO_CRAWL_HISTORY_MAX - 1));
$hist[] = ['version' => $ver, 'at' => gmdate('c'), 'by' => $me, 'note' => $note, 'summary' => $summary];
$new = ['version' => $ver, 'updated' => gmdate('c'), 'updated_by' => $me, 'include_terms' => $inc, 'exclude_terms' => $exc,
        'platforms' => (object) $plat, 'limits' => (object) $lim, 'native' => (object) $nat, 'history' => $hist];
ftruncate($fh, 0); rewind($fh);
fwrite($fh, json_encode($new, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT));
fflush($fh); flock($fh, LOCK_UN); fclose($fh);
@chmod(DRNO_CRAWL_CFG, 0640);
drno_log('crawl_config_v' . $ver, $me);
cc_out(json_decode(json_encode($new), true), $meta);

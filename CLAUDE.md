# Prod Asistanı

> Yeni bir oturuma başlarken önce docs/VIZYON.md'yi oku; vizyon, ilkeler, kararlar ve durum orada.
> VIZYON.md source of truth'tur (claude.ai'deki kopyası aynası); çelişki olursa o kazanır.
> Önemli bir karar ya da değişiklikten sonra VIZYON.md'deki Kararlar, Dersler ve Durum bölümlerini güncelle.

Numan'ın kişisel müzik prodüksiyon asistanı. Windows, Ableton Live 12 Suite, hard techno / schranz.
Türkçe konuş, kısa ve net ol.

## Mimari kararlar (değişmez)

- Sistem bu PC'de çalışır. Kod GitHub'da private repoda sürümlenir: `numanozan/prod-asistani`.
- Merkezde Python ile yazılmış bir MCP server ("hub") var (`hub/`), Claude Desktop'a bağlanır.
- Hub'ın işi:
  - ses üretmek (adaptörler: önce ElevenLabs Sound Effects API, sonra local Stable Audio 3.0 Small SFX),
  - çıkan WAV'ları `library/` klasörüne koymak,
  - prompt / model / lisans / plan / tag / analiz bilgisini SQLite'a (`db/`) yazmak.
- `library/` Ableton'a Places olarak eklidir.
- Üreticiler ve Ableton köprüsü (ileride Producer Pal) **değiştirilebilir adaptörlerdir** (`adapters/`).
  Kütüphane, tag'ler ve kurallar (`rules/`) **kalıcıdır**.
- API anahtarları repoya asla girmez: `.env` kullanılır, `.gitignore`'da. Örnek için `.env.example`.

## Klasörler

| Klasör / dosya       | İçerik                                                   | Git'te |
|----------------------|----------------------------------------------------------|--------|
| `hub/server.py`      | MCP tool'ları (`uv run prod-hub`)                        | evet   |
| `hub/library.py`     | Kütüphane, SQLite şeması ve migration'lar, arama         | evet   |
| `hub/analysis.py`    | librosa ile ses analizi                                  | evet   |
| `hub/snapshot.py`    | Live set snapshot: kompakt rapor, diff, kaydetme          | evet   |
| `hub/snapshot_job.py`| Tam okumanın arka plan işi: kilit, durum dosyası          | evet   |
| `hub/mix_analysis.py`| Mix ölçümü (Track Tool WAV sekmesinin Python hali): LUFS, true peak, bantlar, stereo, bölümler, karşılaştırma | evet |
| `hub/mix.py`         | `analyze_mix` akışı: dosya/referans bulma, tablo raporu, JSON | evet |
| `adapters/`          | Üretici adaptörleri (`base.py` ortak arayüz; `elevenlabs_sfx`, `elevenlabs_music` (+stem ayırma), `elevenlabs_isolation`, ortak HTTP `elevenlabs_common`), `producer_pal.py` köprü (sadece okuma) | evet   |
| `rules/tags.json`    | Kategori, tip, vibe ve bpm kuralları                     | evet   |
| `rules/snapshot.json`| Snapshot kuralları: Ghost Kick, ölçüm cihazları, native cihaz listesi, kısaltmalar, key_params, neutral_values, effectless | evet |
| `scripts/test_snapshot.py` | Snapshot/diff uçtan uca testi (hub'ı ayrı süreçte açar); `--set zug` ile diff/nötr/Simpler testleri Zug'un snapshot'ında | evet |
| `scripts/test_music.py` | generate_music / isolate_audio: kredisiz kontroller; `--live` gerçek API (~380 kredi) | evet |
| `scripts/test_mix.py`| analyze_mix testi: bilinen sinyaller (pyloudnorm ile), MCP üzerinden uçtan uca | evet |
| `docs/`              | `VIZYON.md` (vizyon, kararlar, durum), `ARASTIRMA.md` (araç taraması), `legacy/track-tool.html` (emekli Track Tool, arşiv) | evet   |
| `analiz/export/`     | Live'dan alınan mix export'ları                          | hayır  |
| `analiz/referans/<şarkı>/` | O şarkının referansları (çoğunlukla MP3)           | hayır  |
| `analiz/sonuclar/`   | `analyze_mix` tam sonuçları, `<YYYYMMDD-HHMMSS>_<dosya>.json` | hayır |
| `library/`           | Üretilen WAV'lar (Ableton Places)                        | hayır  |
| `db/library.sqlite`  | Veritabanı                                               | hayır  |
| `snapshots/<set>/`   | Live set snapshot'ları, tam JSON (`<YYYYMMDD-HHMMSS>.json`); `snapshots/_status.json` arka plan durumu | hayır  |

## MCP tool'ları

| Tool             | Ne yapar                                                                         |
|------------------|----------------------------------------------------------------------------------|
| `ping`           | Hub ayakta mı                                                                    |
| `generate_sound` | Prompt'tan ses üretir, sondaki sessizliği kırpar, kaydeder, analiz eder. Zorunlu: `prompt`, `category`, `name`, `tip`. Etiketler `vibes` ya da `tags` ile |
| `rate_sound`     | Sese 1-5 puan ve not (puan tanımı aşağıda)                                        |
| `analyze_sound`  | Analizi hesaplar; boş çağrı = puanı olmayanlar, `only_missing=False` = hepsi       |
| `search_library` | Metin / tag / kategori / tip / min puan ile arama; `sort_by` = created, rating, duration ya da analiz puanı |
| `list_tag_rules` | `rules/tags.json` içeriği                                                        |
| `project_snapshot` | Live set'i Producer Pal REST'ten okur (sadece okuma). `detail="chains"`: hızlı, parametresiz, rapor hemen döner (diske yazılmaz). `key`/`full`: tam okumayı (~2 dk) ARKA PLANDA başlatır, hemen döner |
| `project_snapshot_status` | Arka plan okuması çalışıyor mu, yüzde kaç; son tamamlanan snapshot ve son hata |
| `project_report` | Son TAMAMLANMIŞ snapshot'ın raporu, diskten, anında. `detail` = key / full / chains, `track` = tek track (grupsa alt track'leriyle) |
| `project_diff`   | Bir set'in son iki snapshot'ını karşılaştırır, sadece gerçek değişiklikleri yazar; otomasyonlu değer farkları sonda tek satırda sayılır |

| `generate_music` | Eleven Music: `prompt`+`length` ya da `sections` (name, lyrics, positive/negative_styles, duration_ms); `bpm`/`key` stile eklenir; `force_instrumental`, `a_cappella`, `model_id` (music_v2_5). `library/vocal/` ya da `library/music/` |
| `isolate_audio`  | Vokal ayırma: `file`, `name`, `tags`, `start`/`end`; `method` = `isolator` (Voice Isolator) ya da `stems` (Music stem ayırma). Kaynak dosyaya dokunulmaz. `library/vocal/`, `isolated` tag'i |
| `analyze_mix`    | Mix export'unu ölçer, referanslarla karşılaştırır. `file` boşsa `analiz/export`'taki en yeni; `references` boşsa `analiz/referans/<song>/` (song boşsa açık set adı, yoksa son snapshot'ın set adı); `start`/`end` sadece mix'e. Kompakt tablo döner, tam JSON `analiz/sonuclar/`'a |

Tanınmayan parametre sessizce yok sayılmaz, hata döner (`server._forbid_unknown_args`).

## Kurallar

**Dosya adı:** `<kategori>_<kısa-ad>_<NNNN>.wav`, ör. `ride_tight-metallic_0001.wav`.
- `kısa-ad` = `generate_sound`'un `name` parametresi, 1-3 kelime. Prompt'tan otomatik türetilmez.
- `NNNN` kategori içinde artan sıra no. Dosya `library/<kategori>/` altına gider.
- Yeniden adlandırma `library.rename()` ile yapılır; Ableton'ın `.asd` dosyası da taşınır.

**Tag'ler** (`rules/tags.json`):
- `category`: listeden biri, zorunlu, klasörü belirler.
- `tip`: `oneshot` ya da `loop`, zorunlu. `loop` ise ElevenLabs'e kesintisiz döngü istenir.
- `vibe`: serbest. Sözlükte olmayan tag kabul edilir, uyarı döner. Sık kullanılanı sözlüğe ekle.
- `bpm`: sadece `tip=loop` iken.
- Kurallar üretimden önce kontrol edilir; hata varsa kredi harcanmaz.

**Puan (`rating`, 1-5):** sesin teknik kalitesi ve kullanılabilirliği; bağlamdan bağımsızdır
(temiz mi, artefakt var mı, kesik mi, tarif edilen sese benziyor mu). "Nerede işe yarar"
(ör. "breakdown'da iyi, drop'ta zayıf") puana değil `notes`'a yazılır.

**Sondaki sessizlik:** kayıt sırasında `hub/audio.py` sondaki sessizliği/taban gürültüsünü
30 ms fade ile kırpar; üreticiden gelen süre `original_duration_s`'te kalır. Aniden kesilen seslere
dokunulmaz. Mevcut dosyalar geriye dönük kırpılmaz.

**ElevenLabs SFX ne işe yarar** (2026-11-28 kulak testleri):
- İyi: gerçek dünya efektleri (kapı, testere, siren, kahkaha, makine, ortam sesi).
- Kötü: müzikal elemanlar (kick, ride, synth lead). Bunlar için başka kaynak/adaptör düşün.
- Prompt: sahne anlat (eylem, mekân, malzeme, mesafe), ör. "heavy steel door slammed shut in an
  empty concrete hangar, distant". En iyi sonuç bu.
- Tutmayan: zamansal yapı (yükselip sönme, sıralı olaylar) ve nota/perde. Zarfı ve perdeyi
  Ableton'da kendin şekillendir.

**Eleven Music / Isolation** (`adapters/elevenlabs_music.py`, `elevenlabs_isolation.py`; ayrıntı VIZYON.md):
- Music API sadece ücretli planda. Yayınlanacak (streaming) parça için en az Creator; Starter'da streaming yasak,
  free'de API ve indirme yok, atıf zorunlu. Film/TV/radyo/oyun sadece Enterprise.
- Kredi: Music ~900/dk, Voice Isolator 1000/dk, stem ayırma dokümanda yok. Testleri 10–15 sn tut.
- Composition plan v2/v2.5 şeması (`chunks`); v1 şeması desteklenmez. API WAV vermez: MP3 alınır, WAV'a çevrilir.
- Telifli stil/söz → `bad_prompt` / `bad_composition_plan`; tool `suggestion` döner.
- `bpm` müzik/vokalde tip'ten bağımsız (`check_tags(bpm_any_tip=True)`); ton tag'i ör. `aminor`.
- Voice Isolator en az 4.6 sn ister. Kesin kredi yanıtın `character-cost` başlığında.
- isolate_audio kaynak dosyayı sadece okur; `start`/`end` varsa kesit bellekte WAV'a çevrilip gönderilir.
- API anahtarı izin bazlı: `music_generation`, `audio_isolation`, `user_read` açık (1.12.2026).
  Hesap free: Music API 402 döner.

**Plan / lisans:** `.env`'deki `ELEVENLABS_PLAN` (`free` / `paid`) her üretimde `sounds.plan`'a yazılır.
Free planda üretilenlerin ticari kullanımı kısıtlı olabilir; yayınlanacak track'te kullanmadan önce bak.

**Analiz** (`hub/analysis.py`, librosa; ayrıntılı tanımlar dosyanın başında):
- 0-100: `brightness`, `hardness`, `boominess`, `sharpness`, `noisiness`, `tonality`,
  `inharmonicity`, `metallic` (oransız, uzun çınlayan tonal tepeler; zil ~98, harmonik stab ~8).
- Seviye/süre: `loudness_db` (aktif bölümde tepenin 20 dB yakını; sessizlik ve kuyruk hariç), `loudness_max_db` (en yüksek 100 ms; perkusif
  seslerde algıya daha yakın), `peak_db`, `active_duration_s`.
- Bitiş: `end_level_db` (son 50 ms, tepeye göre), `ends_abruptly` (1 = zirveye yakın kesiliyor);
  `decay_s` sadece gerçekten sönen seslerde. `ring_s` tonal kısım varsa. `tempo` 4 sn üstü seslerde.
- Algısal model değildir, kategori içinde sıralama içindir. Kulakla çelişen sonuç = analiz hatası;
  `hub/analysis.py`'yi düzelt, sesi değil.
`sound_features` tablosunda `source` ile hangi sürümle hesaplandığı tutulur. Yöntem değişirse
`SOURCE_VERSION`'ı artır ve `analyze_sound(only_missing=False)` çalıştır.

**Mix analizi** (`analyze_mix`, `hub/mix_analysis.py`; Track Tool'un WAV sekmesinden birebir, kaynak
`docs/legacy/track-tool.html`):
- Track Tool tanımları korunur; standarttan saptığı yerde standart kullanılır ve `STANDARD_NOTES`'a yazılır
  (mono = tek kanal, max short-term 100 ms adım, true peak tüm sinyalde 4x polifaz, dosyanın kendi örnekleme hızı).
- 7 bant (Track Tool'unki): sub 20–60, bas 60–120, lowmid 120–300, mid 300–1k, himid 1k–4k, pres 4k–8k,
  air 8k–20k Hz; mid (L+R)/2 sinyali, 7 bandın toplamına göre dB. 1 sn kareler, high/mid/low bölümleri.
- Referanslar mix'in integrated LUFS'una eşitlenir (kazanç sadece seviye metriklerine eklenir), bant farkları
  ondan sonra; loudness satırları ham. fark = mix − referans ortalaması.
- Okuma: soundfile (libsndfile 1.2: WAV/AIFF/FLAC/MP3), olmazsa librosa. Süre ~20 sn (6.5 dk + 3 ref): senkron.
  60 sn'yi geçerse snapshot gibi arka plana alınmalı. Chat raporu ≤ ~3 bin karakter.
- Live'dan sadece set adı okunur (`ppal-read-live-set`, 5 sn timeout).

**Live set snapshot** (`project_snapshot`, `hub/snapshot.py`, `adapters/producer_pal.py`):
- KESİN KURAL: köprü sadece okur. Adaptör yalnızca `ppal-read-live-set`, `ppal-read-track`,
  `ppal-read-device` çağırabilir (`READ_TOOLS`); `ppal-select` de yasak (görünümü değiştirir).
  Live'da cihaz/track/clip ekleme-silme, parametre yazma, set kaydetme yok.
- REST: `POST http://localhost:3350/api/tools/<tool>`, gövde = argümanlar. Path'ler virgülle
  birleştirilip toplu okunur. Parametre okuma cihaz başına ~0.35 sn, paralel istek hızlandırmaz,
  `paramSearch` filtresi de hızlandırmaz (Live yine tüm parametreleri dolaşıyor).
- **Claude.ai köprüsü tool çağrısını ~140 sn'de keser.** Bu yüzden: tam okuma arka planda
  (`hub/snapshot_job.py`), rapor diskten (`project_report`). Tek okuma: `snapshots/_snapshot.lock`;
  heartbeat 180 sn gelmezse kilit bayat sayılır. Snapshot önce `.tmp`'ye yazılır, sonra taşınır;
  sadece `<YYYYMMDD-HHMMSS>.json` adlı dosyalar tamamlanmış sayılır.
- `detail="chains"` parametre okumaz. Device On otomasyonu, sidechain ve audio clip dosyaları o
  set'in son tam snapshot'ından gelir (track adı + aynı adlılar arasındaki sıra no + track içi cihaz
  path'i + tip eşleşmeli); yeni cihazlar süre kaldıkça canlı okunur. Rapor bunu ve kaç cihazın
  bilinmediğini yazar. Mixer (vol/send/çıkış) chains'te okunmaz; scene sayısı `sceneCount`'tan.
- Skala: Live'ın set skalası (`scale_mode`/`root_note`/`scale_name`); Producer Pal'ın `connect`'i de
  aynı alanı okur. Scale modu kapalıysa alan gelmez, başlıkta skala yazılmaz.
- Producer Pal default değer vermiyor: sadece `state: inactive` parametreler atılır.
  `detail="key"` cihaz başına `key_params` listesini yazar (default tablosu değil); tam liste JSON'da.
- Nötr değerler (`neutral_values`): `key` raporunda Output/Out/Gain 0 dB, Pan/Balance merkez ve
  zaman tabanlı OLMAYAN cihazda Dry/Wet 100% satırı yazılmaz. Ad tam eşleşir ("S/C Gain" etkilenmez),
  otomasyonlu parametre hep yazılır, cihazın kendisi hiç atılmaz, `full` filtresizdir, JSON'a dokunulmaz.
- Simpler etkisiz değerleri (`effectless`, sadece `key`): kural "default'a eşit mi" değil "etkisi var mı".
  Koşullu gruplar: S Start 0% + S Length 100%; Transpose 0; Detune 0; Pe < Env 0 (→ Pe On/Pe < Env/Pe Decay);
  Lowpass + FFreq ≥ 20 kHz + FRes 0 (→ F On/Type/FFreq/FRes); Trigger Mode = Trigger. Grubun koşullarından biri
  tutmazsa hepsi yazılır; otomasyonlu parametre hep yazılır; Volume hep yazılır. Simpler modu zincirde:
  `Simpler[One-Shot](dosya.wav)`. JSON ve `full` aynı kalır.
- VST tespiti: Producer Pal okumada format/vendor vermiyor (sadece create-device veriyor), tip = Live'ın sınıf
  adı. Bu yüzden `native_devices`'ta olmayan = VST/AU; üçüncü parti cihaz (Free Clip 2, T-De-Esser 2) listeye
  girmez. Zincirde `(VST)`; Live parametre açıyorsa değerler yazılır, açmıyorsa `(VST, parametreler görünmüyor)`.
- Ghost Kick kuralı: `GHOST KICK` muted kontrol kanalıdır; kick'e bağlanan her sidechain buradan
  Post FX ile gelir. Rapor bunları "kick ducking" satırında toplar, diğerleri "özel sidechain".
- Muted track sınıfları: kontrol kanalı / aynı kaynak dosyayı kullanıyor (audio track, orijinal
  kaynak olabilir) / muhtemelen Ctrl+D yedeği (MIDI/Simpler) / kontrol et. Silme önerilmez.
- Otomasyonlu parametrelerin (Device On, mixer vol/pan, tempo dahil) değeri playhead'e bağlı.
  Diff, iki snapshot'ta da otomasyonlu olanların değer farkını listelemez, sonda sayar;
  otomasyonun eklenmesi/kaldırılması gerçek değişikliktir.
- Diff track'leri ada göre eşler (Live ID'leri set yeniden açılınca değişir).

**Veritabanı şeması:** `PRAGMA user_version` ile sürümlenir. Değişiklik = `library.MIGRATIONS`'a
yeni adım; eski adımlar asla değiştirilmez.

## Çalışma kuralları

- Bu repo klasörünün dışındaki dosyalara dokunmadan önce ne yapılacağını söyle ve onay al.
- Bir şey kurmadan önce sor.
- Python bağımlılıkları `uv` ile yönetilir (`uv add`, `uv run`).
- Claude Desktop açıkken `prod-hub.exe` kilitlidir: paket eklerken `uv add <paket> --no-install-project`,
  test için `uv run --no-sync`. Hub kodu değişince Claude Desktop'ı tepsiden Quit ile yeniden başlat.

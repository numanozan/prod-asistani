# Prod Asistanı — Vizyon, kararlar ve durum

> **Bu dosya source of truth.** claude.ai projesindeki "Prod Asistani - VIZYON.md" bunun aynası;
> çelişki olursa bu dosya kazanır.

Bu dosya projenin hafızası. Yeni bir sohbete ya da Claude Code oturumuna başlarken önce bunu oku.
Son güncelleme: 1 Aralık 2026.

## Nereden çıktı

Numan (sanatçı adı **nunu**) Ableton Live 12 Suite ile Windows'ta hard techno / schranz / endüstriyel tekno üretiyor (145–155 BPM). Haziran 2026'da başladı, 6 ayda üç parça çıkardı (turta, ikinci parça, zug). Parçalarının imzası: tanıdık bir insan sesi (film repliği, çizgi film, konuşma) parçanın ortasında giriyor.

28 Kasım 2026'da şu soru üzerine başladık: AI, yazılımda kod yazmayı pratikte bitirdiği gibi DAW'da her şeyi elle yapmayı da bitirir mi?

Vardığımız sonuçlar:

- DAW yakın zamanda ölmez. Yazılımdaki IDE gibi, AI'ın yaptığını gördüğün, onayladığın, kulakla karar verdiğin yer olarak kalır.
- Zamanın %95'i ses tasarımı ve aranjmandaki "kurcalama"ya gidiyor; Numan bu kısımdan keyif almıyor, fikirleri daha hızlı müziğe dökmek istiyor. Kurcalamanın büyük kısmı otomatikleşebilir.
- İmza, fikir, seçim ve son söz Numan'da kalır. Aranjmanda AI fikir verebilir ama son söz ve işin çoğu onun.
- Teknik bilgi (kompresör, sidechain vb.) boşa gitmez: AI'ın çıktısında neyin bozuk olduğunu kulakla yakalamanı sağlar.
- Müzik Numan için hayattan kaçış; iş hayatı yoğunlaşsa da, tür değişse de ömür boyu devam edecek.

## Vizyon

Hayat boyu kullanılacak, prodüksiyonun amelelik ve aşırı teknik kısmını üstlenen, DAW verisine olabildiğince derin bağlanan kişisel bir asistan. Track Tool'u büyütmekten daha büyük bir şey. DAW, bağlantı yöntemi ya da araçlar değişse de yaşamalı.

## İlkeler

1. **Katmanlar değiştirilebilir.** Köprü, dinleme, kütüphane ve üretim ayrı parçalar. Biri değişince diğerleri yerinde kalır.
2. **Bağlantı katmanını yazmıyoruz, seçiyoruz.** Açık kaynakta zaten var. Biz sadece parçaları bağlayan kişisel katmanı yazarız.
3. **Ortak dil MCP.** Bir parça değişince sadece o MCP server değişir.
4. **Kalıcı varlıklar Numan'ın:** ses kütüphanesi, tag'ler, grup yapısı, kurallar, tercih hafızası.
5. **Önce test, sonra bağlılık.** Her araç kulakla denenir; işe yaramayan atılır.
6. **Export yok, canlı veri** (köprü aşamasında): her değişiklikte export almak kabul edilmiyor.
7. **Gereksiz karmaşıklığa girme.** Ölçüm sistemi kaba bir arama yardımcısı, son sözü kulak söyler. "Sayı yanlış çıktı" diye yeni ölçüm eklenmez; ancak aramada gerçekten yanlış yere götürüyorsa bakılır.
8. **Filtrelemeyi kod yapar, AI yapmaz:** ham DAW verisi sohbete girmez.
9. **Live set'ine izinsiz yazma yok.**

## Mimari

```
Bulut:   GitHub (numanozan/prod-asistani, private)   ElevenLabs API
            |                                          |
PC:      Claude Desktop (sohbet + MCP)                 |
            |                    \                     |
         Prod Asistanı hub  <-----+---- (ses üretimi) -+
         (Python MCP server)       \
            |      \                Producer Pal MCP (sohbetten, ham veri)
            |       +-- REST :3350, sadece okuma --+     |
         Kütüphane (WAV + SQLite)                  Ableton Live 12.4
         snapshots/ (set JSON'ları)                (Producer Pal cihazı)
         analiz/ (mix export, referans, sonuç)
            |
         Ableton Places
```

- Hub `C:\Users\Numan\prod-asistani` içinde. Claude Desktop açılınca başlıyor; Desktop açık olduğu sürece her sohbetten (telefondan bile) kullanılabiliyor.
- Kod ve kurallar GitHub'da; WAV'lar, veritabanı, snapshot'lar, `analiz/` ve `.env` (API anahtarı) git dışında
  (repo klasöründe, `.gitignore`'da; ayrı bir veri klasörü yok).
- Yeni paket kurarken Claude Desktop kapalı olmalı (hub dosyası kilitli kalıyor). Kod değişince Desktop tepsiden Quit ile kapatılıp açılmalı (X ile kapatmak yetmez); açık kalan hub eski kodla çalışmaya devam eder.
- **Sohbetten PC'ye giden tool çağrıları ~140 sn'de kesiliyor.** Uzun işler arka planda çalışmalı; sohbet başlatır,
  sonucu sonra okur.

## Köprü: Producer Pal

- **Producer Pal 2.6.0**, Claude Desktop extension olarak kurulu, Live 12.4.16. Live'da set'e Producer Pal cihazı
  (Max for Live) eklenmiş olmalı.
- Okuyabildikleri: set (tempo, ölçü, skala, locator, scene sayısı), track'ler (tip, grup, mute, mixer, routing),
  cihaz ağaçları (rack chain'leri, drum pad'ler, Simpler sample'ı, açık/kapalı), native ve M4L cihaz parametreleri
  (değer, birim, inactive durumu, otomasyon var/yok), clip listeleri ve dosyaları.
- Okuyamadıkları: VST/AU iç parametreleri (Live'ın dışarı açtıkları hariç, ör. Free Clip 2), arrangement
  otomasyon noktaları (sadece "otomasyon var" bilgisi), parametre default değerleri, cihazın plug-in olup
  olmadığı / formatı / vendor'ı (`format`, `vendor` sadece `ppal-create-device` yanıtında var; okumada tip =
  Live'ın sınıf adı, ör. "audio-effect: Free Clip 2").
- Skala: Live'ın set seviyesindeki skalası (`scale_mode`, `root_note`, `scale_name`); `connect` ve `read-live-set`
  aynı alanları okur. Scale modu kapalıysa skala hiç dönmez.
- `ppal-connect` her çağrıda uzun bir kılavuz döküyor (~67 bin karakter): sohbette chat başına bir kere çağrılmalı.
- Producer Pal iş odaklı kullanım için tasarlanmış (bir clip yaz, bir cihazı ayarla). Bütün projeye hakim "main chat"
  bizim katmanımızın işi: hub veriyi okur, filtreler, sohbete özet verir.

## Hub ne yapıyor

Tool'lar: `ping`, `generate_sound`, `generate_music`, `isolate_audio`, `search_library`, `list_tag_rules`,
`rate_sound`, `analyze_sound`, `project_snapshot`, `project_snapshot_status`, `project_report`, `project_diff`,
`analyze_mix`.

- Üretim: ElevenLabs Sound Effects (model `eleven_text_to_sound_v3`). Süre 0.5–30 sn, `prompt_influence` 0–1.
- Kayıt: sondaki sessizlik 30 ms fade ile kırpılır, dosya `<kategori>_<ad>_<NNNN>.wav` olarak `library/<kategori>/` altına gider.
- Veritabanı: prompt, model, plan (free/paid), süre, tag'ler, puan, not, analiz değerleri.
- Analiz (librosa): brightness, hardness, boominess, sharpness, noisiness, attack, decay, loudness (aktif kısım), ends_abruptly, metallic. AudioCommons timbral_models numpy 2 ile çalışmadığı için librosa kullanıldı.
- Tag kuralları: `tip` (oneshot/loop) zorunlu, `bpm` sadece loop'ta, sözlükte olmayan vibe tag'i uyarıyla kabul edilir. Bilinmeyen parametre hata verir.
- Puan (1–5): teknik kalite ve kullanılabilirlik, bağlamdan bağımsız. "Nerede işe yarar" bilgisi nota yazılır.

### Vokal hattı: `generate_music` ve `isolate_audio` (1 Aralık 2026)

Adaptörler `adapters/elevenlabs_music.py` ve `adapters/elevenlabs_isolation.py` (ortak HTTP/hata:
`elevenlabs_common.py`). Çıktı her zaman 16-bit WAV; DB'de `lyrics` ve `source_file` sütunları (şema v4).

- **`generate_music`** (Eleven Music, `POST /v1/music`, varsayılan model `music_v2_5`):
  - Basit mod: `prompt` + `length` (sn, 3–300). Ya da composition plan: `sections` listesi, her bölüm
    `name`, `lyrics`, `positive_styles`, `negative_styles`, `duration_ms` (3000–120000; en fazla 30 satır,
    satır başına 200 karakter). v2/v2.5 şemasında bölüm = "chunk", metin `[Bölüm adı]\nsözler`.
  - `bpm` ve `key` ayrı parametre; tool stillere "125 BPM", "A minor" diye ekler. `styles` = her bölüme ortak stil.
  - `force_instrumental` (sadece prompt modunda), `a_cappella` (API'de ayrı mod yok; stile "a cappella" ve
    enstrüman negatifleri ekler, garanti değil).
  - Kayıt: vokal varsa `library/vocal/`, yoksa `library/music/`. DB: prompt (ya da bölüm stilleri), sözler,
    model, plan, süre, tam istek gövdesi `params`'ta. bpm burada tip'ten bağımsız kabul edilir.
  - Telifli stil/söz (sanatçı, şarkı adı): API `bad_prompt` / `bad_composition_plan` döner; tool hatayı ve
    API'nin önerdiği alternatifi `suggestion` alanında verir, kredi harcanmaz.
  - Format: API WAV vermiyor; `mp3_48000_192` istenir, hub WAV'a çevirir (MP3 saklanmaz).
- **`isolate_audio`** (`file`, `name`, `tags`, `start`/`end`, `method`):
  - `method="isolator"` (varsayılan): Voice Isolator, `POST /v1/audio-isolation` (multipart `audio`).
    Gürültü/cızırtı/oda temizliği; doküman "müzikten vokal ayırmaya özel optimize değil" diyor.
    Sınır 500 MB / 1 saat, **en az 4.6 sn** (dokümanda yok, API hatasından); girdi WAV, MP3, FLAC, OGG, AIFF,
    M4A, AAC, OPUS. API MP3 döndürüyor, hub WAV'a çeviriyor.
  - `method="stems"`: Eleven Music stem ayırma, `POST /v1/music/stem-separation` (ZIP döner). Vokal stem'i
    `library/vocal/`'e; `keep_all_stems=True` ise diğerleri `library/music/`'e. Ücretli plan ister.
  - `start`/`end` verilirse sadece o aralık WAV'a kesilip gönderilir (kredi süreye göre). Kaynak dosya sadece
    okunur, asla değişmez/silinmez. DB'ye `source_file`, aralık, model, plan ve `isolated` tag'i yazılır.
  - `file`: tam yol ya da `library/` altındaki göreli yol.
- **Kredi:** Music ~900 kredi/dakika (pricing SSS, plana göre değişir; 12 sn ≈ 180). Voice Isolator 1000
  kredi/dakika (12 sn ≈ 200). Stem ayırmanın maliyeti dokümanda yok. Composition plan oluşturmak (`/v1/music/plan`)
  ücretsiz ama tool'da yok. Kesin maliyet yanıtın `character-cost` başlığında gelir; tool bunu
  `response_headers`'ta, tahmini `estimated_credits`'te döner (5 sn isolation: ikisi de 83 kredi).
- **Lisans (Eleven Music Terms, Exhibit A, 1.12.2026 okundu):**

  | Plan | API | İndirme | Atıf | Streaming dağıtımı (Spotify vb.) | Ticari kullanım |
  |---|---|---|---|---|---|
  | Free | yok | yok | zorunlu | yasak | film/TV/radyo/oyun hariç izinli (ama indirme ve API yok) |
  | Starter | var | 30 dk/ay | yok | **yasak** | film/TV/radyo/oyun hariç |
  | Creator | var | 250 dk/ay | yok | izinli | film/TV/radyo/oyun hariç |
  | Pro | var | 500 dk/ay | yok | izinli | film/TV/radyo/oyun hariç, WAV indirme |

  Sonuç: **free planda Music fiilen kullanılamaz** (API yok). Parçaya girip Spotify'a çıkacak vokal için en az
  **Creator** gerekir; Starter'da üretilen yayınlanamaz. Plan düşürülse de çıktı üretildiği planın şartlarına
  bağlı kalır. Kişisel kullanım ("For Individual Use Only"). Her kayıtta `sounds.plan` var.
  Voice Isolator çıktısının hakkı kaynak kaydın hakkına bağlıdır (1920'ler kaydı: telif durumuna ayrıca bak).

### Proje okuma akışı

| Tool | Ne yapar | Süre (Zug) |
|---|---|---|
| `project_snapshot()` | Tam okumayı (parametreler dahil) arka planda başlatır, hemen döner ("başladı" / "zaten çalışıyor, %X" / hata) | ~106 sn arka planda |
| `project_snapshot(detail="chains")` | Parametresiz hızlı okuma, raporu doğrudan döner; diske snapshot yazmaz | ~4–5 sn |
| `project_snapshot_status()` | Çalışıyor mu, yüzde, son tamamlanan snapshot ve son hata | anında |
| `project_report(detail, track)` | Son tamamlanmış snapshot'ın raporu, diskten. `detail` = chains / key / full; `track` = tek track, grupsa alt track'leriyle | anında |
| `project_diff()` | Son iki tam snapshot'ın farkı | anında |

- Rapor boyutları (Zug): chains ~8 bin, key ~31 bin, full ~88 bin, KICK GRP (key) ~9.2 bin karakter
  (Simpler kuralından önce key ~33 bin, KICK GRP ~10 bin).
  Ham veri ~1.4 milyon karakter.
- Tam JSON `snapshots/<set>/<YYYYMMDD-HHMMSS>.json`. Önce `.tmp`'ye yazılır, bitince taşınır: yarım okuma asla
  "son snapshot" olmaz. Aynı anda tek okuma (kilit dosyası).
- chains Device On otomasyonu, sidechain ve audio clip dosyalarını son tam snapshot'tan alır (track adı + aynı
  adlılar arasındaki sıra + cihaz path'i + tip eşleşmeli). Yeni cihazlar süre kaldıkça canlı okunur. Rapor kaynağı
  ve kaç cihazın bilinmediğini yazar. Mixer (vol/send/çıkış) chains'te yok.
- Diff: track'leri ada göre eşler. İki snapshot'ta da otomasyonlu olan parametrenin (Device On, mixer vol/pan,
  tempo dahil) değer farkı playhead'e bağlıdır, listelenmez, sonda tek satırda sayılır. Otomasyon eklenmesi ya da
  kaldırılması gerçek değişikliktir.
- Kurallar `rules/snapshot.json`'da: kick ducking kaynağı, ölçüm cihazları, native cihaz listesi, kısaltmalar,
  `key_params`, `neutral_values`, `effectless`, `drop_params`.

### Rapor kuralları

- **Nötr değerler** (sadece key raporu): parametre adı TAM eşleşmeli. Output/Out/Gain 0 dB, Pan ve Balance merkez
  yazılmaz; Dry/Wet %100 sadece zaman tabanlı OLMAYAN cihazlarda atılır (Reverb, Hybrid Reverb, Delay, Echo, Grain
  Delay, Filter Delay, Chorus-Ensemble, Phaser-Flanger, Spectral Time, Beat Repeat'te hep yazılır). Makeup'a
  dokunulmaz. Otomasyonlu parametre her zaman yazılır. Cihazın kendisi hiç atılmaz. `full` ve JSON filtresizdir.
- **Kapalı cihaz işaretleri:** `[kapalı]` = kapalı, otomasyonu yok; `[oto-açılır]` = şu an kapalı, Device On
  otomasyonlu; `[oto-kapanır]` = şu an açık, Device On otomasyonlu. `*` = parametre otomasyonlu.
- **Muted sınıfları** (sınıflandırma, asla silme önerisi değil): kontrol kanalı (sidechain kaynağı) / aynı kaynak
  dosyayı kullanıyor: <track> (audio track; orijinal kaynak olabilir) / muhtemelen Ctrl+D yedeği (MIDI/Simpler: aynı
  sample ya da benzer zincir) / kontrol et.
- **Sidechain grupları:** GHOST KICK'ten gelenler "kick ducking" satırında, diğerleri kaynağa göre "özel sidechain";
  Post FX dışı kick ducking ayrıca uyarılır.
- **Simpler etkisiz değerleri** (sadece key raporu, `rules/snapshot.json` → `effectless`): kural "default'a eşit
  mi" değil "sese etkisi var mı". Koşullu gruplar: S Start 0% VE S Length 100% → ikisi de yazılmaz (biri farklıysa
  ikisi de yazılır); Transpose 0 st ve Detune 0 ct ayrı ayrı; Pe < Env 0 → Pe On, Pe < Env, Pe Decay yazılmaz;
  Lowpass VE FFreq ≥ 20 kHz VE FRes 0 → F On, Type, FFreq, FRes yazılmaz (biri farklıysa hepsi yazılır);
  Trigger Mode = Trigger yazılmaz (Gate yazılır). Volume hep yazılır. Gruptaki bir parametre otomasyonluysa grup
  yazılır. Seçili modda etkisiz olanları Live zaten `inactive` işaretliyor (Zug'da doğrulandı: One-Shot'ta Ve*
  inactive, Fade Out görünür; Classic SHAKER2'de Ve Attack/Decay/Sustain/Release görünür, Fade Out inactive).
  Simpler modu zincirde yazılır: `Simpler[One-Shot](dosya.wav)`. `full` ve JSON aynı kalır.
- **VST tespiti:** Producer Pal okumada format/vendor vermediği için `native_devices` listesine dayanır: listede
  olmayan cihaz VST/AU. Zincirde `(VST)` işareti alır. Live parametre açıyorsa (Free Clip 2, T-De-Esser 2)
  değerleri normal yazılır; açmıyorsa `(VST, parametreler görünmüyor)` (TDR Nova, Youlean). Zug'da: TDR Nova,
  Vital, Youlean Loudness Meter 2, Free Clip 2, T-De-Esser 2.

### Mix analizi (`analyze_mix`)

Track Tool'un WAV sekmesinin hub hali (`hub/mix_analysis.py` hesap, `hub/mix.py` akış). Analiz session sonunda /
şarkı bitimine doğru yapılır.

- **Klasörler** (`C:\Users\Numan\prod-asistani\analiz\`, git dışı):
  - `analiz\export\`: Numan Live'da mix export'unu buraya alır.
  - `analiz\referans\<şarkı adı>\`: şarkıya başlarken seçtiği referansları buraya koyar (çoğunlukla MP3).
  - `analiz\sonuclar\<YYYYMMDD-HHMMSS>_<dosya>.json`: tam sonuç (bölümler, high/mid/low karşılaştırmaları).
- **Kullanım:** `analyze_mix()` = export'taki en yeni dosya + açık set'in adına göre referans klasörü (Live'dan
  sadece okuma; set adı yoksa son snapshot'ın adı; klasör yok/boşsa referanssız). `file`, `references`, `song`,
  `start`/`end` ("2:15" ya da saniye; sadece mix'e uygulanır, referanslar tüm parça) verilebilir.
- **Ölçümler:** integrated / max short-term / max momentary LUFS (BS.1770-4), LRA, true peak (4x), sample peak, PLR,
  BPM, crest ve <120 Hz crest, L/R korelasyonu, genişlik (S/M dB), 120 Hz altı S/M, 7 bant dengesi.
- **Bantlar Track Tool'unkiler** (7 bant, 6 değil): sub 20–60, bas 60–120, lowmid 120–300, mid 300–1k,
  himid 1k–4k, pres 4k–8k, air 8k–20k Hz. Mid (L+R)/2 sinyalinde, 7 bandın toplamına göre dB.
- **Referans karşılaştırması:** referanslar mix'in integrated LUFS'una eşitlenir, bant/seviye farkları ondan
  sonra (fark = mix − referans ortalaması; "f.high" = sadece yüksek enerjili bölümler). Loudness satırları ham.
- **Track Tool'dan sapmalar (standart kazandı):** mono dosya tek kanal (Track Tool +3 dB sayıyordu); max short-term
  100 ms adımla (Track Tool 1 sn; o değer JSON'da); true peak tüm sinyalde 4x polifaz FIR (Track Tool sadece tepe
  yakını, 16 tap); dosyanın kendi örnekleme hızı (Track Tool tarayıcıda 48 kHz'e çeviriyordu).
- **Süre:** 6:40 WAV + 3 × 6 dk MP3 ~22 sn → senkron (60 sn'yi geçerse arka plan akışına çevrilecek).
- Test: `scripts/test_mix.py` (bilinen sinyaller + pyloudnorm, MCP üzerinden uçtan uca).

## Numan'ın proje düzeni (zug'dan; şablon için ham malzeme)

- **GHOST KICK:** muted MIDI kick. Kick'e bağlanacak her sidechain buradan Post FX ile gelir (zug'da 11 compressor).
  Amaç: kick varyasyonları ducking'i bozmasın. Post FX mixer öncesi olduğu için mute sidechain'i kesmiyor. Clip'leri
  Ctrl+D ile çoğaltılmış; breakdown'da bilinçli durma amacıyla değil.
- **Diğer sidechain'ler amaca özel:** VOKAL → 7 compressor. SHAKEr ve BELLS Post Mixer, diğerleri Post FX (bilerek mi,
  henüz sorulmadı).
- **KICK GRP** (Glue → Saturator → Free Clip 2 → Spectrum → Auto Filter) ve **KICK DEGIL** (TDR Nova → Compressor,
  kick dışındaki her şey). Numan KICK DEGIL'i parça neredeyse bitince kurdu; karar: şablonda baştan var, adı MUSIC BUS.
- **Katman zinciri kalıbı:** Simpler → (Drum Buss/EQ) → Clipper rack → Spectrum. Kademeli clipping: katmanda Clipper
  rack, grupta Free Clip 2, master'da Free Clip 2 → Limiter. Master: Utility → EQ Eight → Free Clip 2 → Limiter → Youlean.
- **Alt gruplar:** HH GROUP (her hi-hat grubu zug'daki gibi olmayabilir), BELLS GRP, PAD GRP, CALLRESP, VOKAL GRP.
  Return'ler A-Reverb, B-Delay; insert reverb/delay çok, return kullanımı konuşulmadı.
- **Çalışma alışkanlıkları:** beğendiği fikri Ctrl+D ile kopyalayıp yenisinde devam ediyor, eskisini muted bırakıyor.
  Kapalı cihazların çoğu otomasyonla açılıyor. Unutulmuş track/cihazlar da olabilir. Zug en düzenli proje ama bu
  düzen kalıcı olmak zorunda değil.

### Şablon (template1)

- **Dosya:** Live User Library → Templates → `template1.als` (29.11.2026). Producer Pal ile kuruldu, gruplar
  elle yapıldı (Live API grup oluşturamıyor).
- **Yapı:**
  ```
  KICK GRP: Glue → Saturator → Auto Filter (20 kHz) → Free Clip 2
    KICK:   Simpler → EQ Eight → Free Clip 2
    PUNCH:  Simpler → EQ Eight → Free Clip 2
    RUMBLE: Simpler → Compressor (GHOST KICK SC, Post FX, açık) → EQ Eight → Free Clip 2
  VOKAL GRP: Utility → Free Clip 2
    VOKAL: T-De-Esser 2 → EQ Eight → Compressor
  MUSIC BUS: Compressor (GHOST KICK SC, Post FX, açık; ana ducking)
    HATS/PERC: Compressor (GHOST KICK SC, kapalı) → Auto Filter (20 kHz) → Free Clip 2
      HAT 1: Simpler → EQ Eight
    SYNTH: Compressor (kapalı) → Auto Filter → Free Clip 2 ; SYNTH 1 boş
    FX:    Compressor (kapalı) → Auto Filter → Free Clip 2 ; FX 1 boş (audio)
  GHOST KICK: grup dışında, muted, Simpler (boş; sample parçaya göre konur, genelde parçanın kick'i),
              1 bar 4/4 clip (C3)
  Producer Pal: MIDI track, No Output
  A-Reverb, B-Delay
  Main: Utility (Bass Mono 120 Hz) → EQ Eight → Free Clip 2 → Limiter (True Peak, Ceiling -1)
        → Youlean Loudness Meter 2
  Tempo 150 (parçaya göre değişir)
  ```
- **Kararlar:**
  - "KICK DEGIL" grubunun yeni adı **MUSIC BUS** ve baştan şablonda.
  - Şablona sadece her seferinde takılan cihazlar girer. Sese göre değişenler (dist, reverb, delay, saturation,
    amp...) her parçada elle eklenir.
  - Ducking compressor başlangıç değerleri: Ratio 4, Attack 1 ms, Release sabit 80 ms (AutoRel değil),
    Threshold -20. BPM'e göre başlangıç kuralı: release ≈ 12000 / BPM ms. Kulakla ayarlanır.
  - Ana ducking MUSIC BUS'ta. Alt grup compressor'ları kapalı gelir (Device Off), sadece ekstra ducking gereken
    grupta açılır. Böylece varsayılan durumda çift ducking olmaz.
  - Vokal ducking compressor'larında release ~100–300 ms olsun, 1 ms değil (Zug'da 1 ms'lik VOKAL sidechain'li
    compressor'lar bulundu; sonraki parçalar için not).
  - Kick ducking release'leri tutarlı ya da bilinçli farklı olsun (Zug'da 30–92 ms + AutoRel karışıktı).
  - "ÖNDE" fikri (grup filtresinden bir elemanı kaçırmak için Ctrl+D kopyasını ayrı alt gruba almak) şimdilik
    şablonda yok, ihtiyaç olunca bakılacak.
- **Zug denetiminden dersler** (şablon dışı notlar):
  - Threshold 0 dB'deki Glue, grup içi sinyal 0 dBFS'i geçtiği için yine de çalışabiliyor (KICK GRP'de GR iğnesi
    oynuyor). Rapor sinyal seviyesini göremez; "cihaz çalışıyor mu" sorusunu kulak/metre cevaplar.
  - Master'daki geniş 5 kHz boost bilinçliydi.

## Kararlar (tarihli)

- 2026-11-28: Sistemin adı Prod Asistanı. PC'de çalışır, kod private GitHub reposunda, kurulum Claude Code ile dar kapsamlı bir klasörde.
- 2026-11-28: İlk öncelik üretim + tag'li kütüphane. Benzerlik araması düşük öncelik (Ableton'ın kendi Similarity Search'ü yetersiz bulundu; eldeki sample'lar zaten vasat, sorun arama değil malzeme).
- 2026-11-28: Tag sınıflandırması için otomatik ölçüm (AudioCommons fikri, librosa ile).
- 2026-11-28: ElevenLabs = efekt ve ham malzeme kaynağı. Müzikal elemanlar için başka üretici aranacak.
- 2026-11-29: Köprü olarak **Producer Pal 2.6.0** seçildi ve kuruldu (Live 12.4.16, Claude Desktop extension).
  Yedek / sonra bakılacaklar: Talkback, LivePilot, Extensions SDK. Lisanslar bizim parçalarımızı etkilemiyor.
- 2026-11-29: Hub, Producer Pal'a MCP üzerinden değil REST (`localhost:3350`) üzerinden bağlanır; filtrelemeyi kod
  yapar, sohbete sadece sonuç gider. Köprü sadece okur (whitelist: read-live-set, read-track, read-device).
- 2026-11-29: `project_snapshot` + `project_diff` eklendi. Tam veri diske, kompakt rapor sohbete.
- 2026-11-29: **Ghost Kick kuralı:** `GHOST KICK` muted bir kontrol kanalıdır. Kick'e bağlanacak her sidechain buradan
  Post FX ile gelir. Rapor bunları "kick ducking" başlığında tek satırda toplar; diğer kaynaklar "özel sidechain".
- 2026-11-29: **Tam okuma arka planda.** Claude.ai köprüsü tool çağrısını 140 sn'de kestiği için ~2 dk'lık okuma
  sohbetten hiç bitmiyordu. Artık `project_snapshot` başlatıp döner, rapor `project_report` ile diskten gelir.
  Aynı anda tek okuma; yarım okuma asla "son snapshot" olmaz (önce .tmp, sonra taşıma).
- 2026-11-29: `detail="chains"` parametre okumaz. Device On otomasyonu, sidechain ve audio dosyaları son tam
  snapshot'tan alınır (canlı okumak cihaz başına ~0.3 sn). Rapor kaynağı ve bilinmeyen cihaz sayısını yazar.
- 2026-11-29: **Diff otomasyon kuralı:** iki snapshot'ta da otomasyonlu olan parametrenin (Device On dahil) değer
  farkı playhead'e bağlıdır, değişiklik sayılmaz, sonda tek satırda sayılır. Otomasyon ekleme/kaldırma değişikliktir.
- 2026-11-29: **Nötr değer kuralı** (`rules/snapshot.json` → `neutral_values`), ayrıntısı "Rapor kuralları"nda.
- 2026-11-29: Muted audio track aktif bir track'le aynı dosyayı kullanıyorsa "aynı kaynak dosyayı kullanıyor"
  (orijinal kaynak olabilir); "muhtemelen Ctrl+D yedeği" sadece MIDI/Simpler için.
- 2026-11-29: **Drum üretimi sırası:** önce DD-Shooter / Sonura Flow elle; olmazsa Stable Audio 3.0 Small SFX
  (önce fal.ai'de ucuz test, sonra local).
- 2026-11-29: **Main chat modeli:** her parça için bir main chat. Başta `chains`, gerektiğinde
  `project_report(track=...)` ile track detayı, değişiklikten sonra `project_diff`.
- 2026-11-29: Snapshot araçları yazıldı ve sohbetten test edildi.
- 2026-11-29: **Şablon template1** kuruldu (ayrıntısı "Şablon (template1)"da). KICK DEGIL → MUSIC BUS, ana ducking
  MUSIC BUS'ta, alt grup compressor'ları kapalı gelir; ducking başlangıcı Ratio 4 / Atk 1 ms / Rel 80 ms sabit /
  Thr -20, release ≈ 12000 / BPM ms.
- 2026-11-29: **VST tespiti native listeye dayanır** (Producer Pal okumada format/vendor yok). Free Clip 2 ve
  T-De-Esser 2 listeden çıkarıldı (yanlışlıkla native sayılıyordu). Live'ın açtığı VST parametreleri yazılır.
- 2026-11-30: **Track Tool emekliye ayrıldı.** .als okuyucusu yerine `project_snapshot`, WAV analizi yerine
  `analyze_mix`. Nota bulucu kullanılmadığı için taşınmadı. Kaynak arşivde: `docs/legacy/track-tool.html`.
- 2026-11-30: `analyze_mix` Track Tool tanımlarıyla (aynı 7 bant, aynı kare/bölüm mantığı); standarttan sapan
  yerlerde standart kullanıldı. Referanslar mix'in integrated LUFS'una eşitlenip bantlar öyle karşılaştırılır.
  Veri `analiz/` altında (repo klasöründe, git dışı), süre ~20 sn olduğu için senkron.
- 2026-12-01: **Vokal hattı kuruldu:** `generate_music` (Eleven Music, `music_v2_5`, composition plan) ve
  `isolate_audio` (Voice Isolator, opsiyonel Music stem ayırma). Yeni kategoriler `vocal` ve `music` (eski `vox`
  kategorisi duruyor, içinde 1 ses var). Çıktı WAV; DB şema v4: `lyrics`, `source_file`.
- 2026-12-01: Eleven Music'ten yayınlanacak parça için malzeme üretilecekse plan en az **Creator** olmalı
  (Starter'da streaming dağıtımı yasak, free'de API yok).
- 2026-11-29: **Simpler etkisiz değer kuralı** (key raporu): "default'a eşit mi" değil "etkisi var mı";
  koşullu gruplar `rules/snapshot.json` → `effectless`. Simpler modu zincirde yazılır.

## Açık sorular

- Key raporunda Free Clip 2 In/Out Gain 0 ve Obliterate Input/Output Level 0dB hâlâ yazılıyor (birimsiz ya da
  adı nötr listede değil). Kısaltılsın mı, karar yok.
- Skala: 29.11 14:04'te `ppal-connect` Zug için "A Harmonic Minor" döndürdü; aynı gün 15:00'ten sonra hem `connect`
  hem `read-live-set` "C Major" döndürüyor. İkisi de aynı Live alanını okuyor, hub doğru kaynakta. Fark Live'daki
  set skalasının değişmiş olmasından olabilir; Live'da kontrol edilecek.

## Dersler

- **ElevenLabs SFX gerçek dünya efektlerinde iyi** (puan 4–5): hangar kapısı çarpması, testere (aşamalı hızlanma, pitch, distortion dahil), bozuk para, siren doppler, palyaço kornası, kötücül kahkaha, makine ritmi loop'u.
- **Müzikal elemanlarda kötü** (puan 1–2): kick'te distortion ve rumble yok, ride shaker gibi çıkıyor, synth scream istenen kalitede değil. Model film/oyun efekti için eğitilmiş.
- En iyi prompt bir sahne anlatır: ne, nerede (mekân), nasıl (malzeme, mesafe, hareket). Zamansal yapı (yükselip sönme, sıralı olaylar) ve tam nota tutmuyor. Swell'ler hep zirvede kesiliyor.
- Kredi sorun değil: 3.7 sn'lik üç ses 17 kredi yedi (free plan 10.000/ay).
- Free planda üretilenler ticari kullanılamaz (atıf zorunlu). Yayınlanacak parçalar için ücretli planda üretilmeli; ücretli dönemde üretilenin hakları plan düşürülse de kalır.
- **Producer Pal MCP'si sohbet için pahalı:** tek EQ Eight ~80 parametre döküyor (çoğu kapalı bant),
  `ppal-connect` her çağrıda uzun bir kılavuz döküyor. Hub REST'ten okuyunca bu maliyet sohbete girmiyor.
- Producer Pal parametre için default değer vermiyor (Live API'deki `default_value`'yu açmıyor). Sadece
  `state: inactive` filtrelenebiliyor; default tablosu kurmak cihaz eklemeyi gerektirir, yapılmadı.
- Parametre okuma yavaş: cihaz başına ~0.35 sn (Zug 283 cihaz, ~2 dk). Paralel istek hızlandırmıyor;
  `paramSearch` (isimle filtre) de hızlandırmıyor. Live meşgulken okumalar 2–3 kat yavaşlıyor.
- **Claude.ai'den gelen tool çağrıları ~140 sn'de kesiliyor** (sohbet → PC köprüsü). Uzun işler arka planda
  çalışmalı, sohbet sadece başlatıp sonucu sonra okumalı.
- Zug'da aynı adlı iki track var ("bosaltım pp"): track'leri adla eşlerken sıra numarası da gerekiyor.
- Producer Pal okumada cihazın plug-in olduğunu, formatını ya da vendor'ını söylemiyor; tip Live'ın sınıf adı.
  VST tespiti için native cihaz listesi tek yol. Simpler modu (`playbackMode`) id'siz özel bir alan olarak geliyor.
- Drum Rack pad'lerindeki Simpler'larda bazı parametreler `state: disabled` geliyor (Zug'da 16 Simpler);
  key raporu pad içi parametreleri zaten yazmıyor.
- Device On otomasyonlu cihazların açık/kapalı hali playhead'e göre değişir: "kaç cihaz kapalı" sayısı okuma
  anına bağlı (Zug: elle 21 kapalı/14 otomasyonlu, snapshot'ta 20/13; otomasyonsuz kapalı 7 her ikisinde aynı).
- Elle okumada rack içleri gözden kaçıyor: KICK ROLL'un Instrument Rack'inde biri GHOST KICK'e, biri VOKAL'e
  bağlı iki compressor var.
- ElevenLabs API anahtarları izin bazlı (panel: Developers → API Keys). 1.12.2026'da `user_read`,
  `music_generation`, `audio_isolation` açıldı. Yeni bir API'ye geçince önce anahtarın iznine bak.
- Music API free planda 402 `limited_access` döner ("not available for free users"), kredi harcanmaz.
- Voice Isolator 4.6 sn'den kısa sesi reddediyor (400 `invalid_audio_duration`); tool bunu önceden yakalar.
- **30.11 gecesi dersleri:**
  - template1'deki sidechain compressor'larda **S/C EQ 80 Hz high-pass açık** geliyor (Live'ın yeni Compressor
    varsayılanı). Ghost Kick'in sinyali kesildiği için ducking çalışmıyor. Şablonda düzeltilmeli.
  - EQ Eight'lerde sadece kullanılan bantlar açık olsun.
  - Prompt'lu drum üreticileri (DD-Shooter, Sonura Flow) ve ElevenLabs SFX gümbürtülü kick'te zayıf. Kick için
    parametreli synth (DS Kick) daha iyi.
  - Rumble denemesi: kick kopyası → Hybrid Reverb (Dark Hall, Algorithm, DH BassMult, Modulation 0) → mono →
    paralel SUB/MID rack. Ableton Reverb'de early reflections, ER Spin ve düşük Density low end'de phasing ve
    hışırtı yapıyor. Sonuç tatmin edici değildi; hazır offbeat rumble sample yolu hâlâ en güvenilir yol.
  - Ses tasarımında Claude iskeleti ve mantığı kurar, ince ayarı Numan kulakla yapar.
- Ölçüm kulakla çoğunlukla örtüştü (boğuk kick, koyu hat, vuruşlu/vuruşsuz attack). Yanıldığı yerler düzeltildi; daha fazla ölçüm mühendisliğine girilmeyecek.

## Durum (1 Aralık 2026)

- Çalışıyor: hub, ElevenLabs adaptörü (free plan), kütüphane (20 ses, puanlı), Ableton Places.
- Çalışıyor: Producer Pal köprüsü (sadece okuma), arka plan snapshot, chains, status, report, diff (Zug'da
  `scripts/test_snapshot.py` ile doğrulandı, sohbetten de denendi).
- Zug ölçümleri: chains ~4–5 sn, cache 283/283 cihaz, 8 scene; tam okuma ~106 sn.
- Şablon template1 hazır (Templates klasöründe); tam okuması ~10 sn, key raporu ~5.7 bin karakter.
- Çalışıyor: `analyze_mix` (`scripts/test_mix.py` 30/30; gerçek bir mix + referansla sohbetten henüz denenmedi).
- Track Tool emekli (`docs/legacy/track-tool.html`).
- Çalışıyor: `isolate_audio` (isolator) canlı doğrulandı: `fx_siren-doppler_0003.wav` 0–5 sn →
  `library/vocal/vocal_siren-test_0001.wav` (id 24, test kaydı), 83 kredi, kaynak değişmedi. Gerçek bir vokal
  kaynağıyla henüz denenmedi. Kredi kullanımı 1.12: 743 / 10.000.
- Kuruldu, plan bekliyor: `generate_music` (kredisiz testler 8/8). Free planda Music API kapalı (402). Ücretli
  plana geçince `ELEVENLABS_PLAN=paid` ve `uv run --no-sync python scripts/test_music.py --live`
  (12 sn kabare hook + isolation, ~380 kredi). `method="stems"` da ücretli plan ister, denenmedi.
- template1: sidechain compressor'larda S/C EQ 80 Hz high-pass kapatılmalı (ducking çalışmıyor).

## Sıradaki adımlar

1. **Şablonu ilk parçada dene:** template1 ile yeni parçaya başla, eksik/fazla cihazları not et. Referansları
   `analiz\referans\<şarkı>\`'na koy, sona doğru `analyze_mix`.
2. **Toplu "amelelik" komutları** (BPM değişince ducking release'lerini toplu güncellemek, şablon zinciriyle yeni
   track açmak vb.): kod yazmadan, gerçek şarkılarda sohbetten Producer Pal ile yapılacak. Tekrar edenler sonra
   hub'a alınır.
3. **Vokal sample hattı: kuruldu, A/B testi bekliyor.** `generate_music` + `isolate_audio` hazır (anahtar izni
   ve plan açılınca canlı test). Sırada: Numan'ın kullandığı online vocal remover'la aynı sample üzerinde kör
   A/B (isolator ve stems ikisi de). İyiyse temizlenen vokal tag'lerle kütüphaneye girer.
4. **Kulak** (track bazlı canlı ölçüm, frekans çakışması): kurulmadan önce ayrı bir sohbette kapsam, giriş noktası
   ve kullanım şekli kararlaştırılacak. Küçük, geri alınabilir adımlarla.
5. İleride: drum üreticisi denemeleri (DD-Shooter / Sonura Flow elle; olmazsa Stable Audio 3.0 Small SFX), VST'ler,
   Extensions SDK (Live 13); Voice Changer, CLAP araması; `analyze_mix`'e
   `ref_start`/`ref_end`.

## Nasıl devam edilir

- Sohbette: "Prod Asistanı'na devam" de; Claude bu dosyayı ve `ARASTIRMA.md`'yi okusun. Hub tool'ları Desktop açıkken sohbette çalışır.
- Kod değişikliği: Claude Code'u `prod-asistani` klasöründe aç; `CLAUDE.md` ve bu dosya bağlamı verir.
- Bu dosya her önemli karardan sonra güncellenir; claude.ai'deki kopyası buradan yenilenir.

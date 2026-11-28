# Prod Asistanı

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
| `adapters/`          | Üretici adaptörleri (`base.py` ortak arayüz)             | evet   |
| `rules/tags.json`    | Kategori, tip, vibe ve bpm kuralları                     | evet   |
| `library/`           | Üretilen WAV'lar (Ableton Places)                        | hayır  |
| `db/library.sqlite`  | Veritabanı                                               | hayır  |

## MCP tool'ları

| Tool             | Ne yapar                                                                         |
|------------------|----------------------------------------------------------------------------------|
| `ping`           | Hub ayakta mı                                                                    |
| `generate_sound` | Prompt'tan ses üretir, kaydeder, analiz eder. Zorunlu: `prompt`, `category`, `name`, `tip` |
| `rate_sound`     | Sese 1-5 puan ve not                                                              |
| `analyze_sound`  | Analizi hesaplar; boş çağrı = puanı olmayanlar, `only_missing=False` = hepsi       |
| `search_library` | Metin / tag / kategori / tip / min puan ile arama; `sort_by` = created, rating, duration ya da analiz puanı |
| `list_tag_rules` | `rules/tags.json` içeriği                                                        |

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

**Plan / lisans:** `.env`'deki `ELEVENLABS_PLAN` (`free` / `paid`) her üretimde `sounds.plan`'a yazılır.
Free planda üretilenlerin ticari kullanımı kısıtlı olabilir; yayınlanacak track'te kullanmadan önce bak.

**Analiz** (`hub/analysis.py`, librosa): 0-100 puanlar `brightness`, `hardness`, `boominess`,
`sharpness`, `noisiness`; ham ölçüler `centroid_hz`, `attack_ms`, `decay_s`, `loudness_db`, `peak_db`,
4 sn üstü seslerde `tempo`. Algısal model değildir, kategori içinde sıralama içindir.
`sound_features` tablosunda `source` ile hangi sürümle hesaplandığı tutulur. Yöntem değişirse
`SOURCE_VERSION`'ı artır ve `analyze_sound(only_missing=False)` çalıştır.

**Veritabanı şeması:** `PRAGMA user_version` ile sürümlenir. Değişiklik = `library.MIGRATIONS`'a
yeni adım; eski adımlar asla değiştirilmez.

## Çalışma kuralları

- Bu repo klasörünün dışındaki dosyalara dokunmadan önce ne yapılacağını söyle ve onay al.
- Bir şey kurmadan önce sor.
- Python bağımlılıkları `uv` ile yönetilir (`uv add`, `uv run`).
- Claude Desktop açıkken `prod-hub.exe` kilitlidir: paket eklerken `uv add <paket> --no-install-project`,
  test için `uv run --no-sync`. Hub kodu değişince Claude Desktop'ı tepsiden Quit ile yeniden başlat.

# Prod Asistanı

Numan'ın kişisel müzik prodüksiyon asistanı. Windows, Ableton Live 12 Suite, hard techno / schranz.
Türkçe konuş, kısa ve net ol.

## Mimari kararlar (değişmez)

- Sistem bu PC'de çalışır. Kod GitHub'da private repoda sürümlenir: `numanozan/prod-asistani`.
- Merkezde Python ile yazılmış bir MCP server ("hub") var (`hub/`), Claude Desktop'a bağlanır.
- Hub'ın işi:
  - ses üretmek (adaptörler: önce ElevenLabs Sound Effects API, sonra local Stable Audio 3.0 Small SFX),
  - çıkan WAV'ları `library/` klasörüne koymak,
  - prompt / model / lisans / tag bilgisini SQLite'a (`db/`) yazmak.
- `library/` Ableton'a Places olarak eklenir.
- Üreticiler ve Ableton köprüsü (ileride Producer Pal) **değiştirilebilir adaptörlerdir** (`adapters/`).
  Kütüphane, tag'ler ve kurallar (`rules/`) **kalıcıdır**.
- API anahtarları repoya asla girmez: `.env` kullanılır, `.gitignore`'da. Örnek için `.env.example`.

## Klasörler

| Klasör      | İçerik                                                        | Git'te |
|-------------|---------------------------------------------------------------|--------|
| `hub/`      | MCP server kodu (`uv run prod-hub`)                           | evet   |
| `adapters/` | Üretici ve DAW köprüsü adaptörleri                            | evet   |
| `library/`  | Üretilen WAV'lar (Ableton Places)                             | hayır  |
| `db/`       | SQLite veritabanı                                             | hayır  |
| `rules/`    | Kalıcı kurallar (tag sözlüğü, isimlendirme vb.)               | evet   |

## Çalışma kuralları

- Bu repo klasörünün dışındaki dosyalara dokunmadan önce ne yapılacağını söyle ve onay al.
- Bir şey kurmadan önce sor.
- Python bağımlılıkları `uv` ile yönetilir (`uv add`, `uv run`).

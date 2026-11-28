# Prod Asistanı — Vizyon, kararlar ve durum

Bu dosya projenin hafızası. Yeni bir sohbete ya da Claude Code oturumuna başlarken önce bunu oku.
Son güncelleme: 28 Kasım 2026.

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

## Mimari

```
Bulut:   GitHub (numanozan/prod-asistani, private)   ElevenLabs API
            |                                          |
PC:      Claude Desktop (sohbet + MCP)                 |
            |                    \                     |
         Prod Asistanı hub  <-----+---- (ses üretimi) -+
         (Python MCP server)       \
            |                       Köprü MCP (ileride Producer Pal)
         Kütüphane (WAV + SQLite)          |
            |                         Ableton Live
         Ableton Places
```

- Hub `C:\Users\Numan\prod-asistani` içinde. Claude Desktop açılınca başlıyor; Desktop açık olduğu sürece her sohbetten (telefondan bile) kullanılabiliyor.
- Kod ve kurallar GitHub'da; WAV'lar, veritabanı ve `.env` (API anahtarı) repo dışında.
- Yeni paket kurarken Claude Desktop kapalı olmalı (hub dosyası kilitli kalıyor). Kod değişince Desktop tepsiden Quit ile kapatılıp açılmalı (X ile kapatmak yetmez).

## Hub ne yapıyor

Tool'lar: `ping`, `generate_sound`, `search_library`, `list_tag_rules`, `rate_sound`, `analyze_sound`.

- Üretim: ElevenLabs Sound Effects (model `eleven_text_to_sound_v3`). Süre 0.5–30 sn, `prompt_influence` 0–1.
- Kayıt: sondaki sessizlik 30 ms fade ile kırpılır, dosya `<kategori>_<ad>_<NNNN>.wav` olarak `library/<kategori>/` altına gider.
- Veritabanı: prompt, model, plan (free/paid), süre, tag'ler, puan, not, analiz değerleri.
- Analiz (librosa): brightness, hardness, boominess, sharpness, noisiness, attack, decay, loudness (aktif kısım), ends_abruptly, metallic. AudioCommons timbral_models numpy 2 ile çalışmadığı için librosa kullanıldı.
- Tag kuralları: `tip` (oneshot/loop) zorunlu, `bpm` sadece loop'ta, sözlükte olmayan vibe tag'i uyarıyla kabul edilir. Bilinmeyen parametre hata verir.
- Puan (1–5): teknik kalite ve kullanılabilirlik, bağlamdan bağımsız. "Nerede işe yarar" bilgisi nota yazılır.

## Kararlar (tarihli)

- 2026-11-28: Sistemin adı Prod Asistanı. PC'de çalışır, kod private GitHub reposunda, kurulum Claude Code ile dar kapsamlı bir klasörde.
- 2026-11-28: İlk öncelik üretim + tag'li kütüphane. Benzerlik araması düşük öncelik (Ableton'ın kendi Similarity Search'ü yetersiz bulundu; eldeki sample'lar zaten vasat, sorun arama değil malzeme).
- 2026-11-28: Tag sınıflandırması için otomatik ölçüm (AudioCommons fikri, librosa ile).
- 2026-11-28: ElevenLabs = efekt ve ham malzeme kaynağı. Müzikal elemanlar için başka üretici aranacak.

## Dersler

- **ElevenLabs SFX gerçek dünya efektlerinde iyi** (puan 4–5): hangar kapısı çarpması, testere (aşamalı hızlanma, pitch, distortion dahil), bozuk para, siren doppler, palyaço kornası, kötücül kahkaha, makine ritmi loop'u.
- **Müzikal elemanlarda kötü** (puan 1–2): kick'te distortion ve rumble yok, ride shaker gibi çıkıyor, synth scream istenen kalitede değil. Model film/oyun efekti için eğitilmiş.
- En iyi prompt bir sahne anlatır: ne, nerede (mekân), nasıl (malzeme, mesafe, hareket). Zamansal yapı (yükselip sönme, sıralı olaylar) ve tam nota tutmuyor. Swell'ler hep zirvede kesiliyor.
- Kredi sorun değil: 3.7 sn'lik üç ses 17 kredi yedi (free plan 10.000/ay).
- Free planda üretilenler ticari kullanılamaz (atıf zorunlu). Yayınlanacak parçalar için ücretli planda üretilmeli; ücretli dönemde üretilenin hakları plan düşürülse de kalır.
- Ölçüm kulakla çoğunlukla örtüştü (boğuk kick, koyu hat, vuruşlu/vuruşsuz attack). Yanıldığı yerler düzeltildi; daha fazla ölçüm mühendisliğine girilmeyecek.

## Durum (28 Kasım 2026)

- Çalışıyor: hub, ElevenLabs adaptörü (free plan), kütüphane (20 ses, puanlı), Ableton Places.
- Track Tool: ayrı bir tarayıcı aracı (.als okuma, WAV analizi, nota bulma), hub'a bağlı değil. Uzun vadede işlevleri hub'a taşınabilir; köprü aşamasında karar verilecek.

## Sıradaki adımlar

1. Drum üreticisi: DD-Shooter ve Sonura Flow'u Ableton'da elle dene; iyi olanı hub'a bağlamanın yolunu düşün. Sonra Stable Audio 3.0 Small SFX (local).
2. ElevenLabs Audio Isolation adaptörü: film/YouTube'dan alınan vokal sample'ları arka plandan temizlemek (imzayla doğrudan ilgili).
3. İleride: Eleven Music küçük testi, Voice Changer, Producer Pal köprüsü (Live 12.3+), çakışma analizi (FreqFriction), CLAP araması, Extensions SDK (Live 13).

## Nasıl devam edilir

- Sohbette: "Prod Asistanı'na devam" de; Claude bu dosyayı ve `ARASTIRMA.md`'yi okusun. Hub tool'ları Desktop açıkken sohbette çalışır.
- Kod değişikliği: Claude Code'u `prod-asistani` klasöründe aç; `CLAUDE.md` ve bu dosya bağlamı verir.
- Bu dosya her önemli karardan sonra güncellenir.

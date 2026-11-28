# Prod Asistanı — Araç araştırması

28 Kasım 2026'da yapılan tarama. Kaynak doc: https://claude.ai/artifact/JMWiM3MqrAbyDsvmU4ekeW
Bilgiler o tarihin; araçlar hızlı değişiyor, kullanmadan önce yeniden kontrol et.

## Ableton köprüsü

Üç yol var:

1. **Remote Script (Python, gayriresmi):** ahujasid/ableton-mcp ve fork'ları. En geniş kontrol ama Ableton desteklemiyor, güncellemede kırılabilir.
2. **Max for Live device:** Producer Pal, Talkback. Suite ister; canlı ses dinleyebilen tek yol.
3. **Extensions SDK (resmi, JS/TypeScript, Node.js):** 2 Haziran 2026'da Live 12.4.5 beta ile geldi, Live 13 beta'da da var. Suite ister. Uzun vadeli asıl temel bu. v1 sınırları: canlı ses buffer'ı yok, `renderPreFxAudio` sadece audio track'lerde ve efektlerden önce, otomasyon/routing API'si yok, extension'lar sadece kullanıcı çağırınca çalışıyor.

| Proje | Yol | Yıldız / son push | Ne sunuyor | Lisans |
| --- | --- | --- | --- | --- |
| [ahujasid/ableton-mcp](https://github.com/ahujasid/ableton-mcp) | Remote Script | 3.067 / 30 Ağu 2026 | Referans, 37 tool; az bakım, telemetri açık, ağa açık port | MIT |
| [Producer Pal](https://github.com/adamjmurray/producer-pal) | M4L, HTTP :3350 | 297 / 15 Eyl 2026 | Track, clip, device, aranjman + REST API; Live 12.3+ | GPL-3.0 |
| [LivePilot](https://github.com/dreamrec/LivePilot) | Remote Script + M4L analyzer | 69 / 17 Eyl 2026 | 474 tool, master'da canlı FFT, edit öncesi/sonrası karşılaştırma, Taste Graph | BUSL-1.1 |
| [CanArslanDev/ableton-live-mcp](https://github.com/CanArslanDev/ableton-live-mcp) | Remote Script + M4L | 1 | 76–104 tool, canlı event'ler, track başına seviye, mix_doctor | MIT |
| [Talkback](https://github.com/jmedure/talkback-mcp) | M4L, WebSocket | 25 | 10 tool, birimli device parametreleri, master snapshot | PolyForm Shield |
| [Loophole](https://github.com/OthmanAdi/loophole) | Extensions SDK | 16 | SDK üzerinde MCP bridge, 12 tool | MIT |

Not: Bu MCP'ler claude.ai tarayıcısında çalışmaz, Claude Desktop ya da Claude Code gerekir. Çoğunda Windows desteği test edilmemiş. Studioworks bir dönem aday görünüyordu ama aslında genişletilmiş bir MCP server ve sitesi satılık; elendi.

## Dinleme ve çakışma analizi

Temel kural: masking toplanmış master'dan ölçülemez, track başına ölçüm gerekir. Master analyzer'lar (LivePilot, Talkback) loudness ve genel denge için.

| Araç | Canlı | Track başına | Not |
| --- | --- | --- | --- |
| [FreqFriction](https://github.com/stephanterning/m4l-freqfriction) (M4L) | Evet | Evet | İkili, yönlü masking; kick/bas sıralıysa uyarıyı düşürür. Çok küçük proje, AGPL |
| CanArslanDev mix_doctor | Gerçek zamanlı kayıt | Evet | Masking, low end, faz raporu |
| [Phantom](https://fadelab.net/) | Hayır, stem export | Evet | 20 analiz tool'u; macOS/Linux |
| [LiveGrabber](https://support.showsync.com/sync-tools/livegrabber/introduction) (M4L) | Evet | Evet | Parametre ve ses analizini OSC ile yollar; Windows destekli |

## Kütüphane ve arama

- Ableton Live 12 Sound Similarity Search: ilk 2 saniyeyi analiz ediyor, 60 sn'den kısa sample'lar; metinle arama yok. Numan yetersiz buldu.
- CLAP tabanlı açık kaynak arama (metin ↔ ses, ses ↔ ses, CPU'da çalışır): ai-sample-searcher (Windows, LAION-CLAP), soundgrep (MCP'li), shira-audio (Python kütüphanesi).
- İsimlendirme standardı: UCS (Universal Category System), ses efekti sektörünün fiili standardı, `CatID_FXName_CreatorID_SourceID`. Kategorileri müziğe uymuyor, mantığı alındı.
- Otomatik timbral etiketleme: AudioCommons timbral_models (hardness, depth, brightness, warmth, roughness, sharpness, boominess, reverb; Freesound'da en çok aranan özellikler). numpy 2 ile çalışmıyor; hub'da librosa ile yeniden yazıldı.

## Ses üretimi

| Model / servis | Nerede | Ticari kullanım | Not |
| --- | --- | --- | --- |
| ElevenLabs Sound Effects | API | Sadece ücretli planda | Kullanılıyor. Efektte iyi, drum'da kötü |
| Stable Audio 3.0 Small SFX | Local, laptop | Community License, yıllık gelir $1M altı ücretsiz | Lisanslı veriyle eğitildi, sıradaki aday |
| Stable Audio 3.0 Medium | Local, GPU tercih | Aynı | LoRA fine-tuning: kendi sample'larınla eğitilebilir (uzun vade) |
| Stable Audio Open Small | Local, CPU | Community License | 341M, eski nesil |
| ACE-Step 1.5 | Local | Kod MIT, ağırlık lisansı tartışmalı | Tam şarkı üretici, ikincil |
| DD-Shooter (plugin) | Local, CPU | Free + tek seferlik | Text-to-drum, referans sesten varyasyon |
| Sonura Flow (plugin) | DAW içinde | Ücretsiz | Prompt'tan loop ve one-shot |

Kaçınılacak: MusicGen ağırlıkları CC-BY-NC (ticari değil).

## Ticari referanslar

Chatmu Desktop (master'dan canlı dinleme iddiası), VIXSOUND (Windows beta, "müzikteki Cursor"), Logic Pro 13 asistanı (sadece Mac), Veena (agent için baştan yazılmış DAW). Ableton Live 13 (2027 başı) yeni AI özelliği içermiyor; AI'ı Extensions SDK ile dışarıya açıyor.

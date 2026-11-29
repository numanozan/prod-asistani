# adapters/

Değiştirilebilir adaptörler. Her biri hub'a aynı arayüzle bağlanır; biri çıkarılıp yerine başkası takılabilir.

Planlanan:
- `elevenlabs_sfx` - ElevenLabs Sound Effects API (ilk)
- `stable_audio_small` - local Stable Audio 3.0 Small SFX
- `producer_pal` - Ableton köprüsü (Producer Pal 2.6 REST API, sadece okuma). Normalize proje
  modeli üretir; köprü değişirse sadece bu dosya değişir, `hub/snapshot.py` aynı kalır.

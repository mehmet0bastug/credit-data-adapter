# Finansal Veri Entegrasyon Adaptörü

Üç bankanın (BANK001, BANK002, BANK003) kredi portföyünü harici bir servisten çeken, normalize eden, doğrulayan ve
PostgreSQL'deki warehouse şemasına atomik olarak yazan çok kiracılı sistem.

> **Durum: Faz 0 (temel).** Şu an çalışan kısım: veritabanı şeması, roller, tenant izolasyonu, kolon sözleşmeleri ve
> `/healthz`. Banka servisi, sync, REST API ve arayüz sonraki PR'larda geliyor.

## Kurulum

Gereken tek şey Docker. `.env` dosyası şart değildir; varsayılanlar `.env.example` içindedir.

```bash
docker compose up --build
curl http://localhost:8000/healthz     # {"status": "ok"}
```

## Testler

```bash
make test
```

Testler gerçek Postgres'e karşı, demo verisinden ayrı bir `credit_test` veritabanında çalışır. Bu veritabanı her
çalıştırmada silinip yeniden kurulur.

## Multi-tenant kararı

**Paylaşılan tablolar + PostgreSQL Row Level Security.** Yalnızca `WHERE tenant_id = …` kullanılsaydı unutulan tek bir
filtre başka bankanın verisini sızdırırdı; RLS'te aynı hata boş sonuç döner. API, tablo sahibi olmayan ve `BYPASSRLS`
yetkisi bulunmayan `api_user` rolüyle bağlanır.

Tenant başına ayrı veritabanı daha güçlü bir ayrımdır, ama üç banka için migration ve işletim yükünü üçe katlar.
Regülasyon fiziksel ayrım isterse doğru seçim o olur. Ayrıntı: [Architecture.md](Architecture.md).

# Finansal Veri Entegrasyon Adaptörü

Üç bankanın (BANK001, BANK002, BANK003) kredi portföyünü harici bir servisten çeken, normalize eden, doğrulayan ve
PostgreSQL'deki warehouse şemasına atomik olarak yazan çok kiracılı sistem.

> **Durum: Faz 1.** Banka servisi, sync, API key auth, `/api/sync` ve `/api/data` çalışıyor. Profil, doğrulama, portföy
> ve yükleme endpoint'leri ile arayüz sonraki PR'larda geliyor.

## Kurulum

Gereken tek şey Docker. `.env` dosyası şart değildir; varsayılanlar `.env.example` içindedir.

```bash
docker compose up --build
```

Açılışta `seed` servisi boş bankalara örnek portföy yükler, `worker` bunları kendiliğinden çeker. `data/raw/` altında gerçek
dosyalar yoksa veri sentetiktir.

| Banka | Demo API key |
|---|---|
| BANK001 | `demo-api-key-001` |
| BANK002 | `demo-api-key-002` |
| BANK003 | `demo-api-key-003` |

```bash
KEY="X-API-Key: demo-api-key-001"
curl -H "$KEY" "localhost:8000/api/data?tenant_id=BANK001&loan_type=RETAIL&limit=2"
curl -H "$KEY" -X POST localhost:8000/api/sync -d '{"tenant_id": "BANK001", "loan_type": "RETAIL"}'
curl -H "$KEY" "localhost:8000/api/sync?tenant_id=BANK001&loan_type=RETAIL"
```

## Testler

```bash
make test
```

Testler gerçek Postgres'e karşı, demo verisinden ayrı `credit_test_*` veritabanlarında çalışır; bunlar her çalıştırmada
silinip yeniden kurulur. Case'in dört senaryosu `tests/test_case_scenarios.py` içindedir. Gerçek dosyalarla yapılan
referans testi, dosyalar repoda olmadığı için temiz klonda atlanır.

## Büyük dosya ölçümü

Worker `mem_limit: 512m` ile çalışır. 206 MB ödeme planı (yaklaşık 2,4 milyon satır) ve 35 MB kredi dosyası (yaklaşık 230 bin satır), Apple
Silicon laptopta Docker Desktop ile, tek deneme:

| Aşama | Süre |
|---|---|
| Bankadan çekme | 8,5 sn |
| Normalizasyon ve doğrulama (Rust) | 6,8 sn |
| COPY, index, profil, değişim | 8,3 sn |
| **Toplam** | **23,5 sn** |

Worker sürecinin tepe belleği (`VmHWM`) 152 MB. Konteyner 512 MB sınırına disk önbelleğiyle ulaştı, OOM olmadı.

```bash
python3 -m scripts.make_large_csv krediler.csv odemeler.csv data/large --copies 10
uv run python -m scripts.measure_sync data/large/large_credits.csv data/large/large_payments.csv
```

## Multi-tenant kararı

**Paylaşılan tablolar + PostgreSQL Row Level Security.** Yalnızca `WHERE tenant_id = …` kullanılsaydı unutulan tek bir
filtre başka bankanın verisini sızdırırdı; RLS'te aynı hata boş sonuç döner. API, tablo sahibi olmayan ve `BYPASSRLS`
yetkisi bulunmayan `api_user` rolüyle bağlanır.

Tenant başına ayrı veritabanı daha güçlü bir ayrımdır, ama üç banka için migration ve işletim yükünü üçe katlar.
Regülasyon fiziksel ayrım isterse doğru seçim o olur. Ayrıntı: [Architecture.md](Architecture.md).

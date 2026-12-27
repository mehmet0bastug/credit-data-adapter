# Finansal Veri Entegrasyon Adaptörü

[![ci](https://github.com/mehmet0bastug/credit-data-adapter/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/mehmet0bastug/credit-data-adapter/actions/workflows/ci.yml)

Bankalardan kredi ve ödeme planı verisini çekip temizleyen, doğrulayan ve PostgreSQL'deki warehouse'a yazan bir servis.
Üç banka (BANK001, BANK002, BANK003) aynı sistemi kullanıyor ama birbirinin verisini göremiyor. Bankadan hatalı veri
gelirse yeni sürüm reddediliyor, eski veri yerinde kalıyor.

API Django, bankayı simüle eden servis FastAPI, arayüz React ile yazıldı. Dosyaları okuyup doğrulayan kısım Rust.

![Genel bakış ekranı](docs/images/overview.png)

## Çalıştırma

Docker yeterli:

```bash
docker compose up --build
```

Sonra http://localhost:8080 adresini açıp şu key'lerden biriyle giriş yapın. Hangi bankayı göreceğinizi key belirliyor.

| Banka | API key |
|---|---|
| BANK001 | `demo-api-key-001` |
| BANK002 | `demo-api-key-002` |
| BANK003 | `demo-api-key-003` |

Sistem ilk açılışta sentetik veriyle doluyor. Case ile gelen CSV'ler repoda yok; onlarla denemek için ilk çalıştırmadan
önce dört dosyayı `data/raw/` altına koyun, bankalara otomatik bölünüyorlar.

Portlardan biri doluysa `WEB_PORT`, `API_PORT`, `BANK_PORT` ve `DB_PORT` ile değiştirebilirsiniz. Diğer ayarlar
`.env.example` içinde. Her şeyi silip baştan başlamak için `docker compose down -v`.

## Nasıl çalışıyor?

Worker 15 saniyede bir bankalarda yeni sürüm var mı diye bakıyor, varsa indiriyor. Tarih, oran ve kategoriler tek
formata çevriliyor, sonra alanlar ve kredi-ödeme eşleşmesi kontrol ediliyor. Tek bir hata bile sürümün tamamını
durduruyor, çünkü bir kredi havuzunda sessizce eksilen satır toplamları yanlış gösterir. Hatalar arayüzde satır, kolon ve
ham değeriyle listeleniyor.

![Reddedilen bir sürümün hataları](docs/images/validation.png)

Doğrulamadan geçen veri önce ayrı bir tabloya yükleniyor, ardından tek transaction'da eskisinin yerine geçiyor. Tablolar,
akış ve kararların gerekçeleri [Architecture.md](Architecture.md) dosyasında.

## Bankalar birbirinden nasıl ayrılıyor?

Üç banka aynı tabloları paylaşıyor, ayrımı PostgreSQL Row Level Security yapıyor. Sadece `WHERE tenant_id = ...` koşuluna
güvenseydim, unutulan tek bir filtre başka bankanın verisini gösterirdi. RLS'te aynı hatada bile yalnızca kendi bankasının verisi dönüyor.

Tenant bilgisi istekten değil API key'den geliyor. İstekteki `tenant_id` key ile uyuşmazsa cevap 403.

Her bankaya ayrı veritabanı açmak daha güçlü bir ayrım olurdu, ama üç banka için bakım yükünü gereksiz artırırdı.
Mevzuat fiziksel ayrım isterse o yola gitmek gerekir.

## API

Bütün isteklerde `X-API-Key` header'ı zorunlu.

```bash
KEY="X-API-Key: demo-api-key-001"

# Veriyi çek
curl -H "$KEY" "localhost:8000/api/data?tenant_id=BANK001&loan_type=RETAIL&limit=2"

# Senkronizasyonu başlat, sonra durumuna bak
curl -H "$KEY" -X POST localhost:8000/api/sync -d '{"tenant_id": "BANK001", "loan_type": "RETAIL"}'
curl -H "$KEY" "localhost:8000/api/sync?tenant_id=BANK001&loan_type=RETAIL"

# Alan istatistikleri
curl -H "$KEY" "localhost:8000/api/profiling?tenant_id=BANK001&loan_type=RETAIL"
```

| Endpoint | Ne yapar? |
|---|---|
| `POST /api/sync` | Senkronizasyon başlatır |
| `GET /api/sync`, `GET /api/sync/{id}` | Geçmiş ve durum |
| `GET /api/data` | Krediler veya ödemeler (`dataset=credits\|payments`), `limit` ve `cursor` ile sayfalı |
| `GET /api/profiling` | Alan istatistikleri ve boş oranları |
| `GET /api/validation` | Hata ve uyarılar (`severity`, `code`, `dataset`, `sync_id` filtreleri) |
| `GET /api/portfolio` | Bakiye, ortalama faiz ve vade, gecikme, rating, aylık anapara |
| `GET /api/mappings` | LLM ile yapılan kategori eşlemeleri |
| `GET /api/me` | Key'in ait olduğu banka |
| `POST /api/upload` | CSV'leri bankaya yükler (`mode=full\|update`, dosya başına en çok 250 MB) |

### Case'teki dört senaryo

Bu komutlar BANK001'in demo verisini değiştirir.

```bash
KEY="X-API-Key: demo-api-key-001"
Q="tenant_id=BANK001&loan_type=RETAIL"
upload() { curl -s -H "$KEY" -F tenant_id=BANK001 -F loan_type=RETAIL \
  -F credits=@$1/credits.csv -F payments=@$1/payments.csv localhost:8000/api/upload; echo; }
sync() { curl -s -H "$KEY" -d '{"tenant_id":"BANK001","loan_type":"RETAIL"}' localhost:8000/api/sync > /dev/null; sleep 5; }
version() { curl -s -H "$KEY" "localhost:8000/api/sync?$Q&limit=1"; echo; }

# 1. BANK001 key'i ile BANK002 verisi istenince 403
curl -i -H "$KEY" "localhost:8000/api/data?tenant_id=BANK002&loan_type=RETAIL"

# 2. RETAIL ve COMMERCIAL ayrı ayrı çekilir
curl -H "$KEY" "localhost:8000/api/data?$Q&limit=1"
curl -H "$KEY" "localhost:8000/api/data?tenant_id=BANK001&loan_type=COMMERCIAL&limit=1"

# 3. Önce 1000, sonra 2000 kredi: active.credit_rows 2000 olur, 3000 değil
python3 -m scripts.synthetic RETAIL 1000 data/s1 --seed 11 && upload data/s1 && sync && version
python3 -m scripts.synthetic RETAIL 2000 data/s2 --seed 12 && upload data/s2 && sync && version

# 4. Bozuk dosya reddedilir, 2000 kredi yerinde kalır
python3 -m scripts.synthetic RETAIL 500 data/s3 --seed 13 --broken && upload data/s3 && sync && version
curl -H "$KEY" "localhost:8000/api/validation?$Q&severity=ERROR"
```

## Testler

```bash
make test
```

Testler Docker içinde gerçek bir PostgreSQL'e karşı çalışıyor, demo verisine dokunmuyor. Yukarıdaki dört senaryo
`tests/test_case_scenarios.py` içinde. Gerçek CSV'leri isteyen birkaç test, dosyalar olmadığında atlanıyor.

Arayüzü baştan sona deneyen bir tarayıcı testi de var. Sentetik veriyle yeni açılmış bir ortam ve Node ister:

```bash
cd tests/e2e && npm ci && npx playwright install chromium && npm test
```

CI her PR'da bunlara ek olarak lint, secret ve bağımlılık taraması çalıştırıyor.

## Büyük dosyalar

206 MB'lık ödeme planı (yaklaşık 2,4 milyon satır) ve 35 MB'lık kredi dosyası, Apple Silicon bir laptopta 24 saniyede işlendi.
Worker 512 MB bellekle sınırlı, sürecin kendisi en fazla 155 MB kullandı. Tekrarlamak için `uv` ve Rust gerekiyor:

```bash
python3 -m scripts.make_large_csv krediler.csv odemeler.csv data/large --copies 10
uv run python -m scripts.measure_sync data/large/large_credits.csv data/large/large_payments.csv
```

## LLM ile kategori eşleme

Opsiyonel bölüm. Kuralların tanımadığı `Kapandı` veya `closed` gibi durum değerleri bir dil modeline sorulabiliyor.
Varsayılan olarak kapalı; kapalıyken bu değerler hata sayılıyor.

```bash
make up-llm     # yerel modelle başlatır; ilk seferde yaklaşık 5 GB indirir, Docker'a en az 7 GB bellek ayırın
make eval-llm   # modeli elle etiketlenmiş değerlerle dener
```

Veri dışarı çıkmasın diye model Ollama üzerinde yerelde çalışıyor. Modele sadece alan adı, izin verilen kodlar ve
eşlenecek değer gidiyor; müşteri veya kredi bilgisi gitmiyor. Uzun numara içeren veya 32 karakteri aşan değerler hiç gönderilmiyor.
Cevap izin verilen kodlardan biri değilse kabul edilmiyor. Yapılan eşlemeler saklanıyor ve arayüzde görünüyor.

Dört model denendi, en iyi sonucu `qwen2.5:7b` verdi: 44 değerin 39'u doğru, 2'si yanlış, 3'ü kararsız. Yanlışlardan biri
case'te geçen `KPL`: model buna `CLOSED` yerine `ACTIVE` diyor. Bu yüzden özellik kapalı geliyor ve gerçek kullanımda
eşlemelerin bir insan tarafından onaylanması gerekir. Kalıcı çözüm, değeri `contracts/*.toml` içindeki kurallara eklemek.

## Bilinen eksikler

- `0.5` gibi birimsiz oranlar %50 olarak okunuyor ve uyarı veriyor. Banka %0,5 demek istediyse yanlış olur.
- `28.370` gibi binlik mi ondalık mı olduğu belli olmayan tutarlar ve `03/04/2025` gibi tarihler tahmin edilmiyor, hata sayılıyor.
- Sadece son sürüm saklanıyor, eski portföylere dönülemiyor.
- Tek worker var. Büyük bir dosya işlenirken diğer bankalar sırada bekliyor.
- LLM eşlemeleri arayüzden onaylanamıyor veya düzeltilemiyor.
- Yeni banka eklemek migration istiyor. Kullanıcı ve rol yönetimi yok.
- Demo key'ler ve parolalar repoda açık, bağlantılar HTTP. Gerçek ortamda ikisi de değişmeli.

AI araçlarını nasıl kullandığım [AI_USAGE.md](AI_USAGE.md) dosyasında.

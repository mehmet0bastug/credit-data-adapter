# Finansal Veri Entegrasyon Adaptörü

[![ci](https://github.com/mehmet0bastug/credit-data-adapter/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/mehmet0bastug/credit-data-adapter/actions/workflows/ci.yml)

Üç bankanın (BANK001, BANK002, BANK003) kredi portföyünü harici bir servisten çeken, normalize eden, doğrulayan ve
PostgreSQL'deki warehouse şemasına atomik olarak yazan çok kiracılı sistem.

## Kurulum

Gereken tek şey Docker. `.env` dosyası şart değildir; varsayılanlar `.env.example` içindedir.

```bash
docker compose up --build
```

Arayüz: **http://localhost:8080**. Aşağıdaki demo key'lerden biriyle giriş yapın; hangi bankayı göreceğinizi key belirler.
Portlar doluysa `WEB_PORT`, `API_PORT`, `BANK_PORT` ve `DB_PORT` ile değiştirilebilir.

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

## Arayüz

| Sekme | İçerik |
|---|---|
| Genel bakış | Bakiye, WAC, WAM; aylık anapara, gecikme ve rating grafikleri |
| Yükle ve senkronize et | Tam veya kısmi CSV yükleme, sync başlatma, canlı durum ve geçmiş |
| Veri | Krediler ve ödeme planı, sunucu taraflı sayfalama |
| Doğrulama | Koda göre hata ve uyarılar; tıklayınca satır, kolon ve ham değer |
| Profil | Alan başına istatistikler ve boş oranı |
| AI eşlemeleri | Dil modeline sorulan kaynak değerler, atanan kod, model ve zaman |

Son sürüm reddedildiyse her sekmede "v5 reddedildi, v4 gösteriliyor" uyarısı çıkar. Ekran görüntüleri sentetik veriyle alındı.

![Genel bakış: bakiye, WAC, WAM ve portföy grafikleri](docs/images/overview.png)

![Doğrulama: reddedilen sürümün hataları, satır ve ham değerleriyle](docs/images/validation.png)

## API

Her istek `X-API-Key` ister; tenant key'den gelir. Hatalar tek biçimdedir: `{"error": {"code", "message"}}`.

| Endpoint | İş |
|---|---|
| `POST /api/sync` `{tenant_id, loan_type}` | Sync başlatır, 202 döner. Zaten süren iş varsa onu döner |
| `GET /api/sync/{id}`, `GET /api/sync?…` | Tek işin durumu, geçmiş ve aktif sürüm |
| `GET /api/data?…&dataset=credits\|payments&limit=&cursor=` | Satırlar; sürüm sayfalar arasında değişirse 409 |
| `GET /api/profiling?…&dataset=` | Kolon istatistikleri ve boş oranları |
| `GET /api/validation?…&sync_id=&severity=&code=&dataset=` | Son doğrulama raporu |
| `GET /api/portfolio?…` | Bakiye, WAC, WAM, gecikme, rating ve aylık anapara |
| `GET /api/mappings?tenant_id=` | Dil modelinin kategori eşlemeleri |
| `GET /api/me` | Key'in ait olduğu banka |
| `POST /api/upload` (multipart) | CSV'leri bankaya iletir; `mode=full\|update`, dosya başına en çok 250 MB |

`…` yerine `tenant_id=` ve `loan_type=RETAIL|COMMERCIAL` gelir.

### Case'in dört senaryosu, curl ile

```bash
KEY="X-API-Key: demo-api-key-001"
Q="tenant_id=BANK001&loan_type=RETAIL"
upload() { curl -s -H "$KEY" -F tenant_id=BANK001 -F loan_type=RETAIL \
  -F credits=@$1/credits.csv -F payments=@$1/payments.csv localhost:8000/api/upload; echo; }
sync() { curl -s -H "$KEY" -d '{"tenant_id":"BANK001","loan_type":"RETAIL"}' localhost:8000/api/sync > /dev/null; sleep 5; }
version() { curl -s -H "$KEY" "localhost:8000/api/sync?$Q&limit=1"; echo; }

# 1. BANK001 key'i BANK002 verisini açamaz: 403
curl -i -H "$KEY" "localhost:8000/api/data?tenant_id=BANK002&loan_type=RETAIL"

# 2. İki kredi tipi ayrı ayrı çekilir
curl -H "$KEY" "localhost:8000/api/data?$Q&limit=1"
curl -H "$KEY" "localhost:8000/api/data?tenant_id=BANK001&loan_type=COMMERCIAL&limit=1"

# 3. 1000 kredi, sonra 2000: warehouse'da 2000 (active.credit_rows)
python3 -m scripts.synthetic RETAIL 1000 data/s1 --seed 11 && upload data/s1 && sync && version
python3 -m scripts.synthetic RETAIL 2000 data/s2 --seed 12 && upload data/s2 && sync && version

# 4. Bozuk dosya: son iş "rejected", aktif sürüm ve 2000 kredi yerinde
python3 -m scripts.synthetic RETAIL 500 data/s3 --seed 13 --broken && upload data/s3 && sync && version
curl -H "$KEY" "localhost:8000/api/validation?$Q&severity=ERROR"
```

Bu komutlar BANK001'in demo verisini değiştirir. Baştan başlamak için: `docker compose down -v && docker compose up`
(indirilmiş dil modeli varsa onu da siler).

## Testler

```bash
make test
```

Testler gerçek Postgres'e karşı, demo verisinden ayrı `credit_test_*` veritabanlarında çalışır; bunlar her çalıştırmada
silinip yeniden kurulur. Case'in dört senaryosu `tests/test_case_scenarios.py` içindedir. Gerçek dosyalarla yapılan
referans testi, dosyalar repoda olmadığı için temiz klonda atlanır. Komut sonunda coverage raporu da yazılır; eşik yoktur.

Tarayıcı testi, sentetik demo verisiyle yeni açılmış bir ortam bekler (`docker compose up`, `data/raw/` yokken) ve Node ister:

```bash
cd tests/e2e && npm ci && npx playwright install chromium && npm test
```

CI her PR'da bunların hepsini, ayrıca lint, gitleaks (tüm git geçmişi), `pip-audit` ve `npm audit` çalıştırır. Tarayıcı testi kırılırsa
konteyner logları ve ekran görüntüsü `e2e-failure` adıyla saklanır.

## Büyük dosya ölçümü

Worker `mem_limit: 512m` ile çalışır. 206 MB ödeme planı (yaklaşık 2,4 milyon satır) ve 35 MB kredi dosyası (yaklaşık 230 bin satır), Apple
Silicon laptopta Docker Desktop ile, tek deneme:

| Aşama | Süre |
|---|---|
| Bankadan çekme | 8,7 sn |
| Normalizasyon ve doğrulama (Rust) | 7,2 sn |
| COPY, index, profil, değişim | 8,4 sn |
| **Toplam** | **24,4 sn** |

Worker sürecinin tepe belleği (`VmHWM`) 155 MB. Konteyner 512 MB sınırına disk önbelleğiyle ulaştı, OOM olmadı. Aynı dosyalar arayüzün
yolundan (nginx → API → banka) 4,2 saniyede yüklendi; API süreçleri en çok 73 MB kullandı.

Ölçümü tekrarlamak için (bilgisayarda `uv` ve Rust gerekir):

```bash
python3 -m scripts.make_large_csv krediler.csv odemeler.csv data/large --copies 10
uv run python -m scripts.measure_sync data/large/large_credits.csv data/large/large_payments.csv
```

## LLM ile kategori eşleme (isteğe bağlı)

Kuralların tanımadığı durum değerleri (`Kapandı`, `closed`, `KPL`) bir dil modeline sorulabilir. **Varsayılan kapalıdır**;
kapalıyken veya modele ulaşılamadığında bu değerler `UNKNOWN_CATEGORY` hatası olur ve sürüm reddedilir.

```bash
make up-llm     # sistemi yerel bir modelle (Ollama) başlatır; ilk seferde yaklaşık 5 GB model iner, Docker'a en az 7 GB bellek ayırın
make eval-llm   # modeli elle etiketlenmiş değerlerle sınar
```

`LLM_BASE_URL`, `LLM_MODEL` ve `LLM_API_KEY` ile OpenAI uyumlu başka bir sunucu da kullanılabilir (`.env.example`).

**Veri gizliliği kararı: model kendi ağımızda çalışır, değer dışarı çıkmaz.** Buna ek olarak:

- Modele yalnızca alan adı, izinli kodlar ve tek değer gider; satır, müşteri, kredi ve banka bilgisi gitmez.
- Değer gönderilmeden önce süzülür: en çok 32 karakter; yalnızca harf, rakam, boşluk ve `. _ -`; 4 ve üzeri ardışık rakam,
  `CUST_` veya `LOAN_` içeren değer gönderilmez. Böylece kolon kayarsa müşteri numarası modele gitmez.
- Bir sürümde 20'den çok farklı bilinmeyen değer varsa dosya bozuk sayılır ve model hiç çağrılmaz.
- Yanıt yalnızca `{"code": …}` biçimindeyse ve kod listede birebir varsa kabul edilir. Gerisi `UNKNOWN`.

**Ölçüm** (`make eval-llm`, sıcaklık 0, model başına bir çalıştırma, yalnızca CPU, Apple Silicon laptopta Docker). "Yanlış kod", `UNKNOWN` yerine hatalı
`ACTIVE`/`CLOSED` demektir; asıl risk odur, çünkü `UNKNOWN` yalnızca sürümü reddettirir. Prompt ilk listeye bakılarak düzeltildi;
ikinci liste önceden etiketlendi, ama model de bu sonuçlara bakılarak seçildi. Listeler küçük, sonuçlar kaba bir fikir verir.

| Model | İlk liste (26 değer) | İkinci liste (18 değer) | Değer başına |
|---|---|---|---|
| **`qwen2.5:7b`** (varsayılan) | 24 doğru, 2 yanlış kod | 15 doğru, 0 yanlış kod | 0,4–0,6 sn |
| `qwen2.5:3b` | 20 doğru, 3 yanlış kod | 11 doğru, 4 yanlış kod | 0,2–0,3 sn |
| `qwen2.5:1.5b` | 20 doğru, 5 yanlış kod | 10 doğru, 3 yanlış kod | 0,1–0,2 sn |
| `gemma3:4b` | 19 doğru, 3 yanlış kod | 9 doğru, 3 yanlış kod | 2,0 sn |

**Varsayılan model `Kapandı` ve `closed` değerlerini doğru eşliyor, `KPL`'ye ise yanlışlıkla `ACTIVE` diyor.** Prompt değişiklikleri ve
soruyu iki kez sormak bunu düzeltmedi. Bu yüzden LLM adımı varsayılan kapalıdır ve gerçek kullanımda eşlemeler gözden geçirilmelidir.

Yanlış bir eşlemeyi kalıcı düzeltmenin yolu değeri `contracts/*.toml` kurallarına eklemektir; kurallar modelden önce gelir.

## Multi-tenant kararı

**Paylaşılan tablolar + PostgreSQL Row Level Security.** Yalnızca `WHERE tenant_id = …` kullanılsaydı unutulan tek bir
filtre başka bankanın verisini sızdırırdı; RLS'te aynı hata boş sonuç döner. API, tablo sahibi olmayan ve `BYPASSRLS`
yetkisi bulunmayan `api_user` rolüyle bağlanır.

Tenant başına ayrı veritabanı daha güçlü bir ayrımdır, ama üç banka için migration ve işletim yükünü üçe katlar.
Regülasyon fiziksel ayrım isterse doğru seçim o olur. Ayrıntı: [Architecture.md](Architecture.md).

## Bilinen sınırlar

**Veri**
- Tek bir hata sürümün tamamını reddeder; hatalı satırı atlayıp kalanı yükleme seçeneği yoktur.
- Birimsiz 0–1 arası oran kesir sayılır (`0.5` = %50) ve uyarı verir. %0,5 kastedildiyse yanlış okunur.
- `03/04/2025` gibi gün ve ayı belirsiz tarihler tahmin edilmez, hata olur. `28.370` ve `28,370` tutarları da öyle: 28370 de olabilir, 28,37 de.
  Tutarları her zaman üç ondalıkla yazan bir banka bu yüzden reddedilir.
- Yalnızca en güncel sürüm saklanır; eski portföyler sorgulanamaz. İş geçmişi ve doğrulama raporları kalır.

**LLM adımı**
- Listede olan ama anlamca yanlış bir kod kontrolden geçer. Eşlemeler sekmede görünür, ama arayüzden onaylanamaz veya düzeltilemez.
- Kolon kayarsa yalnızca harflerden oluşan bir metin (örneğin bir ad) süzgeçten geçip yerel modele gidebilir.
- Model o an kapalıysa sürüm reddedilir ve kendiliğinden yeniden denenmez; "Şimdi senkronize et" gerekir.

**İşletim**
- Tek worker vardır; dataset'ler sırayla işlenir, büyük bir dosya diğer bankaları bekletir.
- Yeni banka eklemek migration ve yeni key ister. Key oluşturma ve iptal için arayüz, kullanıcı ve rol yönetimi yoktur.
- Demo key'ler ve parolalar repoda açık durur, bağlantılar HTTP'dir; gerçek ortamda ikisi de değişmelidir. İstek sınırlama (rate limit) yoktur.
- Banka servisi bir simülasyondur, veriyi diskte dosya olarak tutar.

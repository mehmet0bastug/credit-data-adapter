# CLAUDE.md: Finansal Veri Entegrasyon Adaptörü

Bankalardan kredi portföyü çeken, normalize eden, doğrulayan ve warehouse'a atomik olarak yazan çok
kiracılı bir sistem. Görev tanımı `docs/` altındaki PDF (repoda yok). Çelişki olursa PDF kazanır; fark
ettiğini söyle.

Çalışan uçtan uca akış her zaman ekstra özellikten önce gelir. Bu dosyadaki kararlar verilmiştir, yeniden tartışma.
Gerçek veriye ait ölçümler ve çalışma notları bu repoda değil, commit edilmeyen `CLAUDE.local.md` dosyasındadır.

---

## 1. Çalışma şekli

**Git.** Faz başına bir branch ve bir PR, hedefi her zaman `main`; merge commit ile birleştirilir, squash ve force-push yok. Commit'ler küçük ve tek
başına çalışır olsun. PR açıklaması: ne, neden, nasıl test edildi, kapsam dışı ne kaldı.

**Dil.** Dokümanlar ve arayüz Türkçe; kod, yorum, commit ve hata kodları İngilizce.

Belirsizlikte en basit güvenli seçeneği al, `Architecture.md` → "Varsayımlar"a tek satır yaz.

---

## 2. Mimari

```
Tarayıcı → nginx (React build) → api (Django) ──► Postgres
                                   │ upload          ├─ ops.*        tenant, key, sync_runs, issues
                                   ▼                 └─ warehouse.*  credits, payments, profiles
                              external_bank (FastAPI)       ▲
                                   ▲  NDJSON stream         │ COPY → staging → atomik değişim
                                   └──────── worker ── Rust çekirdeği (PyO3)
```

```
├── external_bank/     FastAPI. Dış sistem: adapter/api'den hiçbir şey import etmez
├── adapter/           Django'dan bağımsız Python paketi: client, pipeline, storage, profiling
│   └── rust_core/     PyO3 crate: parse, normalizasyon, satır ve çapraz dosya validation'ı
├── api/               Django projesi: auth, REST, ops modelleri, `run_worker` komutu
├── contracts/         4 TOML: kolon sözleşmesi (retail/commercial × credits/payments)
├── frontend/          React + Vite + TypeScript
├── scripts/           make_demo_data.py, make_large_csv.py
├── tests/             unit, integration, case senaryoları
├── docs/              case PDF'i, GITIGNORE
├── data/raw/          gerçek CSV'ler, GITIGNORE
└── README.md, Architecture.md, AI_USAGE.md, docker-compose.yml, .env.example, Makefile
```

| Karar | Seçim | Neden |
|---|---|---|
| Warehouse | Aynı Postgres'te ayrı `warehouse` şeması | Case transaction istiyor; veri, profil ve sürüm tek transaction'da değişir |
| Kuyruk | `ops.sync_runs` + tek worker servisi | Redis/Celery bu ölçekte sadece ek servis |
| Rust sınırı | Dosya girer, COPY dosyası ve rapor çıkar | Küçük ve anlatılabilir; ağ ve DB Python'da kalır |
| Banka servisi | FastAPI, ayrı süreç | Gerçekten dış sistem gibi davranır |
| Auth | API key, tenant key'den gelir | Basit, iptal edilebilir |
| Frontend | React; nginx aynı origin'den `/api`'yi proxy'ler | CORS derdi yok |

Python 3.14, Django 5.2 LTS, güncel PyO3/maturin, Postgres 17 veya 18. Sürümleri ezberden yazma; PyPI,
crates.io ve Docker Hub'dan doğrula, lock dosyalarını (`uv.lock`, `Cargo.lock`, `package-lock.json`) commit'le.

**Yapma:** Kafka, Redis, Celery, Kubernetes, dbt, ORM üzerinden toplu yazma, mikroservis bölme, genel amaçlı
kural motoru, kullanıcı/rol yönetimi. Gereken yerde bunları neden seçmediğimizi bir cümleyle yaz.

---

## 3. Veri

Kolonların tek kaynağı `contracts/*.toml`. Bireysel ve ticari kredi dosyalarının kolonları ve sırası **farklıdır**; ödeme
planlarınınki aynıdır. Kolonlara asla sıra numarasıyla erişme.

- Oranlar **yüzde puan** gelir (`18.5` = %18,5). `default_probability` ise zaten 0–1, **100'e bölünmez**.
- Anlamı verilmemiş kodları (`customer_type` gibi) olduğu gibi sakla, **anlam uydurma**. Ortak müşteri tablosu **kurma**.
- Para birimi kolonu yok. Arayüzde ₺ yazma, "tutar" de.
- Kirli örnekler (`Kapalı`, `Paid`, `1850 bps`, `15.01.2024`) için fixture'ları sentetik üret.

**Referans sayılar** gerçek veriden hesaplanır ve repoya girmez. Testler onları commit edilmeyen `data/reference.json`
dosyasından okur; dosya yoksa açıkça skip eder. Tutmuyorsa sayıyı değil kodu düzelt.

**Bankalara bölme** (`make_demo_data.py`): `int(sha256(customer_id), 16) % 3 + 1` → BANK00n. Python'ın `hash()`'i her süreçte
değişir, kullanma. Ödemeler kredisini takip eder. `data/raw/` yoksa script aynı kolonlarla sentetik veri üretir; böylece temiz
bir klonda `docker compose up` sonrası 3 banka dolu gelir.

---

## 4. Harici banka servisi

| Endpoint | Davranış |
|---|---|
| `POST /v1/{tenant}/{loan_type}/upload` | `credits` + `payments` CSV'leri **birlikte**; tam değişim, yeni sürüm |
| `POST /v1/{tenant}/{loan_type}/update` | Biri veya ikisi; anahtara göre upsert, yeni sürüm |
| `GET /v1/{tenant}/{loan_type}/metadata` | sürüm, checksum, satır sayıları, zaman |
| `GET /v1/{tenant}/{loan_type}/{credits\|payments}?version=N` | JSON; `Accept: application/x-ndjson` ile stream |

- **İki dosya tek sürümdür.** Ayrı yüklenirse adaptör yeni kredilerle eski ödemeleri görür ve hepsini sahipsiz sayar.
- Son 2 sürümü sakla. Adaptör iki dosyayı aynı `version` ile çeker; sürüm silinmişse 410 döner, adaptör baştan başlar.
- NDJSON: ilk satır `{"version":…,"columns":[…]}`, sonra her satır bir dizi, son satır `{"end":true,"rows":N}`.
  **Son satır yoksa veya sayı tutmuyorsa aktarım yarım kalmıştır**: `failed`, asla yükleme.
- Bütün değerler ham string döner. Banka veriyi düzeltmez, doğrulama adaptörün işidir.
- Saklama: diskte CSV + JSON manifest. Yeni sürüm geçici dosyaya yazılır, `rename` ile yayınlanır. `update` eski
  dosyayı stream ederek birleştirir; bellekte yalnızca gelen parça durur.
- UTF-8 (BOM olabilir), olmazsa cp1254. Ayraç başlıktan bulunur (`;` veya `,`).
- Banka başına ayrı `X-Bank-Key`.

---

## 5. Normalizasyon ve validation (Rust)

`contracts/*.toml` tek doğru kaynaktır: kolon adı, tip, zorunluluk, aralık, kategori eşlemesi. Rust ve Python
aynı dosyayı okur. Bir test, sözleşme kolonlarının DB kolonlarıyla aynı olduğunu doğrular. Aralık veya kategori
değiştirmek Rust değişikliği gerektirmemeli.

**Tarih:** `YYYYMMDD`, `DD.MM.YYYY`, `YYYY-MM-DD` → `date`. Takvimde olmayan gün (`20250230`) hatadır. `03/04/2025`
gün mü ay mı belli olmadığı için hatadır, tahmin etme.

**Oran** (`rate_percent`) → `NUMERIC`, ondalık kesir:

| Girdi | Sonuç | Not |
|---|---|---|
| `18.5%`, `%18,5` | 0,185 | |
| `1850 bps` | 0,185 | |
| `18.5` (≥ 1) | 0,185 | Yüzde puan |
| `0.185` (0 < x < 1) | 0,185 | Kesir kabul edilir, `RATE_ASSUMED_FRACTION` uyarısı |
| `1` | 0,01 | Sınır değeri yüzde puandır; testte sabitle |

Birimsiz `0.5` ile %0,5 kastedilmiş olabilir; bu risk uyarıyla görünür kalır ve dokümanda yazılır.

**Sayı:** Tek ayraç ondalıktır. İkisi de varsa sondaki ondalıktır (`1.234,56` ve `1,234.56`). Tutar, tam sayı ve bps'te `28.370` ve
`28,370` belirsizdir: `AMBIGUOUS_NUMBER`, tahmin etme. Para ve oran için
`rust_decimal`, **asla f64**.

**Kategori:** Önce katla: NFKC, trim, `İ I ı i → i`, `ş→s` vb., küçük harf. Düz `to_lowercase()` Türkçe `İ`'yi bozar.
- `loan_status_code`, `installment_status` → `ACTIVE` (`A`, `Açık`, `Aktif`, `Active`, `Open`) veya
  `CLOSED` (`K`, `Kapalı`, `Paid`, `Ödendi`)
- `insurance_included` → boolean (`E`/`H`, `Evet`/`Hayır`, `Yes`/`No`)
- `Kapandı`, `closed` ve `KPL`'yi kurallara **ekleme**. Case bunları LLM örneği olarak veriyor.
- Eşleşmeyen değer → `UNKNOWN` ve `UNKNOWN_CATEGORY` hatası.

**Kabul politikası.** Tek bir ERROR bile varsa sürümün tamamı reddedilir ve eski veri kalır. Satır atlayıp devam
etmiyoruz: ABS havuzunda sessizce eksilen kredi, toplam bakiyeyi yanlış gösterir. Rust ilk hatada durmaz, dosyayı
sonuna kadar tarar.

| ERROR | |
|---|---|
| Yapı | `MISSING_COLUMN`, `ROW_WIDTH_MISMATCH`, `EMPTY_DATASET` (boş dosya eski veriyi silmesin) |
| Alan | `REQUIRED_EMPTY`, `INVALID_DATE`, `INVALID_NUMBER`, `AMBIGUOUS_NUMBER`, `OUT_OF_RANGE`, `UNKNOWN_CATEGORY` |
| Anahtar | `DUPLICATE_LOAN`, `DUPLICATE_INSTALLMENT` (kredi + taksit no) |
| Çapraz dosya | `ORPHAN_PAYMENT` |
| Tarih mantığı | `MATURITY_BEFORE_START` |

Aşağıdakiler **WARNING**'dir: kaynak sistemlerde sık görülür ve tek başına veriyi kullanılamaz yapmaz.

| WARNING |
|---|
| `INSTALLMENT_COUNT_MISMATCH` (toplam ≠ kalan + ödenen) |
| `OUTSTANDING_GT_TOTAL` |
| `ZERO_TOTAL_INSTALLMENTS` |
| `BALANCE_GT_ORIGINAL` |
| `PLAN_ROWS_MISMATCH` (plan satırı ≠ toplam taksit) |
| `PAID_COUNT_MISMATCH` (ödenen ≠ CLOSED satır) |
| `ACTIVE_WITH_ZERO_PRINCIPAL` |

Ayrıca `CREDIT_WITHOUT_PLAN`, `UNEXPECTED_COLUMN`, `RATE_ASSUMED_FRACTION`. Vadesinden önce ödeme sorun değildir.
"Taksit = bileşenler toplamı" kuralı **ekleme**.

**Sorun kaydı:** kod başına toplam sayı + sürüm başına ilk 1.000 ayrıntı (dosya, satır, kolon, ham değer, mesaj).
2 milyon hatalı satır 2 milyon kayıt üretmemeli.

**Rust kuralları:** stream oku; bellekte yalnızca kredi indeksi ve anahtar kümesi dursun. Bozuk veri asla panic
üretmez; test dışı kodda `unwrap`/`expect` yok (clippy ile zorla). Uzun işte GIL'i bırak. Crate küçük ve modüllere ayrılmış
olsun (`date.rs`, `rate.rs`, `category.rs`, `validate.rs`…).

---

## 6. Warehouse ve sync

**Tablolar:** `warehouse.credits` ve `warehouse.payments`, önce `tenant_id`, sonra `loan_type` ile LIST partition: tablo
başına 6 yaprak. İki kredi tipi tek tabloda; tipe özel kolonlar nullable. Her satırda `snapshot_version` bulunur.
Payments → credits için FK **yok** (partition değişimini engeller); yerine `ORPHAN_PAYMENT` kontrolü var.

**Akış**
1. Metadata oku. Sürüm ve checksum aktifle aynıysa `no_change`.
2. İki dosyayı diske stream et, bütünlüğünü doğrula.
3. Rust: normalize et, doğrula, COPY dosyaları üret. ERROR varsa sorunları yaz, `rejected`. **Warehouse'a dokunulmadı.**
4. `warehouse.stg_*` tablolarını oluştur, COPY et, sonra PK ve index'leri, sonra
   `CHECK (tenant_id = … AND loan_type = …)` ekle. Satır sayısını raporla karşılaştır.
5. Profili staging üzerinde SQL ile hesapla.
6. **Tek kısa transaction:** `lock_timeout = 5s`; credits ve payments (hep bu sırayla) için eski yaprağı DETACH + DROP,
   staging'i ATTACH; profili ve aktif sürümü yaz. Lock zaman aşımında yalnızca bu adımı birkaç kez dene.

**Postgres 16'da denendi, bunlara güven:**
- RLS açık ana tabloya `COPY FROM` **hata verir**. Bu yüzden staging'e yazılır.
- Önceden eklenen CHECK sayesinde ATTACH tabloyu taramaz, kilit kısa sürer.
- DETACH + DROP + ATTACH bütünüyle geri alınabilir; ROLLBACK sonrası eski veri yerinde.
- 4 paralel okuyucuyla 41 değişimde 600 okuma: hata yok, credits/payments sürüm karışması yok.
- **Tuzak:** Sorguda açık `tenant_id = …` filtresi yoksa RLS doğru sonuç verir ama bütün partition'ları kilitler; bir
  bankanın okuması başka bankanın sync'ini bekletir. **Her sorguda açık tenant ve loan_type filtresi + RLS birlikte.**

**İzolasyon (README'de istenen karar):** paylaşılan tablolar + Row Level Security. Yalnızca `WHERE` kullanılsa unutulan
bir filtre veri sızdırır; RLS'te yalnızca kendi bankasının satırları döner. Tenant başına DB daha güçlü ama bu ölçekte migration ve işletim yükü
fazla. Regülasyon fiziksel ayrım isterse o seçilir.
- Roller: `loader` (warehouse sahibi, worker) ve `api_user` (yalnızca ana tablolarda SELECT; yapraklara erişimi yok,
  superuser değil, `BYPASSRLS` yok).
- `ENABLE` + `FORCE ROW LEVEL SECURITY`; politika `current_setting('app.tenant_id', true)`.
- Tenant, transaction içinde `set_config('app.tenant_id', …, true)` ile tek bir yardımcıdan verilir. Yanıt transaction
  bitmeden hazırlanmalı: `StreamingHttpResponse` transaction dışında çalışır ve boş döner.
- Tenant verisi taşıyan `ops` tabloları da (sync_runs, issues, eşlemeler) RLS altındadır.
- API key çözümleme tenant bilinmeden önce olur: `SECURITY DEFINER` fonksiyon, yalnızca hash → tenant döner.

**Sync durumları:** `queued → fetching → validating → loading → succeeded`; diğer sonlar `no_change`, `rejected`
(veri kötü), `failed` (teknik hata). Arayüz son ikisini ayrı göstermeli.
- Worker `POLL_INTERVAL_SECONDS` (varsayılan 15) aralığıyla metadata'ya bakar.
- **Reddedilmiş sürüm otomatik olarak tekrar denenmez**; yeni sürümü veya elle tetiklemeyi bekler. Ağ hataları
  backoff ile en fazla 3 kez denenir.
- Sürüm karşılaştırması `!=` ile yapılır, `>` ile değil: banka sıfırlanırsa numara küçülebilir.
- (tenant, loan_type) başına tek aktif iş: kısmi unique index. İkinci `POST /api/sync` mevcut işi döner.
- Worker, dataset için Postgres advisory lock tutar. Ölürse kilit düşer; başlangıçta kilidi boşta olan yarım işler
  yeniden kuyruğa alınır, artık staging tabloları ve geçici dosyalar silinir. Lease veya fencing token kurma.
- HTTP ve LLM çağrıları DB transaction'ı dışında yapılır.

**200MB:** worker `mem_limit: 512m` ile çalışır; bellek iddiasının kanıtı budur. `make_large_csv.py`, veriyi kredi numarasına
kopya soneki ekleyerek çoğaltır. Süre ve tepe belleği **ölç**, README'ye yalnızca ölçülen sayıyı yaz.

---

## 7. REST API

| Endpoint | Not |
|---|---|
| `POST /api/sync` `{tenant_id, loan_type}` | 202 + `sync_id` |
| `GET /api/sync/{id}`, `GET /api/sync?tenant_id=&loan_type=` | durum ve geçmiş |
| `GET /api/data?tenant_id=&loan_type=` | `dataset=credits\|payments` (varsayılan credits), `limit` (en çok 1000), `cursor` |
| `GET /api/profiling?tenant_id=&loan_type=` | `dataset` aynı |
| `GET /api/validation?tenant_id=&loan_type=` | son sürümün özeti ve ayrıntıları, `sync_id`, `code`, `severity` filtreleri |
| `GET /api/portfolio?tenant_id=&loan_type=` | grafikler için hazır toplamlar |
| `POST /api/upload` | CSV'leri bankaya stream eder; `mode=full\|update` |
| `GET /healthz` | auth'suz tek endpoint |

- Yetki **her zaman key'den** gelir. İstekteki `tenant_id` key'inkiyle uyuşmazsa 403; mesaj tenant'ın var olup
  olmadığını belli etmez. Parametre yoksa 400. Başka tenant'ın `sync_id`'si 404.
- `X-API-Key` SHA-256 olarak saklanır. Demo key'ler compose varsayılanlarından seed edilir
  (`.env` şart değil), açıkça `demo-` ile başlar.
- `/api/data` keyset pagination kullanır (OFFSET değil). Cursor sürümü taşır; sayfalar arasında veri değiştiyse 409.
  Yanıtta `snapshot_version` vardır. Para ve oranlar string döner.
- Veri yoksa 200, boş liste ve `snapshot_version: null`.
- Hata biçimi tek: `{"error": {"code", "message"}}`. Stack trace ve SQL sızmaz.
- 250MB üstü yükleme 413. nginx'te `client_max_body_size` varsayılanı 1MB'dır, ayarla.

**Profil** (normalize veri, değişimle aynı transaction'da yazılır):
- Sayısal: min, max, avg, `stddev_samp`. Tarihler: min, max.
- Kategorik ve kimlik alanları: unique sayısı; kategorik için en sık değer ve sayısı.
- **Her alan:** boş oranı. Tamamen boş kolon sıfıra bölme veya hata üretmemeli.
- Sayı görünen kodlar (`sector_code`, `risk_class`, `customer_segment`, `loan_product_type`, rating'ler) sözleşmede **kategoriktir**;
  "ortalama sektör kodu" hesaplama.

**Portföy:** kredi sayısı, toplam bakiye, WAC (Σ bakiye×faiz / Σ bakiye), WAM, gecikme dağılımı (0, 1–30, 31–60, 61–90, 90+),
aylara göre kalan anapara, rating dağılımı. **Referans tarih bugün değil**, verideki en son `actual_payment_date` veya
`loan_start_date`'tir; bugünü kullanırsan vadeler geçmişte kalır.

---

## 8. Frontend

Dashboard tek başına yetmez: case yükleme, sync, görselleştirme ve hata gösterimi istiyor.

- **Giriş:** API key. `sessionStorage`'da tutulur, URL'ye yazılmaz. Üstte banka adı ve RETAIL/COMMERCIAL seçimi.
1. **Genel Bakış:** kredi sayısı, toplam bakiye, WAC, WAM; gecikme dağılımı, aylık anapara projeksiyonu, rating dağılımı.
   Aktif sürüm ve son sync zamanı. Son sürüm reddedildiyse belirgin bir uyarı: "v5 reddedildi, v4 gösteriliyor."
   Gecikme verisinin tamamı 0 ise grafik yerine bunu söyleyen bir cümle.
2. **Yükle ve Senkronize Et:** iki dosya alanı, tam/kısmi seçimi, yükleme ilerlemesi, sync butonu, canlı durum, geçmiş.
3. **Veri:** krediler ve ödemeler, sunucu taraflı sayfalama.
4. **Doğrulama:** koda göre özet (hata ve uyarı ayrı), tıklayınca satır, kolon ve ham değer.
5. **Profil:** alan başına istatistik tablosu ve boş oranı çubuğu.
6. (Bonus) **AI Eşlemeleri:** kaynak değer, atanan kod, model, zaman.

Her sayfada yükleniyor, boş ve hata durumları olmalı. Sayılar `tr-TR` biçiminde. Tek grafik kütüphanesi (Recharts), sade
bir tasarım, erişilebilir renkler; renk tek başına anlam taşımasın. Ham CSV değerleri düz metin basılır,
`dangerouslySetInnerHTML` yok. Bitince tarayıcıda gerçekten aç, her sekmenin ekran görüntüsüne bak.

---

## 9. Bonus: LLM ile kategori eşleme

Yalnızca `UNKNOWN_CATEGORY` için çalışır: Rust bilinmeyen değerleri döner → Python çözer → çözülen varsa Rust ek
eşlemeyle bir kez daha çalışır. Geri kalan her şey bölüm 5'teki gibi reddedilir.

- **Sağlayıcı:** OpenAI uyumlu tek bir HTTP istemcisi (`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`). Böylece Ollama veya
  vLLM gibi self-hosted bir modelle de çalışır; değer dışarı çıkmaz. Varsayılan **kapalı**; compose'da `llm` profili
  küçük bir modelle Ollama başlatır. Sistem LLM'siz eksiksiz çalışmalı.
- **Ne gider:** alan adı, izinli kodlar ve tek değer. Satır, müşteri ve kredi bilgisi asla.
- **Çağrı öncesi filtre:** en çok 32 karakter; yalnızca harf, rakam, boşluk ve `. _ -`; 4 ve üzeri ardışık rakam veya
  `CUST_`/`LOAN_` içeren değer gönderilmez. Kolon kayması olursa müşteri numarası durum alanına düşebilir, bu filtre onu
  da durdurur. Sürüm başına en çok 20 farklı değer; fazlası bozuk dosya işaretidir, hiç çağırma.
- **Prompt injection:** değer talimat metnine eklenmez, JSON alanı olarak veri diye verilir. Asıl savunma çıktıdadır:
  yanıt `{"code": …}` olmalı ve **birebir** enum'da bulunmalı. Fazlası, belirsizi veya listede olmayanı `UNKNOWN`.
- `temperature` 0, kısa timeout, tek retry. Erişilemezse `UNKNOWN`. Ağ hatası cache'lenmez, geçerli yanıt cache'lenir.
- **Cache ve kayıt aynı tablo:** `ops.category_mappings` (tenant, alan, katlanmış değer, ham değer, kod, model, prompt
  sürümü, zaman). Tenant bazlıdır; ortak cache bir bankanın değerini diğerine gösterir.
- Listede olan ama anlamca yanlış bir kod (`KPL DEĞİL` → `CLOSED`) enum kontrolünden geçer. Bunu bilinen sınır olarak yaz.
- Testlerde istemci mock'lanır. Zaman kalırsa 20–30 etiketli değerle ayrı bir `make eval-llm` komutu: doğruluğu ölç,
  CI'a koyma, README'ye yalnızca gerçekten ölçtüğün sonucu yaz.

---

## 10. Testler

Kural yazmadan önce riskli girdileri tablo halinde çıkar, sonra parametrik test yap. Testler gerçek Postgres kullanır,
harici servise çıkmaz ve `make test` ile çalışır.

**Case senaryoları** `tests/test_case_scenarios.py` içinde, HTTP üzerinden uçtan uca, adları case'teki numaralarla:
1. 3 tenant yüklü; BANK001 key'iyle yalnızca BANK001 gelir, `tenant_id=BANK002` 403
2. RETAIL ve COMMERCIAL ayrı ayrı çekilir; birini yenilemek diğerini değiştirmez
3. 1.000 kredi, sonra 2.000 → tam 2.000
4. Geçerli, sonra geçersiz → eski satırlar, eski profil ve eski `snapshot_version` aynen duruyor

**Diğer kritik testler**
- Referans sayılar (`data/reference.json` ve `data/raw/` varsa; yoksa açıkça skip)
- Değişim transaction'ının ortasında hata → eski veri duruyor
- Yarım kalan NDJSON, boş dosya, yanlış tipin dosyası, sahipsiz ödeme, `İ`/`ı` katlama, `20250230`, oran sınırları
- Reddedilmiş sürüm poll'da tekrar denenmiyor; aynı anda iki sync tek iş üretiyor
- **Meta testler:** `/healthz` dışındaki her route key'siz 401; tenant taşıyan her tabloda FORCE RLS; açık filtre
  olmadan bile `api_user` başka tenant'ı göremiyor

Eşzamanlılık testleri `sleep`'e dayanmasın. **Testi geçirmek için testi veya referans sayıyı gevşetme**; önce hangisinin
yanlış olduğunu bul ve yaz.

**CI** (tek GitHub Actions dosyası): ruff, `cargo fmt`/`clippy -D warnings`/`cargo test`, pytest (coverage raporuyla), frontend build,
tarayıcı testi (`tests/e2e`), gitleaks, pip-audit, npm audit. Coverage eşiği koyma.

---

## 11. Güvenlik

- **Gerçek CSV'ler, case PDF/DOCX'i ve `.env` asla commit edilmez.** Maskeli de olsa veri şirkete ait ve paylaşma izni
  verilmedi. `git add -f` yasak. Fixture'lar sentetiktir; gerçek dosyadan satır kopyalama.
- Her push'tan önce çalıştır; çıktı boş olmalı (sentetik fixture'lar hariç). Doluysa push'lama:
  `git log --all --name-only --pretty=format: | sort -u | grep -Ei '\.(csv|pdf|docx|pem|key)$|(^|/)\.env$' | grep -v '^tests/fixtures/'`
- Yanlışlıkla bir şey push'landıysa dur ve hemen kullanıcıya söyle. Kendi başına geçmişi yeniden yazma.
- `.env`'yi `source` etme, secret'ı ekrana veya loga basma.
- SQL'de değerler bağlı parametre, tanımlayıcılar `psycopg.sql.Identifier`. f-string ile SQL kurma. Tenant ve
  loan_type izinli listeden gelir.
- Loglarda satır içeriği yok; yalnızca sync_id, tenant, sürüm, sayılar ve süre.
- Kişisel bilgi hiçbir dosyaya, commit'e veya PR'a yazılmaz.

**`.gitignore`** (aynen kullan, gerekirse ekle):

```gitignore
# Real bank data and case files: never publish
/data/
*.csv
*.pdf
*.docx
!/tests/fixtures/**/*.csv

# Secrets
.env
.env.*
!.env.example
*.pem
*.key

# Python
__pycache__/
*.py[cod]
.venv/
*.egg-info/
.pytest_cache/
.ruff_cache/
.coverage
htmlcov/

# Rust
target/
*.so
*.pyd

# Frontend
node_modules/
dist/
*.tsbuildinfo

# Runtime files
*.log
*.ndjson
/tmp/

# OS, editor, local agent settings
.DS_Store
.idea/
.vscode/
.claude/settings.local.json
CLAUDE.local.md
```

---

## 12. Dokümanlar

Case tam olarak üç doküman istiyor; `DECISIONS.md` veya `AGENTS.md` açma, kararlar `Architecture.md`'ye gider. Her fazda
güncelle, sona bırakma. Kısa ve somut yaz.

- **README.md:** ne yaptığı, tek komutla kurulum, demo key'ler, multi-tenant kararı ve nedeni, testler, curl örnekleri
  (4 senaryo dahil), 200MB ölçümü, LLM veri gizliliği kararı, bilinen sınırlar.
- **Architecture.md:** diyagram (Mermaid), sync akışı, tablolar, hata durumları, varsayımlar. Önemli kararlar için kısa
  bölümler: karar, alternatifler, neden, bedeli, neyin fikri değiştireceği.
- **AI_USAGE.md:** case'in beş sorusu başlık olsun: araçlar; en önemli 3–5 prompt; AI'ın yanlış, eksik veya riskli
  önerileri ve nasıl düzeltildikleri; doğrulama; AI kullanılmayan yerler.

**AI_USAGE.md dürüst olmak zorunda.** Hata **olduğu anda** kaydet: ne önerildi, nasıl fark edildi (test, ölçüm, kullanıcı),
ne değişti. Olay uydurma, abartma, kullanıcının yapmadığı incelemeyi yapmış gibi yazma. Yalnızca kullanıcının bilebileceği yerlere
`[KULLANICI: …]` bırak ve teslimden önce listele. İlk kayıt, kodlamadan önce olanlardır: Claude ile sohbette case okundu,
dört CSV pandas ile profillendi, partition değişimi Postgres 16'da denendi, bu dosya yazıldı. Deneme sırasında RLS'in tek başına
diğer tenant'ların partition'larını da kilitlediği görüldü ve açık filtre kuralı eklendi.

---

## 13. Bitti sayılması için

- [ ] Boş bir klasöre temiz klon, `.env` olmadan: `docker compose up --build` çalışıyor, 3 banka dolu geliyor
- [ ] 4 case senaryosu ve tüm testler yeşil; README'deki her komut gerçekten çalıştırıldı
- [ ] Gerçek veride referans sayılar tutuyor
- [ ] 200MB dosya, 512MB sınırlı worker ile yüklendi; süre ve bellek README'de
- [ ] Tarayıcıda: giriş → yükle → sync → veri → doğrulama → profil. Bozuk dosyada eski veri ve uyarı görünüyor
- [ ] Repo public ve bütün PR'lar `main`'e birleşmiş; bölüm 11'deki geçmiş kontrolü boş dönüyor
- [ ] Üç doküman tamam, `[KULLANICI: …]` notları listelendi
- [ ] Yapılmayanlar README'de açıkça yazıyor

Çalıştırmadığın bir şey için "çalışıyor" deme. Bitince tamamlananı, eksik kalanı ve kullanıcının elle yapacaklarını kısa yaz.

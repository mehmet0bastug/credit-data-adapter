# Mimari

```mermaid
flowchart LR
  B[Tarayıcı] --> N[nginx + React]
  N --> A[api · Django]
  A -->|api_user, RLS| P[(PostgreSQL<br/>ops + warehouse)]
  A -->|CSV yükleme| X[external_bank · FastAPI]
  W[worker] -->|NDJSON stream| X
  W --> R[Rust çekirdeği · PyO3]
  W -->|loader: COPY, partition değişimi| P
  W -.->|isteğe bağlı: bilinmeyen kategori| L[Yerel LLM · Ollama]
```

## Tablolar

| Tablo | İçerik |
|---|---|
| `ops.tenants`, `ops.api_keys` | Bankalar ve key hash'leri. `api_user` ikisini de okuyamaz |
| `ops.sync_runs` | İş kuyruğu ve sync geçmişi. Dataset başına tek aktif iş (kısmi unique index) |
| `ops.sync_issue_counts`, `ops.sync_issues` | Kod başına kesin toplam; ayrıntılar sürüm başına sınırlı |
| `ops.category_mappings` | LLM yanıtları: hem cache hem kayıt. Tenant bazlı, RLS altında |
| `warehouse.credits`, `warehouse.payments` | Güncel veri. `tenant_id`, sonra `loan_type` ile LIST partition |
| `warehouse.snapshots`, `warehouse.profiles` | Aktif sürüm ve profil. Partition değişimiyle aynı transaction'da yazılır |

Kolonların tek kaynağı `contracts/*.toml`. Tabloyla uyuşmazsa `tests/test_contracts.py` kırılır.

## Sync akışı

```mermaid
stateDiagram-v2
  [*] --> queued: elle veya poll
  queued --> fetching
  fetching --> no_change: sürüm aynı
  fetching --> validating: iki dosya eksiksiz indi
  fetching --> failed: banka hatası, 3 deneme
  validating --> rejected: en az bir ERROR
  validating --> loading
  loading --> succeeded: tek transaction
  loading --> failed: eski veri yerinde
```

1. Worker 15 saniyede bir her bankanın metadata'sına bakar; sürüm veya checksum farklıysa iş kuyruğa girer.
2. Kredi ve ödeme dosyaları aynı sürüm numarasıyla NDJSON olarak diske iner. Son satırdaki sayı tutmuyorsa aktarım yarımdır.
3. Rust çekirdeği iki dosyayı baştan sona okur; normalize eder, doğrular, COPY dosyası ve rapor üretir.
   Tek hata türü bilinmeyen kategoriyse ve LLM açıksa değerler modele sorulur, çözülen varsa Rust bir kez daha çalışır.
4. Veri staging tablosuna yazılır, index'lenir, profili çıkarılır. Bu sırada okuyucular eski veriyi görür.
5. Kısa bir transaction eski partition'ı yenisiyle değiştirir; profil, aktif sürüm ve iş durumu da aynı anda yazılır.

| Durum | Anlamı | Otomatik tekrar |
|---|---|---|
| `rejected` | Veri kötü | Hayır; yeni sürüm veya elle tetikleme bekler |
| `failed` | Teknik hata | Poll 5 dakika sonra yeniden dener |

Worker işi yaparken dataset için advisory lock tutar. Ölürse kilit kendiliğinden düşer; açılışta yarım iş yeniden kuyruğa
girer, artık staging tabloları ve geçici dosyalar silinir. Üç kez yarım kalan iş `WORKER_CRASHED` ile kapanır.

## Kararlar

### Tenant izolasyonu: RLS + her sorguda açık filtre
- **Alternatifler:** yalnızca `WHERE`; tenant başına şema; tenant başına veritabanı.
- **Neden:** Unutulan filtre veri sızdırmaz, yalnızca kendi bankasının satırları döner. `FORCE` sayesinde politika tablo sahibi `loader` için de geçerli.
- **Bedeli:** RLS tek başına bütün partition'ları kilitler; bu yüzden açık `tenant_id` ve `loan_type` filtresi de zorunlu.
- **Fikri ne değiştirir:** Fiziksel ayrım isteyen bir regülasyon.

### Atomik değişim: staging tablosu + DETACH/ATTACH
- **Alternatifler:** `DELETE` + `INSERT`; sürüm kolonu ve görünür sürüm işaretçisi.
- **Neden:** Yükleme, index ve profil kilitsiz hazırlanır; değişimin kendisi kısadır ve bütünüyle geri alınabilir.
- **Ölçüm (Postgres 18.7, 500.000 satır, tek deneme):** değişim 2,2 ms. Önceden eklenen `CHECK` sayesinde ATTACH tabloyu taramadı.
- **Bedeli:** Partition DDL'i ve kilit kuralları. Yeni banka eklemek migration gerektirir.

### Kilit davranışı (Postgres 18.7'de denendi)

BANK001 değişimi sürerken BANK002 okuması:

| Sorgu | Sonuç |
|---|---|
| Açık `tenant_id` + `loan_type` filtresi | Beklemedi |
| Yalnızca RLS | Bekledi |
| Açık filtre, ama sunucu tarafı prepared statement ve generic plan | Bekledi |

Son satır yüzünden API sorgularında sunucu tarafı prepared statement kullanılmaz.

### Tek hata bütün sürümü reddeder
- **Alternatif:** hatalı satırı atlayıp devam etmek.
- **Neden:** ABS havuzunda sessizce eksilen bir kredi toplam bakiyeyi yanlış gösterir.
- **Bedeli:** Tek bozuk satır bütün dosyayı durdurur. Rapor bütün hataları bir kerede verir, banka tek seferde düzeltebilir.
- **Fikri ne değiştirir:** Kısmi yüklemeyi açıkça kabul eden bir iş kuralı.

### Kuyruk Postgres'te
Redis veya Celery tek worker ve altı dataset için yalnızca ek servis olurdu. `ops.sync_runs` hem kuyruk hem geçmiştir.

### LLM yalnızca bilinmeyen kategoriler için, kurallardan sonra
- **Alternatifler:** bütün değerleri modele sormak; benzerlik eşiğiyle eşlemek; dışarıdaki bir API.
- **Neden:** Kural varken model gereksiz, yavaş ve denetlenmesi zor. Yerel model veriyi ağ dışına çıkarmaz. HTTP çağrısı DB
  transaction'ı dışındadır; model çökerse sync yalnızca LLM'siz haline döner.
- **Prompt injection:** Değer talimata eklenmez, JSON alanı olarak gider. Asıl savunma çıktıdadır: yanıt izinli kodlardan biri
  değilse yok sayılır. En kötü durumda saldırgan, zaten kendi dosyasına yazabileceği bir kodu seçtirmiş olur.
- **Cache:** Anahtar tenant, alan, katlanmış değer, model ve prompt sürümüdür. Ortak cache bir bankanın değerini diğerine
  gösterirdi. "Bilmiyorum" yanıtı da saklanır, ağ hatası ve geçersiz yanıt saklanmaz.
- **Bedeli:** Listede olan ama anlamca yanlış kod (`KPL DEĞİL` → `CLOSED`) enum kontrolünden geçer.
- **Fikri ne değiştirir:** Eşlemelerin insan onayından geçmesi istenirse yanıt önce öneri olarak kaydedilir.

### Arayüz: React, aynı origin
nginx derlenmiş dosyaları sunar ve `/api`'yi Django'ya iletir; CORS gerekmez. Key `sessionStorage`'dadır, URL'ye yazılmaz.
Ham CSV değerleri React tarafından düz metin basılır; ayrıca CSP satır içi script'i engeller.

### API key çözümleme RLS dışında
Key çözülmeden tenant bilinmez, dolayısıyla `ops.api_keys` RLS altına giremez. `api_user`'ın tabloda hiçbir yetkisi yoktur;
yalnızca hash'i tenant'a çeviren `ops.resolve_api_key` fonksiyonunu çağırabilir.

## Varsayımlar

- Oran aralıkları normalize değere uygulanır: faiz en çok 5 (%500), KKDF ve BSMV en çok 1 (%100).
- Metin alanları en çok 64, kod alanları en çok 32 karakterdir; uzunu kolon kayması sayılır.
- Tutar ve oranlar hassasiyet sınırı olmayan `NUMERIC`'tir; `NUMERIC(p,s)` fazla basamağı sessizce yuvarlardı.
- `api_user` warehouse'da yalnızca okur; `ops.sync_runs`'a yalnızca yeni iş ekleyebilir (`POST /api/sync` için gerekli).
- Tarihlerde yıl 1900–2100 arasında olmalıdır; `0001-01-01` ve `9999-12-31` gibi dolgu değerleri hatadır.
- `1.234.567` gibi tekrar eden tek tür ayraç binliktir; ikisi birden varsa sondaki ondalıktır.
- Tek ayraç ondalıktır (`785,08`). Tutar, tam sayı ve bps değerlerinde binlik de olabiliyorsa (`28.370`: önünde 1–3 hane, sonra tam 3 hane)
  tahmin edilmez, `AMBIGUOUS_NUMBER` hatası olur. `0.185` ve `1234.567` belirsiz değildir.
- Bu kural yüzde oranlarına ve `default_probability`'ye uygulanmaz: bu alanlarda binlik değer olmaz, `18.500` = %18,5.
- Birimsiz 0–1 arası oran kesir sayılır ve `RATE_ASSUMED_FRACTION` uyarısı verir; `0.5` ile %0,5 kastedilmişse yanlış okunur.
- Ayrıntı kaydı sürüm başına 1.000'dir; önce hatalar, sonra uyarılar, kodlar arasında sırayla paylaştırılır.
- Aynı başlıkta iki kez geçen kolon `MISSING_COLUMN` hatasıdır; hangisinin doğru olduğu bilinemez.
- Portföyde "bugün", verideki en son ödeme veya kredi başlangıç tarihidir. Aylık anapara, `ACTIVE` taksitlerin kalan anaparasıdır.
- `/api/validation` varsayılan olarak doğrulamaya ulaşan son işi gösterir; `no_change` ve `failed` işlerin raporu yoktur.
- LLM yalnızca `ACTIVE`/`CLOSED` kolonlarına bakar; `insurance_included` evet/hayır alanıdır, bilinmeyen değeri doğrudan hatadır.
- Dosyada başka bir ERROR varsa sürüm zaten reddedilir; bu durumda LLM çağrılmaz.
- Doğrulama mesajları arayüzde gösterildiği için Türkçedir; programların kullanacağı alan İngilizce `code`'dur.

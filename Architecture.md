# Mimari

Aşağıdaki şema hedef mimaridir. Faz 0'da `db`, `migrate` ve `api` iskeleti var; diğer parçalar kendi fazlarında ekleniyor.

```mermaid
flowchart LR
  B[Tarayıcı] --> N[nginx + React]
  N --> A[api · Django]
  A -->|api_user, RLS| P[(PostgreSQL<br/>ops + warehouse)]
  A -->|CSV yükleme| X[external_bank · FastAPI]
  W[worker] -->|NDJSON stream| X
  W --> R[Rust çekirdeği · PyO3]
  W -->|loader: COPY, partition değişimi| P
```

## Tablolar

| Tablo | İçerik |
|---|---|
| `ops.tenants`, `ops.api_keys` | Bankalar ve key hash'leri. `api_user` ikisini de okuyamaz |
| `ops.sync_runs` | İş kuyruğu ve sync geçmişi. Dataset başına tek aktif iş (kısmi unique index) |
| `ops.sync_issue_counts`, `ops.sync_issues` | Kod başına kesin toplam; ayrıntılar sürüm başına sınırlı |
| `warehouse.credits`, `warehouse.payments` | Güncel veri. `tenant_id`, sonra `loan_type` ile LIST partition |
| `warehouse.snapshots`, `warehouse.profiles` | Aktif sürüm ve profil. Partition değişimiyle aynı transaction'da yazılır |

Kolonların tek kaynağı `contracts/*.toml`. Tabloyla uyuşmazsa `tests/test_contracts.py` kırılır.

## Kararlar

### Tenant izolasyonu: RLS + her sorguda açık filtre
- **Alternatifler:** yalnızca `WHERE`; tenant başına şema; tenant başına veritabanı.
- **Neden:** Unutulan filtre veri sızdırmaz, boş döner. `FORCE` sayesinde politika tablo sahibi `loader` için de geçerli.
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

### API key çözümleme RLS dışında
Key çözülmeden tenant bilinmez, dolayısıyla `ops.api_keys` RLS altına giremez. `api_user`'ın tabloda hiçbir yetkisi yoktur;
yalnızca hash'i tenant'a çeviren `ops.resolve_api_key` fonksiyonunu çağırabilir.

## Varsayımlar

- Oran aralıkları normalize değere uygulanır: faiz en çok 5 (%500), KKDF ve BSMV en çok 1 (%100).
- Metin alanları en çok 64, kod alanları en çok 32 karakterdir; uzunu kolon kayması sayılır.
- Tutar ve oranlar hassasiyet sınırı olmayan `NUMERIC`'tir; `NUMERIC(p,s)` fazla basamağı sessizce yuvarlardı.
- `api_user` warehouse'da yalnızca okur; `ops.sync_runs`'a yalnızca yeni iş ekleyebilir (`POST /api/sync` için gerekli).

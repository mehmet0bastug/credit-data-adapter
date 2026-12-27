# AI Kullanımı

## 1. Araçlar

| Araç | İş |
|---|---|
| Claude (sohbet) | Kodlamadan önce: case'i okuma, dört CSV'yi pandas ile profilleme, partition değişimini Postgres 16'da deneme, `CLAUDE.md`'yi yazma |
| Claude Code | Kod, testler, dokümanlar |

## 2. En önemli prompt'lar

1. Kodlamadan önceki sohbetten, sırayla: *"ilk olarak case i anlamanı istiyorum"*, ardından dört CSV'yi verip *"sen
   bunları da anla"*, en son önceki bir projemin karar notlarını örnek vererek *"güzel bir claude md dosyası istiyorum bu
   case için özel. detay düşünülecek bir şey istiyorum"*. Kurallar, gerçek veri ölçüldükten sonra yazıldı.
2. Claude Code'a verilen başlangıç prompt'undan: *"Önce .gitignore'u kur ve gerçek CSV'lerin, case PDF'inin ve .env'nin
   yok sayıldığını doğrula. Ancak ondan sonra … public GitHub reposunu oluşturup push'la. … AI_USAGE.md'ye hataları
   olduğu anda kaydet. Çalıştırmadığın hiçbir şeye 'çalışıyor' deme."*
3. Özel ölçümlerin public repoya girmemesi için: *"claude md yi bence ekleme sen kendin için claude2.md tarzında bir dosya oluştur … public
   repoda olmaması gereken verileri vs de alabilirsin. sonrasında claude.md den çıkartıp öyle pushlarız diğer dosyayı da gitignore a yazarız"*
4. Çalışma şeklini değiştiren: *"bundan sonrasında her faz için bir oturumla gidelim"*. Her fazın sonunda sonraki oturum için commit
   edilmeyen bir devir notu yazıldı; sonraki faz *"oturum devrini oku ve Faz 4'ü yap"* ile başladı.

## 3. AI'ın yanlış, eksik veya riskli önerileri

| Ne zaman | Öneri | Nasıl fark edildi | Ne değişti |
|---|---|---|---|
| Kodlama öncesi | Tenant izolasyonu için RLS yeterli | Postgres 16 denemesi: RLS sonucu doğru filtreledi ama diğer bankaların partition'larını da kilitledi | Her sorguda açık tenant ve loan_type filtresi zorunlu oldu |
| Faz 0 | `CLAUDE.md`: açık filtre kilit sorununu çözer | Postgres 18.7 denemesi: generic plan kullanan prepared statement, açık filtreye rağmen diğer bankanın kilidinde bekledi | API'de sunucu tarafı prepared statement kullanılmayacak |
| Faz 0 | `CLAUDE.md`: tenant taşıyan bütün `ops` tabloları RLS altında, key çözümleme `SECURITY DEFINER` ile | Şema yazılırken: `FORCE RLS` fonksiyonun sahibine de uygulanır, tenant bilinmeden hiçbir key bulunamazdı | `ops.api_keys` RLS dışında, ama `api_user`'ın tabloda yetkisi yok; testle sabitlendi |
| Faz 0 | Test ayarı host portunu (55432) varsaydı | Testler yerelde geçti, `make test` ile konteynerde bağlanamadı | Compose ağı için `DB_PORT` açıkça 5432 verildi |
| Faz 1 | Eşzamanlı sync testi: 8 istek tek iş üretmeli | Test geçti ama pytest uyarısı bazı isteklerin bağlantısının koptuğunu gösterdi; test sunucusunun kuyruğu 5'ti, yani iddia edilen eşzamanlılık denenmemişti | Kuyruk büyütüldü, test artık 8 yanıtın hepsini şart koşuyor |
| Faz 1 | README taslağında 200 MB ölçümünün tam satır sayıları | Push öncesi tarama: sayılar gerçek satır sayısının tam katıydı, özel tutulması gereken sayı bölünerek bulunabilirdi | Push'lanmadan yuvarlandı |
| Faz 2 | Okunamayan istek gövdesi 400 döner varsayıldı | Test: sınırı belirtilmemiş multipart istek 500 döndü, çünkü Django'nun `MultiPartParserError`'ı beklenen istisna sınıfından türemiyor | İstisna açıkça 400'e eşlendi |
| Faz 3 | Grafiklerde kısa sayı biçimi (`notation: compact`) | Ekran görüntüsü: Türkçede bin "B" diye kısalıyor, "1,5 B" milyar gibi okunuyordu; üstelik ondalıklar kayboluyordu | 10.000 altı tam yazılıyor, üstü "bin" ve "milyon" diye açık |
| Faz 3 | Rust çekirdeğinin İngilizce hata mesajları | Ekran görüntüsü: Türkçe doğrulama sayfasında İngilizce açıklamalar görünüyordu | Mesajlar Türkçe, kodlar İngilizce |
| Faz 3 | Bu dosyaya, örnek diye ekran görüntüsünden alınan bir sayı yazıldı | AI push'tan sonra fark etti: sayı gerçek veriden hesaplanmış bir toplamdı ve public repoya girmişti | Kullanıcıya bildirildi, dosyadan silindi (git geçmişinde duruyor); push öncesi taramaya gerçek veriden gelen sayılar eklendi |
| Faz 4 | `KPL` ve `kpl` gibi iki yazımdan sonuncusu modele gidiyordu | Test: aynı değerin üç yazımı tek soru olmalıydı, sürüm reddedildi | Aynı katlanmış değerin ilk yazımı soruluyor |
| Faz 4 | LLM prompt'u olumsuz ifadeleri `UNKNOWN` saydırıyordu | `make eval-llm`: `ödenmedi` yanlış eşlendi; oysa anlamı `ACTIVE` | Kural düzeltildi; prompt ayarlandığı için ölçüm, önceden etiketlenmiş ikinci bir listeyle de yapılıyor |
| Faz 4 | Varsayılan model ölçülmeden `gemma3:4b` yazıldı | `make eval-llm`: elle etiketlenmiş değerlerin yaklaşık dörtte birinde yanıldı, `KPL`'yi çözemedi | Dört model ölçüldü, en iyisi (`qwen2.5:7b`) varsayılan oldu. O da `KPL`'ye `ACTIVE` diyor; README'de yazıyor, LLM varsayılan kapalı |
| Teslim öncesi | Tek ayraç her zaman ondalıktır kuralı (`CLAUDE.md`): `28.370` tutarı uyarısız 28,37 olarak yüklendi | Repo ayrı bir Claude sohbetinde incelenirken bulundu; mevcut testler bu davranışı doğru sayıyordu | Belirsiz değer `AMBIGUOUS_NUMBER` hatası oldu; önce hatayı gösteren test yazıldı |
| Teslim öncesi | Dokümanlardaki "unutulan filtre RLS'te boş döner" ifadesi yanlıştı | README kontrolünde `api_user` rolüyle denenince yalnızca kendi bankasının satırlarının geldiği görüldü | Dokümanlar düzeltildi |

## 4. Doğrulama

- `CLAUDE.md`'deki referans toplamlar, uyarı sayıları ve banka dağılımı, projeden bağımsız ikinci bir betikle (yalnızca Python
  standart kütüphanesi, `Decimal`) gerçek CSV'lerden yeniden hesaplandı; hepsi eşit çıktı.
- Gerçek CSV'ler sistemden uçtan uca geçirildi; toplamlar, uyarı sayıları ve WAC, `data/reference.json` ile birebir tuttu.
- Arayüz gerçek Chrome'da sürüldü: giriş, yükleme, sync, sayfalama, bozuk dosya, doğrulama, profil. Ekran görüntülerine bakıldı.
- 200 MB iddiası varsayılmadı, 512 MB sınırlı konteynerde ölçüldü.
- Repo boş bir klasöre klonlandı, önbelleksiz derlendi ve `.env` olmadan açıldı. README'deki curl, test ve ölçüm komutları orada çalıştırıldı;
  `make up-llm` ve `make eval-llm` bir önceki fazda ayrı bir ortamda denendi.
- LLM eşlemesi testlerde mock'landı, ayrıca dört gerçek yerel modelle ve elle etiketlenmiş 44 değerle ölçüldü.
- İzolasyon ve sözleşme testleri gerçek Postgres'e karşı çalışıyor.
- Teslimden önce repoyu, kodu yazan oturumlardan bağımsız bir Claude sohbetinde inceletmeyi istedim. Repo orada klonlandı,
  testler ve gerçek CSV'ler yeniden çalıştırıldı, Rust çekirdeğine yaklaşık 55 bin rastgele bozuk girdi verildi (betik
  repoda değil); çökme olmadı. Mevcut testlerin doğru saydığı `28.370` hatası bu incelemede bulundu.

## 5. AI kullanılmayan yerler

Kod, test ve doküman yazımında bilinçli olarak AI dışında tuttuğum bir kısım yok. AI'a bırakmadığım, yönlendirme ve
son karardı:

- **Çalışma yöntemi:** Önceki bir projemde kullandığım kural ve karar dosyalarını temel aldım. Kod istemeden önce case'in
  ve gerçek verinin analiz edilmesini istedim, çünkü yanlış bir varsayımı kod yazıldıktan sonra düzeltmek daha pahalı.
- **Veri gizliliği:** Gerçek veriden gelen ölçümlerin public repodan ayrılmasını ben istedim.
- **Süreç:** Her fazın ayrı oturumda yürümesine ben karar verdim. PR'ları ben birleştirdim.
- **Teknoloji:** Case'in serbest bıraktığı seçimleri (FastAPI, React, Postgres tabanlı kuyruk) AI gerekçeleriyle önerdi,
  ben onayladım.
- **Bağımsız kontrol:** Kodu yazan AI'ın kendi işini onaylamasıyla yetinmedim, ayrı bir inceleme istedim.

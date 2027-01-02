# AI Usage

Claude Code, Codex (ChatGPT), OmniRoute ve diğer AI araçları için **abonelik limitlerini**, **bakiyeleri** ve **token kullanımını** gösteren masaüstü uygulaması. Hangi kaynağın ne kadar sınandığı aşağıdaki [destek tablosunda](#desteklenen-kaynaklar) yazıyor. Paneldeki halka en kısıtlı pencerede kalan yüzdeyi gösterir. Tıklayınca açılır bir panel gelir; büyütme düğmesi aynı arayüzü pencerede açar.

| Panel: limitler | Panel: OmniRoute trafiği | Panel: ayarlar |
|---|---|---|
| ![Limitler: Claude ve Codex pencereleri, hız çizgisi](docs/panel-limits.png) | ![Tokenlar: OmniRoute üzerinden geçen trafik](docs/panel-omniroute.png) | ![Ayarlar: görünüm, panel simgesi, yenileme](docs/panel-settings.png) |

![Pencere: son 30 günün token kullanımı, ajanlara göre günlük grafik](docs/window-tokens.png)

*(Görüntüler 1.4.11'in örnek veri modundan (`--demo`) alınmıştır; gerçek hesap ya da kayıt içermez.)*

- **KDE Plasma 6:** Uygulama panelde gerçek bir **Plasma bileşeni** olarak durur, sistemin kendi açılır menüleri gibi. Sol tık paneli açar, orta tık yeniler. Sağ tık menüsünde *Pencerede aç*, *Şimdi yenile* ve *Veri klasörü* bulunur. Verileri arka plandaki servis hazırlar. Bileşen servisi D-Bus üzerinden kendisi başlatır, ayrı bir oturum açılışı girişi gerekmez.
- **Diğer masaüstleri, macOS, Windows:** Sistem tepsisi ikonu. Tıklayınca ikonun yanında aynı panel açılır.

**Kaynak kullanımı (Plasma, ölçülen):** Arka plandaki servis yalnızca Qt Core ve D-Bus yükler, hiçbir grafik kütüphanesi açmaz: yaklaşık 72 MB bellek ve 2 iş parçacığıdır. Beş yenileme toplam 0,2 saniyeden az CPU tutar. Yenileme işi (kayıt tarama, ağ okumaları) düşük öncelikli iş parçacıklarında çalışır ve o anda yaptığınız işe yol verir. Pencere ayrı bir süreçtir (yazılımla çizilir, yaklaşık 140 MB) ve kapatınca tamamen kapanır. Claude ve Codex kullanım servisleri istek sınırlarını yayımlamıyor, ve aynı oturumu CLI'lar da kullanıyor. Bu yüzden her kaynağın ne sıklıkla sorulabileceği **öğrenilir**. İstek sınırı (HTTP 429) gelince aralık iki katına çıkar; servis `Retry-After` ile bir süre bildirirse o süreye uyulur. Art arda gelen sakin yanıtlar aralığı yavaşça kısaltır, ama sizin seçtiğiniz yenileme süresinin altına inmez. Öğrenilen aralık `pacing.json` dosyasında saklanır. Beklemedeki bir kaynak hata olarak gösterilmez: son değerleri ve kartın altında "sonraki kontrol" saati görünür. Sunucu hatasında (5xx) kaynak katlanan sürelerle dinlendirilir. Komut satırı aracı gerektiren kaynaklar (OpenCode, CodexBar) her yenilemede süreç başlatmaz; yanıtları 5–15 dakika saklanır.

## Neler gösterir

**Limitler**
- Claude: 5 saatlik oturum, haftalık ve model özelinde haftalık pencereler (ör. Fable). Ayrıca haftalık kullanımın kaynağı (Claude Code, sohbet, Cowork), varsa ek kullanım kredisi.
- Codex: 5 saatlik ve haftalık pencereler, ek limitler ve kod incelemesi limiti, kredi bakiyesi, limit sıfırlama hakları.
- OmniRoute: OmniRoute'a bağlı **tüm** hesapların kotaları (Claude, Codex, Gemini, Kimi…). Hız ölçümleri ve dinlendirilen hesaplar da gösterilir.
- Her pencerede bir **hız çizgisi** bulunur: kullanım eşit dağılsaydı şu an nerede olacağını gösterir. Bu hızla pencere sıfırlanmadan dolacaksa uygulama ne zaman dolacağını yazar.
- Bildirimler: bir pencere %80 ve %95'e ulaştığında ve bu hızla sıfırlanmadan önce dolacağı anlaşıldığında.
- API anahtarları ve diğer araçların oturumları: aylık kotalar, kredi ve para bakiyeleri, harcamalar. Aylık kotalar ve bakiyeler panel sayısına girmez.
- Limitler sağlayıcıya ve kaynağa göre (yerel, yönlendirici, API) süzülebilir.
- OmniRoute bir an yanıt vermezse (meşgul, yeniden başlıyor ya da bilgisayar yeni uyandı) kartları kaybolmaz: son değerler "eski" olarak durur ve nedeni yazar. Hata türü ayrı söylenir: bağlantı reddedildiyse OmniRoute kapalıdır ya da yeniden başlıyordur, süre dolduysa çalışıyor ama meşgul ya da donmuştur. Trafik görünümü tek bir kaçırılmış okumada hata göstermez; art arda ikinci okuma da başarısız olursa gösterir.
- Aynı hesap hem bu bilgisayarda hem OmniRoute gibi bir yönlendiricide okunuyorsa tek kart olarak görünür; kartın sağ üstünde her kaynağın rozeti (ör. *Yerel* ve *OmniRoute*) yan yana durur. Değerler, çalıştığı sürece bu bilgisayardaki okumadan gelir; o hata verirse ya da eskirse yönlendiricinin değerleri gösterilir (rozetin üstüne gelince hangisi olduğu yazar). *İkona kat* kopyaların hepsini birlikte açıp kapatır (1.4.5).

**Tokenlar** (yerel CLI kayıtlarından)
- Bugün, son 7/30/90 gün, bu ay, son 1 yıl veya tüm kayıtlar; ajan (Claude, Codex ve [diğerleri](#desteklenen-kaynaklar)) ve yol (doğrudan / OmniRoute gibi bir yönlendirici) filtresi.
- Toplam token ve **API fiyatlarıyla karşılığı**. Bu tutar önbellek okuma/yazma dahil, LiteLLM liste fiyatlarıyla hesaplanır; fatura değildir.
- Saatlik, günlük, haftalık veya aylık yığılmış grafik; önbellek isabeti, günlük ortalama, en yoğun gün, alt ajan payı.
- Model, proje, gün × saat ısı haritası ve token türü (girdi, çıktı, önbellek, reasoning) dökümleri.
- Geçmiş bu cihazda SQLite'ta tutulur. Claude Code eski kayıtlarını silse de (varsayılan 30 gün) sayılar kaybolmaz.
- Fiyatı bilinmeyen bir model (ör. OmniRoute combo'su `codex`) toplama dahil edilir ama fiyatlanmaz. Uygulama bunu açıkça yazar; **Model eşle** ile gerçek modele bağlanabilir. OmniRoute bağlıysa eşleme, OmniRoute'un çağrı kayıtlarından otomatik yapılır.

**Yönlendirici trafiği** (her yönlendirici için ayrı bir görünüm): ör. OmniRoute'un kendi kaydettiği tüm trafik, maliyet, başarı oranı, gecikme, yedek geçişler, model ve hesap dağılımı. OmniRoute üzerinden çalışan CLI oturumları yerel kayıtlarda da göründüğü için bu iki görünüm **asla toplanmaz**.

## Kurulum

**Hazır paketler (Python gerekmez).** [Son sürüm](https://github.com/ipeq32/ai-usage/releases/latest) sayfasından sisteminize uygun dosyayı indirin:

| Sistem | Dosya | Kurulum |
|---|---|---|
| Windows 10 ve 11 (x64) | `AI-Usage-<sürüm>-win-x64.exe` | Kullanıcı hesabına kurulur, yönetici yetkisi istemez. Başlat menüsüne eklenir; isteğe bağlı oturum açılışı. "Windows bilgisayarınızı korudu" çıkarsa *Ek bilgi → Yine de çalıştır*. |
| macOS 14 ve sonrası | `AI-Usage-<sürüm>-mac-arm64.dmg` (Apple Silicon), `-mac-x64.dmg` (Intel) | *AI Usage*'ı Uygulamalar klasörüne sürükleyin; menü çubuğunda çalışır. 1.4.7'den beri paket Apple'ın Developer ID sertifikasıyla imzalı ve Apple onaylı (notarized), "doğrulanamadı" uyarısı çıkmamalı; macOS yalnızca internetten indirilen her uygulamada sorduğu gibi açmak isteyip istemediğinizi sorar. 1.4.6 ve öncesi imzasızdır: ilk açılışı macOS engellerse *Sistem Ayarları → Gizlilik ve Güvenlik → Yine de Aç*. |
| Linux x86_64 | `AI-Usage-<sürüm>-linux-x86_64.AppImage`, `-linux-amd64.deb`, `-linux-x86_64.rpm` | AppImage kurulum istemez: `chmod +x` verip çalıştırın, ilk açılışta uygulama menüsüne eklenir. deb ve rpm `/opt/ai-usage` altına kurar ve `ai-usage` komutunu ekler. Ubuntu 22.04, Debian 12 ya da daha yenisi gerekir. |

**Windows'ta tek satırla kurulum.** PowerShell'i açıp şunu yapıştırın:

```powershell
irm https://raw.githubusercontent.com/ipeq32/ai-usage/main/kur.ps1 | iex
```

Betik ([`kur.ps1`](kur.ps1)) son sürümün Windows kurulum dosyasını GitHub'dan indirir, boyutunu ve SHA-256 özetini sürümün `update.json` dosyasıyla denetler, sihirbaz açmadan ve yönetici izni istemeden kullanıcı hesabına kurar, AI Usage'ı tepside başlatır. Sihirbazdaki gibi oturum açılışında başlama da açık gelir. Yeniden çalıştırılırsa son sürümü kurulu olanın üstüne kurar. PowerShell'in indirdiği dosyada tarayıcınınkindeki "internetten indirildi" işareti olmadığı için Windows'un "bilgisayarınızı korudu" uyarısının bu yolda çıkmaması beklenir. GitHub Actions'ta Windows Server 2025'te Windows PowerShell 5.1 ve PowerShell 7 ile denendi: hiçbir uyarı çıkmadan kurdu ve başlattı, uygulama açıkken yeniden kurdu, kaldırma kaydı sildi. Gerçek bir Windows 10/11 bilgisayarda ve Akıllı Uygulama Denetimi (Smart App Control) açıkken henüz denenmedi. winget paketi Microsoft'un incelemesinde; kabul edilince komutu buraya eklenecek.

**Microsoft Store.** AI Usage, Microsoft Store'da *AIUsage* adıyla yayında: <https://apps.microsoft.com/detail/9NRPZRM9K45J>. Store'a her sürüm Microsoft'un sertifikasyonundan geçtikten sonra çıkar, bu yüzden Store'daki sürüm GitHub'dakinden biraz geride olabilir. Store'dan gerçek bir bilgisayara kurulması henüz denenmedi. Store sürümü Windows 10 ve 11 (x64) için bir MSIX paketidir ve yukarıdaki kurulumdan şu noktalarda ayrılır:

- Güncellemeleri Store getirir. Uygulamanın kendi güncelleme denetimi kapalıdır, GitHub'a yeni sürüm sorulmaz.
- Oturum açılışında başlama Windows'un *Ayarlar → Uygulamalar → Başlangıç* bölümünden açılıp kapatılır. Uygulamanın *Ayarlar → Genel* sayfasındaki düğme o bölümü açar.
- Komut satırında `ai-usage status` gibi komutlar doğrudan çalışır.
- Windows, paketli uygulamaların `%LOCALAPPDATA%` altında oluşturduğu dosyaları pakete ayrılmış bir klasörde tutar. Bu yüzden veriler `%LOCALAPPDATA%\Packages\TunahanPEK.AIUsage_…\LocalCache\Local\ai-usage` altında oluşur; *Veri klasörü* düğmesi bu klasörü açar.

Paket GitHub Actions'ta Windows Server'da, geçici bir sertifikayla imzalanıp kuruldu. Açılış denetimi (`--smoke`) hem `ai-usage` komutuyla hem de oturum açılışında başlayan tepsi programıyla paket içinde geçti. Uygulamanın kendi güncelleme denetiminin kapalı olduğu, kullanıcı klasöründeki bir Claude Code kaydının okunduğu ve kaldırmanın `ai-usage` komutunu da sildiği doğrulandı. Store'dan gerçek kurulum, Windows oturumu açılırken kendiliğinden başlama ve gerçek bir Windows 10/11 bilgisayar henüz denenmedi.

Paketler her sistemde tepsi (macOS'ta menü çubuğu) ikonu ve pencereyle çalışır. Oturum açılışında başlama açık gelir: Windows'ta kurulumda seçilir, macOS ve Linux'ta ilk açılışta eklenir; *Ayarlar → Oturum açılınca başlat* ile kapatılabilir. KDE Plasma'nın panel bileşeni paketlerde yoktur, onun için aşağıdaki kaynak koddan kurulumu kullanın.

**Güncelleme.** Uygulama yeni sürümü kendisi bulur ve bir kez bildirir. Windows kurulumunda, Uygulamalar klasöründeki macOS uygulamasında, AppImage'da ve .deb paketinde *Ayarlar → Genel → Güncelle* yeni sürümü indirir, boyutunu ve SHA-256 özetini denetler, kurar ve uygulamayı yeniden açar; .deb'de yönetici şifresi sorulur. .rpm'de ve paketli uygulamanın KDE Plasma bileşeniyle çalışırken yalnızca haber verilir: düğme indirme sayfasını açar. `install.sh` ile kaynak koddan yapılan kurulumda *Güncelle* sürümün kaynak arşivini indirir, boyutunu ve SHA-256 özetini denetler; uygulama kapanınca `install.sh --update` çalışır ve yeni sürüm kendiliğinden açılır. Panel bileşeni kuruluysa bileşen kalır, panele dokunulmaz; bileşenin yeni görünümü oturum yeniden açılınca gelir. Yeni sürüm kurulamazsa önceki sürüm geri konur ve bir sonraki açılışta söylenir (ayrıntılar `update.log` dosyasında). Depodan doğrudan çalıştırılan kopya `git pull` ile güncellenir. Kaynak koddan kurulumun kendini güncellemesi 1.4.3 ile geldi: önceki sürümlerden 1.4.3'e bir kez elle `./install.sh` ile geçmek gerekir. Elle başlatılan denetim GitHub'a ulaşamazsa (örneğin DNS bir anlığına yanıt vermezse) iki kez daha dener; yine olmazsa bunu söyler ve bir dakika sonra sessizce yeniden bakar (1.4.4). Denetim *Ayarlar → Genel → Yeni sürümü denetle* ile kapatılır. Bu özellik 1.4.1 ile geldi: 1.4.0 ve öncesinden 1.4.1'e bir kez elle geçmek gerekir. GitHub Actions'ta denendi: Windows kurulumu, macOS Apple Silicon uygulaması, AppImage (adında sürüm olan ve olmayan) ve .deb kendini 1.4.80'den 1.4.81'e güncelleyip yeniden açıldı, ayarlar korundu; Windows'ta kapatılmış oturum açılışı girişi kapalı kaldı. .deb'de yönetici izni reddedilince eski sürüm çalışmaya devam etti ve nedenini söyledi. .rpm, macOS Intel ve gerçek bir şifre penceresi denenmedi. Kaynak koddan kurulum GitHub Actions'ta (Ubuntu) denendi: install.sh ile kurulan 1.4.80 tepsi uygulaması kendini 1.4.81'e güncelleyip yeniden açıldı, ayarlar korundu, kapalı giriş öğesi kapalı kaldı; kurulumu yarıda bozulan 1.4.82'de 1.4.81 geri kondu, çalışmaya devam etti ve 1.4.82'yi kendiliğinden yeniden denemedi. Plasma bileşeninin oturum veriyolunun başlattığı servisi de (masaüstü adı olmadan) kendini 1.4.81'e güncelledi; bileşen yerinde kaldı, tepsi açılmadı. Bu denemede plasmashell yoktu (kpackagetool6 yerine bir kayıt betiği); gerçek bir Plasma oturumunda ve macOS'ta kaynak kurulumun güncellemesi denenmedi.

**Claude'u yalnızca masaüstü uygulamasında ya da claude.ai'de kullanıyorsanız:** AI Usage Claude limitini Claude Code'un girişiyle okur. Claude Code kurulu değilse ya da giriş yapılmamışsa Limitler sekmesinde *Claude Code'u kur ve giriş yap* düğmesi çıkar. Listede başka hesaplar varken Claude hiç görünmüyorsa listenin sonunda kısa bir *Claude limitleri görünmüyor* kartı çıkar; *Gizle* ile kaldırılır. Kurulum Ayarlar → Hesaplar → Claude Code kartında her zaman durur. Düğme bir terminal penceresinde Anthropic'in resmi kurulum komutunu (`curl -fsSL https://claude.ai/install.sh | bash`, Windows'ta `irm https://claude.ai/install.ps1 | iex`) ve ardından tarayıcıyla girişi başlatır. Claude Code için Claude Pro, Max ya da üstü bir plan gerekir. Düğmenin açtığı pencere GitHub Actions'ta Windows Server 2025'te (Windows Terminal), macOS'ta (Terminal) ve Linux'ta (xterm) bir deneme komutuyla açıldı; üçünde de komut klavye girişini aldı. Kurulum komutunun kendisi ve tarayıcıyla giriş bu denemede çalıştırılmadı.

**Kaynak koddan kurulum** (Plasma bileşeni dahil). Gereken: Python 3.10 veya yenisi. Qt (PySide6) sistemde yoksa kurulum betiği indirir (~100 MB, bir kez).

**Linux ve macOS**

```sh
git clone https://github.com/ipeq32/ai-usage && cd ai-usage   # ya da klasörü kopyalayın
./install.sh                  # kurar, menüye ekler; Plasma'da bileşeni panele ekler, diğerlerinde tepside başlatır
./install.sh --no-autostart   # oturum açılışı girişi olmadan
./install.sh --no-plasma      # Plasma'da bile bileşen yerine tepsi ikonu
./install.sh --uninstall      # kaldırır (bileşen dahil); geçmiş ve ayarlar korunur
```

**Windows** (PowerShell)

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1              # kurar, Başlat menüsü + oturum açılışı
powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall
```

Uygulama `~/.local/share/ai-usage-app` (macOS: `~/Library/Application Support/ai-usage-app`, Windows: `%LOCALAPPDATA%\ai-usage-app`) altında kendi sanal ortamına kurulur ve sistem Python'unu değiştirmez. Sistemde Qt Quick içeren bir PySide6 varsa (ör. dağıtım paketi) yeniden indirilmez. Sistem Qt'u sorunluysa `AI_USAGE_PIP_QT=1 ./install.sh` ile pip kopyası kullanılır.

Kurmadan denemek için proje klasöründe `python3 -m ai_usage --demo` çalıştırın: örnek veriyle açılır, gerçek hesap veya kayıt okunmaz.

Plasma'da bileşen, sistem tepsisinin hemen soluna bir kez eklenir; sonra panelde istediğiniz yere taşıyabilirsiniz. Bileşen güncellenince Plasma eski arayüzü belleğinde tutar. Yeni görünüm için `systemctl --user restart plasma-plasmashell` çalıştırın ya da oturumu kapatıp açın.

**Platform durumu:** Linux'ta KDE Plasma 6.8 Wayland oturumunda test edildi: bileşen, D-Bus servisi ve yerel Wayland penceresi. Wayland'de bileşen olmadan çalışan tepsi paneli, ikonun yanında açılabilmek için XWayland kullanır ve yazılımla çizilir. XWayland'de GPU ile çizilen Qt Quick bazı sürücülerde (ör. NVIDIA) siyah çıkıyor. Hazır paketler (1.3.0) GitHub Actions'ta her sistemde kurulup örnek veriyle açıldı; Windows'ta kurulum programının Başlat menüsü ve oturum açılışı girişleri ile kaldırma da denetlendi, Linux'ta ilk açılış temiz bir Ubuntu 24.04'te denendi. macOS'ta Keychain okuma ve LaunchAgent, Windows ve macOS'ta gerçek hesaplarla kullanım henüz denenmedi. GNOME'da tepsi ikonu için AppIndicator eklentisi gerekir. Linux'ta tepsi panelinin tam olarak ikonun yanında açılması için isteğe bağlı `PyGObject` kullanılır; dağıtımların çoğunda zaten kuruludur. macOS paketlerinin imzası ve Apple onayı (1.4.7) GitHub Actions'ın Apple Silicon ve Intel Mac'lerinde denetlendi: Gatekeeper kurulan uygulamayı "Notarized Developer ID" olarak kabul etti ve uygulama sıkılaştırılmış çalışma ortamında (hardened runtime) örnek veriyle açıldı. Gerçek bir Mac'te tarayıcıdan indirilip açılması henüz denenmedi. Paketlerde HTTPS (1.4.8) GitHub Actions'ta gerçek bağlantıyla denetlendi: Mac ve AppImage denemesinde derleme makinesinin sertifika yerleri gizlendi ve uygulama sistemin sertifika dosyasıyla github.com ve api.anthropic.com'a bağlandı; .deb temiz Ubuntu 22.04, Ubuntu 24.04 ve Debian 12'de, .rpm temiz Fedora 41'de aynı bağlantıyı kurdu. 1.4.7 ve öncesinde Mac'te ve `/usr/lib/ssl` klasörü olmayan dağıtımlarda (Arch, Fedora) paketli uygulama bu yüzden limitleri alamıyordu. 1.4.9'dan beri macOS'ta arayüz Metal ile çiziliyor (Linux ve Windows'ta yazılımla): yazılımla çizimde Retina Mac'te pencerede ara ara ince şeritler görülmüştü. Mac paketleri GitHub Actions'ta Metal ile açılıp denetimden geçti; şeritlerin kaybolduğu gerçek bir Mac'te henüz denenmedi. 1.4.10'dan beri tepsi simgesi bulunduğu çubuğa göre çiziliyor: macOS'ta şablon (template) olarak verilir ve menü çubuğu onu kendisi siyaha ya da beyaza boyar (Mac'te halka bu yüzden tek renk); Windows'ta görev çubuğunun kendi açık/koyu modu okunur. Linux'ta uygulamaların açık/koyu modu esas alınır; GNOME'un açık modda da koyu olan üst çubuğunda sayı koyu kalabilir. Mac paketlerinde simgenin şablon olduğu GitHub Actions'ta denetlendi; gerçek menü çubuğundaki görünümü henüz denenmedi. 1.4.11'de gelen isimsiz kullanım sayımı yalnızca Linux'ta, depodan çalıştırılarak, bu bilgisayarda çalışan bir Worker'a karşı denendi; Windows'ta ve macOS'ta henüz denenmedi.

## Kaynakları bağlama

Varsayılan olarak Claude, Codex ve token taraması açıktır. Hiçbiri giriş yapmaz, oturum yenilemez veya dosya yazmaz.

Ayarlar dört sayfadır; her ayar, etkisini gösterdiği yerin sayfasındadır:

| Sayfa | İçinde |
|---|---|
| **Genel** | tema ve dil, panel simgesi, yenileme aralığı ve bildirimler, otomatik başlatma |
| **Hesaplar** | Limitler sekmesindeki kartlar: Claude Code ve Codex (profil klasörleriyle), API anahtarları, diğer araçların oturumları |
| **Tokenlar** | Tokenlar sekmesindeki sayılar: token taraması, diğer ajanların kayıtları, model eşlemeleri |
| **Yönlendiriciler** | iki sekmeyi de besleyen OmniRoute ve diğer yönlendiriciler |

Hesaplar ve Tokenlar sayfalarında, bu bilgisayarda bulunmayan araçlar ve ajanlar tek satırlık katlanmış bir listede durur; tıklayınca açılır. Açık bırakılmış bir oturum okuyucusu bulunamasa da listede ayrı satır olarak kalır.

- **Claude Code:** `claude` ile giriş yapmış olmanız yeterli. Kayıtlı oturum (`~/.claude/.credentials.json`; macOS'ta Anahtar Zinciri) **salt okunur** kullanılır ve `api.anthropic.com/api/oauth/usage` sorgulanır. Oturum süresi dolduysa uygulama yenilemez, son bilinen değerleri “eski” olarak gösterir. `claude`'u bir kez açmak oturumu yeniler.
- **Codex:** `codex login` (ChatGPT ile) yeterli. `~/.codex/auth.json` salt okunur kullanılır ve `chatgpt.com/backend-api/wham/usage` sorgulanır. Oturum süresi dolmuşsa uygulama Codex'in kendisine (`codex app-server`) sorar.
- **Birden çok hesap:** Ayarlar → Hesaplar → Claude Code / Codex kartındaki **Profil klasörleri** bölümünden ek `CLAUDE_CONFIG_DIR` / `CODEX_HOME` klasörleri ekleyin. Her profil ayrı bir hesap kartı olur.
- **OmniRoute:** Ayarlar → Yönlendiriciler → OmniRoute kartına sunucu adresini (yerelde `http://localhost:20128`) ve **read** yetkili bir erişim anahtarı girin:

  ```sh
  omniroute tokens create --name ai-usage --scope read
  ```

  Anahtar yalnızca veri klasöründeki `secrets.json` dosyasında (izinler 0600) saklanır. İsterseniz `AI_USAGE_OMNI_TOKEN` ortam değişkeniyle de verilebilir. Uygulama yalnızca okuma (GET) istekleri gönderir: `/api/providers`, `/api/usage/provider-limits`, `/api/usage/analytics`, `/api/usage/call-logs`, `/api/cli/whoami`. Kota yenilemesini tetiklemez, böylece sağlayıcılara ek istek gitmez. Uzak sunucularda HTTPS gerekir. Bağlantıyı **Bağlantıyı test et** ile denetleyebilirsiniz.
- **Diğer yönlendiriciler** (Ayarlar → Yönlendiriciler → Diğer yönlendiriciler): LiteLLM, New API, One API, CLIProxyAPI ve Bifrost. **Yönlendirici ekle** ile tür, adres ve anahtar girilir; **Bağlantıyı test et** bir kez dener. Yalnızca GET istekleri gönderilir. Yönlendiricinin reddettiği bir anahtar, yeni anahtar girilene ya da elle test edilene kadar **bir daha gönderilmez**. Bunun nedeni CLIProxyAPI'nin beş yanlış denemede adresi 30 dakika engellemesidir.
- **API anahtarları** (Ayarlar → Hesaplar → API anahtarları): **Anahtar ekle** ile sağlayıcıyı seçip anahtarı yapıştırın; gerekiyorsa bölge veya takım kimliği de girilir. Bakiye ve kota sağlayıcının kendi adresinden en fazla 5 dakikada bir okunur. İstek sınırına takılan anahtar, Claude/Codex'teki gibi öğrenilen aralıkla dinlendirilir.
- **Diğer araçların oturumları** (Ayarlar → Hesaplar → Diğer araçların oturumları): Cursor, Copilot, JetBrains AI, Kiro, Grok CLI, Kimi Code CLI, Codebuff CLI ve Gemini CLI. Her biri başka bir programın kayıtlı oturumunu kullandığı için **tek tek açılır, hepsi varsayılan olarak kapalıdır**. Bu bilgisayarda bulunmayan bir araç açılamaz.
- **Diğer ajanların token kayıtları** (Ayarlar → Tokenlar → Token kayıtları): bulunan her ajan varsayılan olarak taranır, tek tek kapatılabilir. Yalnızca token sayıları okunur.
- **Gemini CLI ve OpenCode hesap etiketleri** (Ayarlar → Hesaplar → Diğer araçların oturumları, isteğe bağlı): yalnızca kayıtlı hesap etiketlerini listeler; kota kanıtı değildir.
- **Gelişmiş (yalnızca `settings.json`):** CodexBar panosu (`"codexbar": true` ya da `"snapshot": "/yol/dashboard.json"`). Desteklenmeyen bir sağlayıcının CodexBar'da görünen limitleri bu yolla gösterilebilir.

## Desteklenen kaynaklar

Her kaynak üç düzeyden birindedir. "Hepsi" diye bir iddia yoktur: bir kaynağın gerçek veriyle denenmesi, bu bilgisayarda o aracın kurulu ve kullanılıyor olmasını gerektirir.

**1. Bu bilgisayarda gerçek veriyle doğrulandı**

| Kaynak | Ne gösterir |
|---|---|
| Claude Code | 5 saatlik ve haftalık limitler, model limitleri, token kayıtları |
| Codex (ChatGPT) | 5 saatlik ve haftalık limitler, krediler, token kayıtları |
| OmniRoute | Bağlı tüm hesapların kotaları (Claude, Codex, Gemini, Kimi, Antigravity…), trafik, combo eşlemeleri |
| Pi | Token kayıtları (`~/.pi/agent/sessions`) |

**2. Kaynak kodundan yazıldı, örnek verilerle test edildi, burada denenmedi**

Biçimler aracın kaynak kodundan ya da sağlayıcının belgelerinden (yer yer CodexBar, tokscale, ccusage gibi açık kaynak okuyuculardan) satır satır doğrulandı ve her biri sahte verilerle test edilir. Gerçek bir hesapla denenmediği için ayarlarda "burada denenmedi" etiketiyle görünür.

| Tür | Kaynaklar |
|---|---|
| Token kayıtları | Gemini CLI, Qwen Code, Kimi CLI, Copilot CLI, OpenCode, Kilo CLI, Goose, Cline, Roo Code, Kilo Code (VS Code), Codebuff/Freebuff, Factory Droid, Amp (eski yerel konuşmalar), Zed (ajan paneli; Python 3.14 gerekir), Xum (eski adıyla Mux), Kode |
| API anahtarı | Z.ai, Kimi Code, MiniMax (Coding Plan), Moonshot, DeepSeek, OpenRouter, Ollama, Factory, Warp, Codebuff, Amp, xAI, Vercel AI Gateway, Claude API (yönetici anahtarı), OpenAI API (yönetici anahtarı), Mistral, Together AI, Fireworks AI, Hugging Face, Perplexity Enterprise, SiliconFlow (uluslararası hesaplar), StepFun, Synthetic, Poe, Venice, DeepInfra, Chutes, OpenCode Go, ClinePass, DevPass, Novita AI, Hyperbolic, Featherless, NanoGPT, Requesty, AIHubMix, ZenMux. Başka anahtar oluşturup silebilen yönetici anahtarı isteyenler (Claude API, OpenAI API, xAI, AIHubMix, ZenMux) ayarlarda uyarıyla gösterilir |
| Yerel oturum | Cursor, GitHub Copilot, JetBrains AI Assistant, Kiro, Grok CLI, Kimi Code CLI, Codebuff CLI, Gemini CLI (Google bireysel hesaplar için Haziran 2026'da kapattı; çoğunlukla Workspace), Antigravity (açık olan uygulamanın 127.0.0.1'deki kendi sunucusu; Linux, Windows ve macOS, uygulama kapalıyken son değerler. Windows'ta ve macOS'ta gerçek bir Antigravity ile değil, aynı adla, bayraklarla ve ortam değişkeniyle açılan bir yedek sunucuyla denendi), Windsurf (uygulamanın sakladığı plan ve kota bilgisi; Windsurf kapalıyken eskiyebilir) |
| Yönlendirici | LiteLLM (trafik + anahtar bütçesi), New API (trafik + bakiye), One API (son 7 gün + bakiye), CLIProxyAPI (yalnızca hesap limitleri), Bifrost (yalnızca trafik), One Hub ve Done Hub (son 8 gün + bakiye), gpt-load (trafik), uni-api (model başına toplamlar, günlük döküm yok), TensorZero (trafik), LLM Gateway (trafik; Enterprise ana anahtarı), Portkey (trafik), Helicone (yalnızca kredi bakiyesi), agentgateway (yalnızca bütçe durumu, anahtarsız) |

**3. Genel yol**

- Her ajanın token kaydında hangi yönlendiriciden geçtiği (`route`) ayrı tutulur. Listede olmayan bir yönlendiricinin trafiği de böylece yerel kayıtlarda süzülebilir.
- Fiyatı bilinmeyen model adları **Model eşlemeleri** ile gerçek modele bağlanır.
- Listede olmayan sağlayıcıların limitleri CodexBar panosu üzerinden gösterilebilir.

**Desteklenmeyenler ve nedeni.** Kural hep aynı: salt okunur, belgelenmiş ya da kaynak kodundan doğrulanmış bir yol yoksa okuyucu yazılmaz.

- **Limit ve bakiye:** Perplexity API kredi bakiyesi, Augment, Abacus, OpenCode Zen, Devin, T3 Chat, Raycast, CommandCode (yalnızca tarayıcı çereziyle; Perplexity Enterprise analiz anahtarıyla okunuyor), Groq, Cohere, Gemini API, Replicate, Cerebras, Nebius (anahtarla bakiye ya da kullanım uç noktası yok), Vertex AI (her okumada oturumu yenilemek gerekir), GitHub Models (30 Temmuz 2026'da kapandı), Alibaba Coding Plan ve StepFun Step Plan (yalnızca konsol oturumu), Volcengine Ark (imzalı ve belgesiz istek; anahtarla tek yol ücretli bir istek), SiliconFlow Çin hesapları (bakiye arayüzü 14 Ağustos 2026'da kapandı), iFlow, 01.AI, Baichuan, ModelScope, Qianfan, Hunyuan, SenseNova, Spark (belgelenmiş bakiye arayüzü bulunamadı), 302.AI (anahtar oluşturup silebilen sistem anahtarı ister, birimi belirsiz), v0 (güncel yanıt biçimi belgelenmemiş), IBM Bob (sunucu adresi yanıttan geliyor, sabitlenemiyor), Windsurf'ün canlı kotası (hesap anahtarını yerel porta düz HTTP ile göndermek gerekir; önbellekteki plan bilgisi okunuyor), Antigravity'nin Google hesabı yolu ve macOS (oturum yenileme / henüz yok).
- **Bilerek eklenmeyenler:** Kilo Code bakiyesi (okuma, süresi dolan kredileri işleyerek sunucuda yazma yapabiliyor), Continue token kayıtları (kayıttaki sayılar sağlayıcının kullanımı değil, Continue'nun kendi tahmini).
- **Token kayıtları:** Crush (yalnızca son adımın bağlam boyutunu tutar), OpenClaw (karma depolama; her isteği bir kez saymanın yolu çözülemedi), Kiro CLI (sayılar çoğu zaman sıfır), Trae, Qoder, Augment, Claude Desktop (kapalı kaynak), Warp (yerel kayıt yok), iFlow CLI (yalnızca isteğe bağlı telemetri), Aider (yalnızca `--analytics-log` ile; geçmiş proje klasörlerinde).
- **Yönlendiriciler:** 9router (oturum çerezi ister; tek kota yolu kotayı yeniler ve yazar), claude-code-router (yazma da yapan tek bir POST arayüzü), Helicone trafiği, agentgateway trafiği, AxonHub, APIPark (sorgular yalnızca POST/GraphQL), Portkey açık kaynak ağ geçidi, free-claude-code, Envoy AI Gateway, Higress, Kong, Zuplo (okunabilir kullanım arayüzü yok), Cloudflare AI Gateway (toplamlar yalnızca GraphQL'de), VoAPI (kapalı kaynak), Veloera (depo kaldırılmış).

## Komut satırı

```sh
ai-usage-cli status                 # limitler ve son 30 günün token özeti
ai-usage-cli status --period 7d --json   # betikler ve durum çubukları için
ai-usage-cli doctor                 # her kaynağı tek tek denetler, neyin neden çalışmadığını yazar
ai-usage-cli install | uninstall    # menü ve oturum açılışı girişleri
ai-usage --service                  # arayüzsüz servis (Plasma bileşeni bunu D-Bus ile kendisi başlatır)
```

`ai-usage-cli` komutunu kurulum betiği ekler. Hazır paketlerde aynı komutlar şöyle çalışır: Linux'ta `ai-usage status`, Windows'ta kurulum klasöründeki `ai-usage-cli.exe status` (Microsoft Store sürümünde `ai-usage status`), macOS'ta `"/Applications/AI Usage.app/Contents/MacOS/ai-usage" status`.

## Sayılar nasıl hesaplanır

- **Panel / tepsi sayısı:** Ayarlara göre ya *en kısıtlı pencere* (varsayılan) ya da *hesap ortalaması* gösterilir. Yalnızca genel 5 saatlik ve haftalık pencereler sayılır; model özelindeki pencereler ayrı gösterilir. Eski veya süresi geçmiş ölçümler sayıya katılmaz; “İkona kat” anahtarıyla hesap hariç tutulabilir. *En kısıtlı pencere* modunda 5 saatlik ya da haftalık limiti dolmuş (%0) bir hesap, kullanılabilir başka hesap olduğu sürece sayılmaz: sayı hâlâ kullanılabilenleri gösterir, Limitler'deki halkanın altında kaç hesabın dolu olduğu ve ilkinin ne zaman açılacağı yazar. Hepsi doluysa sayı 0 olur. *Hesap ortalaması* modunda dolmuş hesap 0 olarak ortalamaya girer. Halkasız `–` güncel ölçüm olmadığını gösterir.
- **Token sayımı:** Claude Code'da bir yanıt birden çok satıra yazılır; aynı yanıt (mesaj kimliği + istek kimliği) bir kez sayılır. Codex sayaçları birikimlidir; aradaki fark alınır, devam ettirilen oturumlar ikinci kez sayılmaz. Mesaj içerikleri okunmaz ve saklanmaz.
- **Maliyet:** model fiyatı × (girdi, çıktı, önbellek okuma, 5 dk ve 1 saatlik önbellek yazma). Fiyatlar günde bir LiteLLM'in herkese açık listesinden güncellenir; çevrimdışıyken yerleşik liste kullanılır. Uzun bağlam ek ücretleri uygulanmaz.

## Gizlilik

Gizlilik politikasının tamamı (İngilizce ve Türkçe): [PRIVACY.md](PRIVACY.md). Teknik ayrıntılar aşağıdadır.

Tüm veriler cihazda kalır: Linux'ta `~/.local/share/ai-usage`, macOS'ta `~/Library/Application Support/ai-usage`, Windows'ta `%LOCALAPPDATA%\ai-usage` (`AI_USAGE_HOME` ile değiştirilebilir). Kullanım rakamlarınız, hesaplarınız ve ayarlarınız hiçbir yere gönderilmez. Ağ istekleri yalnızca şunlara gider: Anthropic ve OpenAI kullanım uç noktaları, kendi yönlendirici sunucularınız, fiyat listesi için `raw.githubusercontent.com`, yeni sürüm denetimi için GitHub (açıksa günde birkaç kez son sürümün bilgi dosyası `update.json` okunur, bununla bir şey gönderilmez; paket yalnızca *Güncelle*'ye basınca indirilir), isimsiz kullanım sayımı için `pofuduk.kshup.com` (aşağıda) ve sizin açtığınız kaynakların kendi adresleri (Antigravity için yalnızca bu bilgisayardaki `127.0.0.1`). Microsoft Store sürümü GitHub'a yeni sürüm sormaz, güncellemeleri Store getirir; verileri Kurulum bölümünde yazan paket klasöründe tutar.

**İsimsiz kullanım sayımı.** Kaç kişinin AI Usage kullandığını görebilmek için uygulama açıkken günde bir kez `pofuduk.kshup.com`'a küçük bir istek gönderir: ilk gönderimde oluşturulan rastgele bir kurulum numarası, sürüm numarası, işletim sistemi ve işlemci türü. Hesaplarınız, kullanım rakamlarınız ve ayarlarınız gönderilmez; sunucu IP adresini veritabanına yazmaz, her kurulum için günde tek bir satır tutar ve bir yıldan eski satırları siler. İlk istek açılıştan beş dakika sonra gider. **Ayarlar → Sistem → İsimsiz kullanım sayımına katıl** ile kapatılır. Örnek veriyle (`--demo`), depo klasöründen doğrudan çalıştırınca ve Microsoft Store sürümünde sayım yapılmaz; `install.sh` ile yapılan kurulum sayılır.

Girdiğiniz anahtarlar yalnızca `secrets.json` dosyasında (izinler 0600) durur, arayüze ve `settings.json` dosyasına yazılmaz. Her anahtar yalnızca kendi sağlayıcısının sabit adresine HTTPS ile gönderilir; yönlendirmeler izlenmez. Tek istisna Antigravity'dir: uygulamanın kendi oturum belirteci bilgisayardan çıkmaz, yalnızca o uygulamanın 127.0.0.1'de dinlediği porta gider (uygulamanın hub sunucusu düz HTTP konuştuğu için HTTPS'ten sonra HTTP de denenir). Başka bir programın kayıtlı oturumunu kullanan kaynaklar **salt okunur** çalışır: oturumu yenilemez, dosyaya yazmaz, veritabanını kopyalamaz ya da kilitlemez. Süresi dolmuş bir oturum gönderilmez. Her biri ayarlarda ayrı bir anahtarla açılır:

| Kaynak | Okunan dosya | İstek gittiği adres |
|---|---|---|
| Cursor | `~/.config/Cursor/User/globalStorage/state.vscdb` (tek anahtar sorgusu) veya `~/.config/cursor/auth.json` | `cursor.com` |
| GitHub Copilot | `~/.config/github-copilot/hosts.json` / `apps.json` | `api.github.com` |
| JetBrains AI | `~/.config/JetBrains/<IDE>/options/AIAssistantQuotaManager2.xml`, `idea.log` sonu | ağa çıkmaz |
| Kiro | `~/.local/share/kiro-cli/data.sqlite3` | `codewhisperer.us-east-1.amazonaws.com`, `q.eu-central-1.amazonaws.com` |
| Grok CLI | `~/.grok/auth.json` | `cli-chat-proxy.grok.com` |
| Kimi Code CLI | `~/.kimi-code/credentials/kimi-code.json` | `api.kimi.com` |
| Codebuff CLI | `~/.config/manicode/credentials.json` | `www.codebuff.com` |
| Gemini CLI | `~/.gemini/oauth_creds.json` | `cloudcode-pa.googleapis.com` |
| Antigravity | Linux: bu kullanıcının süreçlerinin `/proc/<pid>/status` ve `cmdline` bilgisi (yalnızca bellekte), eşleşen sürecin `/proc/<pid>/fd` bağlantıları, `/proc/net/tcp` ve `tcp6`. Windows: adı `language_server…exe` ya da `agy.exe` olan, bu kullanıcıya ait süreçlerin komut satırı ve dinlediği TCP portları (Windows API'siyle, yalnızca bellekte). macOS: adı `language_server…` ya da `agy` olan, bu kullanıcıya ait süreçlerin komut satırı ve dinlediği TCP portları (libproc ve sysctl ile, yalnızca bellekte); uygulamanın sunucusunda belirteç komut satırında değilse ortamındaki `ANTIGRAVITY_SERVER_CSRF_TOKEN` değişkeni (ortamın geri kalanı tutulmaz). Hepsinde belirteç bulunamazsa `~/.gemini/antigravity/daemon/hub_<port>.json` | `127.0.0.1` (yalnızca uygulamanın kendi portu) |
| Windsurf | `~/.config/Windsurf/User/globalStorage/state.vscdb` (tek anahtar sorgusu; API anahtarı satırı okunmaz) | ağa çıkmaz |

Başka programların veritabanları (OpenCode, Goose, Kilo, Cursor, Kiro, Windsurf, Zed) değişmeyecek biçimde açılır. Program kapalıysa veritabanı yanında `-wal`/`-shm` dosyası oluşmaz; açıksa onun dosyalarına okuma işareti yazılmaz.

Token kayıtları yalnızca bu bilgisayarda okunur ve hiçbir yere gönderilmez; yalnızca token sayıları, model ve proje adı saklanır, mesaj metni saklanmaz. Bu sürümde eklenenler: Zed (`~/.local/share/zed/threads/threads.db`), Xum/Mux (`~/.xum`, `~/.mux`, `~/.cmux` altındaki `sessions/*/session-usage.json`), Kode (`~/.kode/projects` altındaki `.jsonl` dosyaları; `~/.claude` okunmaz).

## Geliştirme

```sh
python3 -m ai_usage --demo              # örnek veri
python3 -m unittest discover -s tests   # testler (Qt arayüz testi dahil, ekransız)
```

Tasarım dili ve hareket kuralları [`DESIGN.md`](DESIGN.md) dosyasındadır (awesome-design-md içindeki Raycast tasarımından türetildi). Arayüz `ai_usage/qml/`, veri katmanı `ai_usage/service.py`, `scanner.py`, `limits.py`, `pricing.py`, `omni.py` dosyalarındadır. Yeni kaynaklar eklenti biçimindedir; her biri tek bir dosyadır ve kurallar paketin açıklamasında yazar: ajan kayıtları `ai_usage/logs/`, API anahtarı ve yerel oturum okuyucuları `ai_usage/quota/`, yönlendiriciler `ai_usage/routers/`. Araştırma notları ve kaynak satır atıfları `docs/research/` klasöründedir. Plasma bileşeni `plasmoid/` klasöründedir. Kurulumda ortak QML dosyaları bileşenin içine kopyalanır. Bileşen servisle `io.aiusage.Daemon` adı üzerinden konuşur (`ai_usage/bus.py`). `Core(rev)` durum belgesini yalnızca değiştiyse ve arayüz metinleri olmadan döndürür. Metinler dil başına bir kez `Strings(dil)` ile alınır. `Call(ad, argümanlar)` yalnızca izin verilen arayüz eylemlerini çalıştırır. `State(rev)` metinleri belgenin içinde gönderir ve 1.1'den önceki bileşenler için korunur.

Süreçler: `ai_usage/daemon.py` arayüzsüz servistir (QCoreApplication; `--service`, ya da Plasma bileşeni kuruluyken menüden açılış). `ai_usage/backend.py` veri tarafıdır: yenileme, bildirim ve durum belgesi. `ai_usage/remote.py` pencere istemcisidir (`--client`): her şeyi servisten D-Bus ile okur ve kapanınca biter. `ai_usage/gui.py` Plasma dışındaki tam uygulamadır: tepsi, panel ve pencere tek süreçtedir; bir dakika gizli kalan panel ve pencere serbest bırakılır.

Bileşeni Plasma'yı yeniden başlatmadan denemek için: `plasmawindowed io.aiusage.plasmoid`.

## Lisans

AI Usage, [Commons Clause koşuluyla MIT](LICENSE.md) lisanslıdır. İş dahil her amaçla ücretsiz kullanabilir, kodu inceleyip değiştirebilir ve paylaşabilirsin. Yasak olan tek şey satmak: AI Usage'ı ya da değerini tamamen veya büyük ölçüde ondan alan bir ürünü veya hizmeti (barındırma, kurulum ya da destek hizmeti dahil) para karşılığı sunmak. Paylaşılan her kopyada lisans metni ve telif satırı korunmalıdır.

Kullanılan açık kaynak kütüphaneler (Qt for Python ve diğerleri) kendi lisanslarıyla gelir.

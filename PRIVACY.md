# AI Usage: Privacy Policy

[Türkçe](#gizlilik-politikası)

Last updated: 2 January 2027

AI Usage is a desktop app that shows how much of your AI subscriptions and API balances is left. It is published by Tunahan İPEK. This policy covers the Windows, macOS and Linux versions.

**In short**

- To read your limits, the app uses sign-ins and API keys that are on your computer, and sends each one only to the service it belongs to.
- Your usage figures, accounts, keys and settings are not sent to the developer.
- The developer receives one thing: a small daily usage count with a random install number. You can turn it off.
- There are no ads and no analytics or tracking libraries.

## What the app reads on your computer

| Data | Why | When |
|---|---|---|
| The sign-in saved by Claude Code (its credentials file, or the Keychain on macOS) and by the Codex CLI, with the account's e-mail, organization and plan | To ask Anthropic and OpenAI for your limits and to label the account | On by default; can be turned off |
| Log files of AI coding tools such as Claude Code and Codex | To count tokens. The app keeps token counts, model names, times and project folder paths. It does not keep message text | On by default; can be turned off |
| The sign-in of another tool: Cursor, GitHub Copilot, Kiro, Grok CLI, Kimi Code CLI, Codebuff CLI, Gemini CLI or Antigravity. For JetBrains AI and Windsurf, only the quota data they keep locally; for OpenCode, only the names of its connected accounts | To show that tool's accounts and quota | Only after you turn that source on |
| API keys and router addresses that you enter | To show balances, quotas and router traffic | Only if you add them |

Other tools' sign-ins are read only. The app does not renew, change or copy them.

## What the app sends, and to whom

| Recipient | What is sent | When |
|---|---|---|
| Anthropic (`api.anthropic.com`) | Your Claude Code access token | While Claude limits are on |
| OpenAI (`chatgpt.com`) | Your Codex access token and ChatGPT account ID. If the saved token has expired, the app asks the Codex CLI on your computer, which contacts OpenAI itself | While Codex limits are on |
| The provider of a source you turned on or a key you added | That sign-in or key, and an account, team or region setting if the provider needs one | While that source is on |
| A router you added, such as OmniRoute or LiteLLM | The key you entered for it | While that router is set up |
| GitHub (`raw.githubusercontent.com`) | A plain download request for the public model price list | At most once a day |
| GitHub (`github.com`) | A plain download request for the latest version's information file. The update itself is downloaded only when you choose to update | Shortly after start and every six hours; can be turned off. Not in the Microsoft Store version |
| The developer (`pofuduk.kshup.com`) | The usage count described below | Once a day; can be turned off. Not in the Microsoft Store version |

Keys and sign-ins go to the provider's fixed address over HTTPS, and redirects are refused. There are two local exceptions: a router on your own computer may use plain HTTP, and Antigravity's token goes only to the Antigravity app on your own computer (`127.0.0.1`). The address of each provider is listed in the [source code](https://github.com/ipeq32/ai-usage/tree/main/ai_usage/quota).

Like any internet request, these show your IP address to the service that receives them. Each service handles the data under its own privacy policy.

## The daily usage count

This shows the developer how many people use the app. Five minutes after start, and then at most once a day, the app sends:

- the app's name and version,
- a random install number, created on your computer and not derived from you, your accounts or your hardware,
- the operating system (Windows, macOS or Linux) and the processor type.

The server keeps one row per install per day and deletes rows after one year. It does not write your IP address to its database. The server runs on Cloudflare, which processes the IP address to deliver the request and to limit how many requests one address can send per minute.

To turn it off: **Settings → System → Take part in the anonymous usage count**. Nothing more is sent after that.

## What is stored on your computer

The app keeps its data in one folder:

- Windows: `%LOCALAPPDATA%\ai-usage` (Microsoft Store version: inside the app's own package folder)
- macOS: `~/Library/Application Support/ai-usage`
- Linux: `~/.local/share/ai-usage`

It holds your settings, the latest limits, account names or e-mail addresses, plan names, and the usage history with model names and project folder paths.

API keys you enter are stored in `secrets.json` in that folder. **This file is not encrypted.** On macOS and Linux only your user account can read it; on Windows it is protected by the permissions of your user folder.

## Keeping and deleting your data

- Data stays on your computer until you delete it. Uninstalling the app does not delete the data folder; to remove everything, delete the folder after uninstalling.
- Removing a key or router in the settings also deletes its saved key.
- Usage count rows are deleted from the server after one year.

## Changes and contact

Changes to this policy are published on this page, and earlier versions stay visible in the [file's history](https://github.com/ipeq32/ai-usage/commits/main/PRIVACY.md).

For questions, open an issue at [github.com/ipeq32/ai-usage/issues](https://github.com/ipeq32/ai-usage/issues). Issues are public, so do not include keys or personal information.

---

# Gizlilik Politikası

Son güncelleme: 2 Ocak 2027

AI Usage, yapay zekâ aboneliklerinizden ve API bakiyelerinizden ne kadar kaldığını gösteren bir masaüstü uygulamasıdır. Yayıncısı Tunahan İPEK'tir. Bu politika Windows, macOS ve Linux sürümlerini kapsar.

**Kısaca**

- Uygulama limitlerinizi okumak için bilgisayarınızdaki oturumları ve API anahtarlarını kullanır; her birini yalnızca ait olduğu hizmete gönderir.
- Kullanım rakamlarınız, hesaplarınız, anahtarlarınız ve ayarlarınız geliştiriciye gönderilmez.
- Geliştiriciye giden tek şey, rastgele bir kurulum numarası içeren küçük bir günlük kullanım sayımıdır. Kapatabilirsiniz.
- Reklam, analiz ya da izleme kütüphanesi yoktur.

## Bilgisayarınızda okunanlar

| Veri | Neden | Ne zaman |
|---|---|---|
| Claude Code'un (kimlik dosyası, macOS'ta Anahtar Zinciri) ve Codex CLI'nin kayıtlı oturumu; hesabın e-postası, kuruluşu ve planı | Limitlerinizi Anthropic ve OpenAI'a sormak ve hesabı adlandırmak için | Varsayılan olarak açık; kapatılabilir |
| Claude Code ve Codex gibi yapay zekâ kodlama araçlarının kayıt dosyaları | Token saymak için. Token sayıları, model adları, zamanlar ve proje klasörü yolları saklanır; mesaj metni saklanmaz | Varsayılan olarak açık; kapatılabilir |
| Başka bir aracın oturumu: Cursor, GitHub Copilot, Kiro, Grok CLI, Kimi Code CLI, Codebuff CLI, Gemini CLI ya da Antigravity. JetBrains AI ve Windsurf'te yalnızca yerelde tuttukları kota verisi; OpenCode'da yalnızca bağlı hesapların adları | O aracın hesaplarını ve kotasını göstermek için | Yalnızca o kaynağı siz açarsanız |
| Girdiğiniz API anahtarları ve yönlendirici adresleri | Bakiye, kota ve yönlendirici trafiğini göstermek için | Yalnızca siz eklerseniz |

Başka araçların oturumları salt okunur kullanılır. Uygulama onları yenilemez, değiştirmez ve kopyalamaz.

## Gönderilenler ve alıcıları

| Alıcı | Gönderilen | Ne zaman |
|---|---|---|
| Anthropic (`api.anthropic.com`) | Claude Code erişim belirteciniz | Claude limitleri açıkken |
| OpenAI (`chatgpt.com`) | Codex erişim belirteciniz ve ChatGPT hesap kimliğiniz. Kayıtlı belirtecin süresi dolmuşsa uygulama bilgisayarınızdaki Codex CLI'ye sorar; OpenAI'a o bağlanır | Codex limitleri açıkken |
| Açtığınız kaynağın ya da eklediğiniz anahtarın sağlayıcısı | O oturum ya da anahtar; sağlayıcı istiyorsa hesap, takım ya da bölge bilgisi | O kaynak açıkken |
| OmniRoute ya da LiteLLM gibi, eklediğiniz bir yönlendirici | Onun için girdiğiniz anahtar | O yönlendirici ekliyken |
| GitHub (`raw.githubusercontent.com`) | Herkese açık model fiyat listesi için düz bir indirme isteği | En fazla günde bir |
| GitHub (`github.com`) | Son sürümün bilgi dosyası için düz bir indirme isteği. Güncellemenin kendisi yalnızca siz isteyince indirilir | Açılıştan kısa süre sonra ve altı saatte bir; kapatılabilir. Microsoft Store sürümünde yok |
| Geliştirici (`pofuduk.kshup.com`) | Aşağıda anlatılan kullanım sayımı | Günde bir; kapatılabilir. Microsoft Store sürümünde yok |

Anahtarlar ve oturumlar sağlayıcının sabit adresine HTTPS ile gider, yönlendirmeler reddedilir. İki yerel istisna vardır: kendi bilgisayarınızdaki bir yönlendirici düz HTTP kullanabilir; Antigravity'nin belirteci de yalnızca kendi bilgisayarınızdaki Antigravity uygulamasına (`127.0.0.1`) gider. Her sağlayıcının adresi [kaynak kodunda](https://github.com/ipeq32/ai-usage/tree/main/ai_usage/quota) yazar.

Her internet isteği gibi bunlar da IP adresinizi isteği alan hizmete gösterir. Her hizmet veriyi kendi gizlilik politikasına göre işler.

## Günlük kullanım sayımı

Geliştiriciye uygulamayı kaç kişinin kullandığını gösterir. Uygulama, açılıştan beş dakika sonra ve ardından en fazla günde bir kez şunları gönderir:

- uygulamanın adı ve sürümü,
- bilgisayarınızda oluşturulan rastgele bir kurulum numarası (sizden, hesaplarınızdan ya da donanımınızdan türetilmez),
- işletim sistemi (Windows, macOS ya da Linux) ve işlemci türü.

Sunucu her kurulum için günde tek satır tutar ve satırları bir yıl sonra siler. IP adresinizi veritabanına yazmaz. Sunucu Cloudflare üzerinde çalışır; Cloudflare IP adresini isteği iletmek ve bir adresin dakikada gönderebileceği istek sayısını sınırlamak için işler.

Kapatmak için: **Ayarlar → Sistem → İsimsiz kullanım sayımına katıl**. Kapattıktan sonra bir şey gönderilmez.

## Bilgisayarınızda saklananlar

Uygulama verilerini tek bir klasörde tutar:

- Windows: `%LOCALAPPDATA%\ai-usage` (Microsoft Store sürümünde uygulamanın kendi paket klasöründe)
- macOS: `~/Library/Application Support/ai-usage`
- Linux: `~/.local/share/ai-usage`

Burada ayarlarınız, son limitler, hesap adları ya da e-posta adresleri, plan adları ve model adları ile proje klasörü yollarını içeren kullanım geçmişi durur.

Girdiğiniz API anahtarları bu klasördeki `secrets.json` dosyasında saklanır. **Bu dosya şifreli değildir.** macOS ve Linux'ta onu yalnızca sizin kullanıcı hesabınız okuyabilir; Windows'ta kullanıcı klasörünüzün izinleriyle korunur.

## Verilerin saklanması ve silinmesi

- Veriler siz silene kadar bilgisayarınızda kalır. Uygulamayı kaldırmak veri klasörünü silmez; her şeyi silmek için kaldırdıktan sonra klasörü de silin.
- Ayarlardan bir anahtarı ya da yönlendiriciyi kaldırmak kayıtlı anahtarını da siler.
- Kullanım sayımı satırları bir yıl sonra sunucudan silinir.

## Değişiklikler ve iletişim

Bu politikadaki değişiklikler bu sayfada yayımlanır; önceki sürümler [dosyanın geçmişinde](https://github.com/ipeq32/ai-usage/commits/main/PRIVACY.md) görünür.

Sorularınız için [github.com/ipeq32/ai-usage/issues](https://github.com/ipeq32/ai-usage/issues) adresinde bir kayıt açabilirsiniz. Kayıtlar herkese açıktır; anahtar ya da kişisel bilgi yazmayın.

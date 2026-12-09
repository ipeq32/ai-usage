# AI Usage 1.0 · tasarım

**Amaç:** KDE'deki “Agents Usage” plasmoid'inin gösterdiklerini (limitler, token toplamı, API karşılığı, aylık grafik, model listesi) her masaüstünde çalışan bir tepsi uygulamasında sunmak. OmniRoute gibi yönlendiricilerle kararlı çalışmalı ve daha ayrıntılı olmalı.

## Katmanlar

| Dosya | Görev |
|---|---|
| `limits.py` | Claude `/api/oauth/usage` ve Codex `wham/usage` sorguları. Kimlik bilgileri salt okunur; yenileme veya yazma yok. |
| `omni.py` | OmniRoute yönetim API'si (yalnız GET): hesap kotaları, trafik analitiği, combo → model eşlemesi, `whoami`. |
| `scanner.py` | `~/.claude/projects` ve `~/.codex/sessions` JSONL kayıtlarının artımlı taranması; SQLite'ta saatlik toplamlar. |
| `pricing.py` | LiteLLM fiyat listesi (günlük önbellek, yerleşik yedek), model adı normalleştirme, takma adlar. |
| `usage_view.py` | Dönem/ajan/yol filtresiyle rapor: grafik kovaları, modeller, projeler, ısı haritası, içgörüler. |
| `service.py` | Ayarlar, gizli anahtarlar (0600), limit önbelleği, kaynakları paralel toplama, tepsi sayısı. |
| `gui.py` + `qml/` | Tepsi, panel, pencere. QML'e tek bir JSON durum belgesi gider (`stateJson`), büyük sayılar taşmaz. |
| `__main__.py`, `autostart.py` | CLI (`status`, `doctor`, `install`) ve Linux/macOS/Windows oturum açılışı girişleri. |

## Kararlar

- **Kaynaklar toplanmaz.** OmniRoute üzerinden geçen CLI oturumları yerel kayıtlarda da görünür. Yerel kayıtlar ve OmniRoute trafiği ayrı görünümlerdir.
- **Yönlendirici yolu korunur.** Codex `session_meta.model_provider`, Claude model adı/mesaj kimliği biçimiyle doğrudan veya yönlendirici trafiği ayrılır. Combo adları (ör. `codex`) fiyatlanmaz; OmniRoute çağrı kayıtlarından veya kullanıcı eşlemesiyle gerçek modele bağlanır.
- **Çift sayım yok.** Claude yanıtları `message.id:requestId` ile tekilleştirilir (en büyük değer alınır). Codex birikimli sayaçlarının farkı alınır; devam ettirilen oturumun ilk olayı yalnız son turu sayar.
- **Geçmiş kalıcıdır.** CLI kayıtları silinse de toplamlar SQLite'ta kalır. Dosya yeniden yazılırsa o dosyanın katkısı çıkarılıp yeniden okunur.
- **Eski veri sayılmaz.** Sıfırlama zamanı geçmiş veya kaynağın yenileme aralığını aşmış ölçümler tepsi sayısına girmez. OmniRoute 70 dakikalık senkronizasyon aralığına göre değerlendirilir.
- **Hız tahmini:** pencerenin geçen payı ile kullanılan payı karşılaştırılır; tükenme zamanı sıfırlamadan önceyse gösterilir ve bildirilir.

## Görsel dil

`DESIGN.md` (Raycast'ten türetilmiş): koyu yüzey basamakları, ince çizgiler, gölge yok, tek beyaz birincil düğme. Grafik renkleri dataviz doğrulayıcısıyla iki yüzeyde de denetlendi. Açık tema aynı belirteçlerden türetilir.

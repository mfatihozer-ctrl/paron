"""Paron Yardım Merkezi için yapılandırılmış, i18n destekli rehber içeriği ve arama filtresi."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from paron.i18n import _


@dataclass(frozen=True, slots=True)
class HelpTopic:
    """Yardım Merkezi sol listesinde ve okuma alanında gösterilen tek bir rehber konusu."""

    id: str
    title: str
    icon_name: str
    summary: str
    keywords: tuple[str, ...]
    sections: tuple[tuple[str, str], ...]


def fold_turkish(text: str) -> str:
    """Türkçe büyük/küçük harf duyarsız arama için metni normalize eder."""
    return text.replace("İ", "i").replace("I", "ı").casefold().replace("\u0307", "")


def filter_help_topics(topics: Sequence[HelpTopic], query: str) -> list[HelpTopic]:
    """Başlık, özet, anahtar kelimeler ve bölüm metinlerinde çoklu kelime araması yapar."""
    tokens = [fold_turkish(part) for part in query.split() if part.strip()]
    if not tokens:
        return list(topics)
    matched: list[HelpTopic] = []
    for topic in topics:
        haystack_parts = [topic.title, topic.summary, *topic.keywords]
        for sec_title, sec_body in topic.sections:
            haystack_parts.append(sec_title)
            haystack_parts.append(sec_body)
        haystack = fold_turkish("\n".join(haystack_parts))
        if all(token in haystack for token in tokens):
            matched.append(topic)
    return matched


def get_help_topics() -> list[HelpTopic]:
    """Paron'un tüm temel kullanım alanlarını kapsayan 10 yardım konusunu döner."""
    return [
        HelpTopic(
            id="getting-started",
            title=_("Başlangıç ve İlk Cihaz Eşleştirme"),
            icon_name="phone-symbolic",
            summary=_("Telefonunuzu USB veya Wi-Fi üzerinden tek seferde tanıtın, misafir cihazları güvenli biçimde onaylayın."),
            keywords=("eşleştirme", "yeni cihaz ekle", "sihirbaz", "usb", "wifi", "birleştirme", "misafir"),
            sections=(
                (_("1. Yeni Cihaz Nasıl Eklenir?"),
                 _("Sol kenar çubuğunun altındaki 'Yeni Cihaz Ekle' düğmesine tıklayın. Açılan 3 adımlı sihirbazda USB veya Wi-Fi üzerinden algılanan cihazlar listelenir. Cihazınıza anlaşılır bir ad verip eklediğinizde sol listedeki 'Tanınan Cihazlar' bölümüne kaydedilir.")),
                (_("2. Tek Seferlik Eşleştirme ve Misafir İzolasyonu"),
                 _("Ortak Wi-Fi ağında görülen yabancı telefonlar ana listenize otomatik eklenmez. Yeni bir cihaz algılandığında kenar çubuğunun üstünde bilgi bandı belirir; yalnızca kendi cihazlarınızı 'Eşleştir' ile onaylarsınız.")),
                (_("3. USB ve Wi-Fi Kanallarını Birleştirme"),
                 _("Aynı telefonu daha önce Wi-Fi ile eklediyseniz sonradan USB ile bağladığınızda ikinci kez yeni cihaz açmayın. Sihirbazın ilk adımında 'Mevcut Cihaza Bağla (USB + Wi-Fi Birleştir)' seçeneğini işaretleyip var olan cihazınızı seçin.")),
            ),
        ),
        HelpTopic(
            id="fdroid-kdeconnect",
            title=_("F-Droid KDE Connect Kurulumu (Wi-Fi Köprüsü)"),
            icon_name="network-wireless-symbolic",
            summary=_("Kablosuz dosya aktarımı, SFTP yedekleme, bildirim ve SMS köprüsü için telefon tarafında F-Droid KDE Connect kurun."),
            keywords=("f-droid", "fdroid", "kde connect", "kdeconnect", "sftp", "wifi", "ip ekle", "izinler"),
            sections=(
                (_("Neden Google Play Yerine F-Droid Sürümü?"),
                 _("Google Play politika kısıtlamaları nedeniyle Play Store'daki KDE Connect sürümü telefonun tüm depolama alanına SFTP erişimi veremeyebilir ve arka planda kısıtlanabilir. F-Droid sürümü tam dosya erişimi ve kararlı Wi-Fi yedekleme sunar.")),
                (_("Kurulum ve Gerekli İzinler"),
                 _("1) Telefonunuza f-droid.org üzerinden F-Droid uygulamasını kurun.\n"
                   "2) F-Droid içinden 'KDE Connect' aratıp yükleyin.\n"
                   "3) Uygulamada 'Dosya sistemi sunucusu (SFTP)' eklentisini açın ve tüm depolama erişimi iznini verin.\n"
                   "4) Bildirim, SMS, Rehber ve Çağrı izinlerini onaylayarak Ana Ekran canlı köprüsünü etkinleştirin.")),
                (_("Cihaz Wi-Fi Listesinde Görünmüyorsa"),
                 _("Bilgisayar ve telefonun aynı Wi-Fi ağında olduğundan emin olun. Ev yönlendiricisinde 'AP/İstemci İzolasyonu' kapalı olmalıdır. Yine de görünmezse 'Yeni Cihaz Ekle' penceresindeki 'Wi-Fi IP ile Bul' kutusuna telefondaki IP adresini yazıp 'IP Ekle' düğmesine basın.")),
            ),
        ),
        HelpTopic(
            id="adb-setup",
            title=_("USB & Kablosuz ADB (Geliştirici Seçenekleri)"),
            icon_name="utilities-terminal-symbolic",
            summary=_("Yüksek hızlı USB/Wi-Fi yedekleme ve scrcpy ekran yansıtma için Android Geliştirici Seçeneklerini etkinleştirin."),
            keywords=("adb", "usb", "geliştirici seçenekleri", "derleme numarası", "hata ayıklama", "kablosuz adb"),
            sections=(
                (_("Geliştirici Seçeneklerini Açma"),
                 _("Telefonda Ayarlar > Telefon Hakkında > Yazılım Bilgileri yolunu açın ve 'Derleme Numarası' (veya MIUI/HyperOS sürümü) üzerine 7 kez art arda dokunun. Ekran kilidiniz istendiğinde onaylayın.")),
                (_("USB Hata Ayıklama ve Bilgisayar Onayı"),
                 _("Ayarlar > Geliştirici Seçenekleri menüsünden 'USB Hata Ayıklama' anahtarını açın. Telefonu USB kablosuyla Pardus'a bağladığınızda telefonda beliren RSA parmak izi penceresinde 'Bu bilgisayara her zaman izin ver' kutusunu işaretleyip 'İzin Ver' deyin.")),
                (_("Kablosuz ADB (Android 11+ Satır A ve Satır B)"),
                 _("Kablo olmadan ekran yansıtma veya hızlı aktarım için telefonda 'Kablosuz Hata Ayıklama'yı açın:\n"
                   "• Satır A (İlk Eşleştirme): Telefonda 'Eşleştirme koduyla cihaz eşleştir' ekranını açın; gösterilen IP:Port ve 6 haneli kodu sihirbazın 3. adımındaki eşleştirme satırına girin.\n"
                   "• Satır B (Bağlantı): Eşleştirme sonrası ana Kablosuz Hata Ayıklama ekranındaki IP:Port bilgisini bağlantı alanına yazıp bağlanın. Cihaz USB ile bağlıyken tek tıkla kablosuz ADB'ye de geçebilirsiniz.")),
            ),
        ),
        HelpTopic(
            id="backup-offload",
            title=_("Akıllı Yedekleme ve Güvenli Boşaltma"),
            icon_name="document-save-symbolic",
            summary=_("Fotoğraf, video, belge, APK, rehber ve SMS'lerinizi SHA-256 hash doğrulamasıyla güvenle yedekleyin ve yer açın."),
            keywords=("yedekleme", "önizleme", "boşaltma", "sha-256", "koruma", "otomatik", "apk", "rehber", "sms"),
            sections=(
                (_("Önizleme ve Şimdi Yedekle"),
                 _("Sol listeden cihazınızı seçip 'Yedekleme' sekmesine geçin. 'Önizleme' düğmesi önce kopyalanacak yeni dosyaları, atlanacak mevcut kopyaları ve toplam boyutu hesaplar. Hazır olduğunuzda 'Şimdi Yedekle' ile aktarımı başlatın.")),
                (_("Doğrulamalı Güvenli Boşaltma ve Son X Gün Koruması"),
                 _("Telefondan dosya silme varsayılan olarak kapalıdır. 'Güvenli Boşaltma'yı açtığınızda Paron yalnızca hedef diske eksiksiz aktarılan ve SHA-256 bütünlük doğrulaması %100 onaylanan dosyaları telefondan kaldırır. 'Son X gün içindekileri koru' ayarıyla yeni çekilen fotoğraf ve videolarınızı telefonda tutabilirsiniz.")),
                (_("Otomatik Yedekleme, APK, Rehber ve SMS"),
                 _("Cihaz ayarlarından 'Cihaz bağlandığında otomatik yedekle' veya periyodik zamanlama tanımlayabilirsiniz. Ayrıca yüklü uygulamaların APK yedeğini, Rehberi (.vcf) ve SMS mesajlarını da tek yedekleme görevine dahil edebilirsiniz.")),
            ),
        ),
        HelpTopic(
            id="deduplication",
            title=_("Tekilleştirme (Hardlink ve Görsel Benzerlik)"),
            icon_name="edit-find-replace-symbolic",
            summary=_("Birebir aynı dosyalar için diskte sıfır ekstra alan harcayın ve görsel olarak benzer fotoğrafları tespit edin."),
            keywords=("tekilleştirme", "hardlink", "dhash", "hamming", "benzerlik", "kopya", "yer kazan"),
            sections=(
                (_("Kopya Dosya Politikaları"),
                 _("Yedekleme veya profil ayarlarında 3 mod seçebilirsiniz:\n"
                   "• Kesin Kopyaları Atla: SHA-256 defterinde zaten varsa dosyayı yeniden kopyalamaz.\n"
                   "• Hardlink ile Yer Kazan: Aynı dosya sisteminde farklı klasör/cihaz görünümleri oluştururken diskte yalnızca tek veri bloğu tutar.\n"
                   "• Tümünü Koru: Tekilleştirme uygulamadan her kopyayı ayrı saklar.")),
                (_("dHash Görsel Benzerlik Avcısı"),
                 _("Sol alttaki 'Arşiv ve Tekilleştirme' > 'Tekilleştirme' sekmesinden tüm arşivde veya seçili klasörde görsel benzerlik taraması başlatabilirsiniz. Paron algısal dHash parmak iziyle seri çekimleri veya yeniden boyutlandırılmış kopyaları yakalar.")),
                (_("Hamming Eşiği ve Güvenli Temizlik"),
                 _("Hamming eşiği küçüldükçe (ör. 4-6) yalnızca neredeyse özdeş kareler eşleşir; büyüdükçe (ör. 10-12) farklı açılar da listelenir. Sonuçları yan yana önizleyip yalnızca saklamak istemediklerinizi bilinçli biçimde kaldırabilirsiniz.")),
            ),
        ),
        HelpTopic(
            id="archive-browser",
            title=_("Arşiv Gezgini ve Arşiv İşlemleri"),
            icon_name="folder-saved-search-symbolic",
            summary=_("Telefon bağlı değilken bile tüm yedeklerinizi arayın, önizleyin; eski arşivlerinizi düzenli Paron yapısına aktarın."),
            keywords=("arşiv gezgini", "çevrimdışı", "önizleme", "sağ tık", "çoklu seçim", "içe aktar", "birleştirme"),
            sections=(
                (_("Çevrimdışı Arama, Önizleme ve Çoklu Seçim"),
                 _("Sol alttan 'Arşiv ve Tekilleştirme' > 'Arşiv Gezgini'ni açın. Ad, cihaz, medya türü veya tarih filtresiyle telefon bağlı olmasa bile anında arama yapabilirsiniz. Küçük resim önizlemeleriyle dosyaları inceleyin; sağ tık menüsüyle açın, panoya kopyalayın veya Ctrl/Shift ile çoklu seçim yapıp toplu işlem uygulayın.")),
                (_("Eski Arşivi İçe Aktar"),
                 _("'Arşiv İşlemleri' sekmesinden bilgisayarınızdaki dağınık eski telefon yedek klasörlerini seçebilirsiniz. Paron dosyaları EXIF/tarih bilgisine göre düzenler ve SHA-256 hash defterine işler; böylece sonraki yedeklerde aynı fotoğraflar tekrar kopyalanmaz.")),
                (_("Arşiv Birleştirme, Taşıma ve Silme"),
                 _("Aynı sekmeden farklı cihaz veya eski arşiv kayıtlarını birleştirebilir, arşiv kök klasörünü başka bir diske taşıyabilir ya da seçili arşiv kayıtlarını temizleyebilirsiniz.")),
            ),
        ),
        HelpTopic(
            id="auto-mirror",
            title=_("Otomatik Aynalama ve Bulut Senkronu"),
            icon_name="emblem-synchronizing-symbolic",
            summary=_("Arşivinizi harici USB disk, NAS veya Nextcloud/Syncthing klasörlerine otomatik ve güvenli biçimde aynalayın."),
            keywords=("aynalama", "bulut", "senkron", "hardlink", "usb", "nas", "mount", "hedef"),
            sections=(
                (_("Çoklu Hedef ve Bulut Klasörü Ekleme"),
                 _("Arşiv veya genel ayarlar üzerinden birden fazla aynalama hedefi ekleyebilirsiniz. Nextcloud, Syncthing veya Dropbox senkron klasörünüzü hedef göstererek yedeklerin otomatik buluta akmasını sağlayabilirsiniz.")),
                (_("Aynı Diskte Sıfır Alan Harcayan Hardlink Aynalama"),
                 _("Hedef klasör ana arşivle aynı dosya sistemindeyse Paron kopya oluşturmak yerine hardlink kullanır; böylece örneğin bulut klasöründe 0 bayt ekstra disk alanı harcanır. Farklı fiziksel disklerde artımlı kopyalama yapılır.")),
                (_("Harici USB / NAS Mount Koruması ve Silme Politikası"),
                 _("Harici disk veya ağ paylaşımı bağlı değilken Paron boş bağlama noktasına (mount point) yazıp kök diskinizi doldurmaz; hedef doğrulanmazsa işlemi güvenle atlar. Silinen dosyaların hedefte korunup korunmayacağını hedef politikasından seçebilirsiniz.")),
            ),
        ),
        HelpTopic(
            id="mirror-webcam",
            title=_("Ekran Yansıtma ve Sanal Webcam (scrcpy)"),
            icon_name="video-display-symbolic",
            summary=_("Telefon ekranınızı Paron içinde canlı kontrol edin, ekran kapalıyken yayınlayın veya telefon kamerasını webcam yapın."),
            keywords=("scrcpy", "ekran yansıtma", "gömülü", "webcam", "v4l2loopback", "kamera", "harici pencere"),
            sections=(
                (_("Gömülü Canlı Ekran ve Harici Pencere"),
                 _("ADB yetkili cihaz seçiliyken sağ üstteki ekran yansıtma düğmesine tıklayarak telefon ekranını doğrudan Paron penceresinin sağ sütununda (3. sütun) açıp fare/klavye ile yönetebilirsiniz. İsterseniz araçlar bölümünden bağımsız harici pencere olarak da başlatabilirsiniz.")),
                (_("Ekranı Kapatarak Yansıtma ve Performans"),
                 _("Telefonun fiziksel ekranını kapalı tutup yalnızca bilgisayardan görüntülemek için 'Ekranı Kapat' seçeneğini kullanın; böylece pil ve ısınma azalır. Çözünürlük, bit hızı ve 'Her Zaman Üstte' seçenekleri cihaz profilinden özelleştirilebilir.")),
                (_("Sanal Webcam (v4l2loopback)"),
                 _("Pardus üzerinde `v4l2loopback` çekirdek modülü etkinse telefon kamerasını 'Paron Webcam' sanal kamera aygıtına yönlendirebilirsiniz. Ardından Firefox, Chrome/Meet, OBS Studio veya Zoom içinde doğrudan kameranız olarak seçebilirsiniz.")),
            ),
        ),
        HelpTopic(
            id="live-bridge",
            title=_("Canlı Köprü: Bildirimler, SMS, Pano ve Dosya Paylaşımı"),
            icon_name="mail-send-symbolic",
            summary=_("Bildirimleri görün, SMS yanıtlayın, panoyu paylaşın ve sürükle-bırak ile anında dosya gönderin."),
            keywords=("canlı köprü", "ana ekran", "bildirim", "sms", "pano", "sürükle bırak", "telefonumu bul", "pil"),
            sections=(
                (_("Ana Ekran Kartları, Bildirim ve SMS"),
                 _("Cihazın 'Ana Ekran' sekmesinde anlık pil yüzdesi, şarj durumu, depolama çubuğu, son bildirimler ve SMS konuşma akışı yer alır. Bilgisayardan gelen bildirimleri görebilir, yeni SMS yazıp yanıtlayabilirsiniz.")),
                (_("Pano Paylaşımı ve Sürükle-Bırak Dosya Gönderme"),
                 _("Metin veya bağlantıları telefonla paylaşmak için pano düğmelerini kullanın; bilgisayarınızdaki herhangi bir dosyayı Ana Ekran'daki bırakma alanına sürükleyip bırakarak kablosuz gönderin. 'Genel Tercihler' içinden dosya yöneticisi sağ tık menüsünü de kurabilirsiniz.")),
                (_("Telefonumu Bul"),
                 _("Telefonunuz ev içinde kaybolduğunda Ana Ekran'daki 'Telefonumu Bul' düğmesi cihaz sessiz modda olsa bile yüksek sesle çaldırarak yerini bulmanızı sağlar.")),
            ),
        ),
        HelpTopic(
            id="profiles-troubleshooting",
            title=_("Cihaz Profilleri, Genel Tercihler ve Sorun Giderme (SSS)"),
            icon_name="preferences-system-symbolic",
            summary=_("Miras/özel ayar mantığını anlayın, sistem tepsisini yönetin ve sık karşılaşılan bağlantı sorunlarını çözün."),
            keywords=("profil", "miras", "genel tercihler", "tepsi", "sss", "sorun giderme", "bağlantı", "dil"),
            sections=(
                (_("Miras ve Cihaz Bazlı Özel Ayarlar"),
                 _("Sol üstteki 'Genel Tercihler' > 'Varsayılan Cihaz Şablonu' tüm cihazlar için temel kuralları belirler. Herhangi bir cihazın 'Cihaz Ayarları' sekmesinde değiştirdiğiniz ayarlar mavi kenar şeridi ve 'Özel' rozetiyle işaretlenir; diğer cihazları etkilemeden yalnızca o cihazda geçerli olur.")),
                (_("Sistem Tepsisi ve Dil Ayarları"),
                 _("'Genel Tercihler' > 'Genel Uygulama' sekmesinden pencere kapatıldığında sistem tepsisinde çalışmaya devam etme davranışını, uygulama dilini (Türkçe/İngilizce) ve masaüstü/dosya yöneticisi entegrasyonunu yönetebilirsiniz.")),
                (_("Sık Sorulan Sorunlar ve Hızlı Çözümler"),
                 _("• Cihaz görünmüyor: Aynı Wi-Fi'da olduğunuzdan ve telefonda F-Droid KDE Connect'in açık olduğundan emin olun; gerekirse IP ile ekleyin.\n"
                   "• ADB 'yetkisiz' görünüyor: USB kablosunu çıkarıp takın ve telefon ekranındaki 'USB Hata Ayıklamaya İzin Ver' onayını kabul edin.\n"
                   "• Yedekleme dosyaları göremiyor: Telefonda KDE Connect SFTP eklentisinin ve 'Tüm dosyalara erişim' izninin açık olduğunu kontrol edin.\n"
                   "• Sanal Webcam görünmüyor: `sudo modprobe v4l2loopback exclusive_caps=1` modülünün yüklü olduğunu ve tarayıcıyı yeniden başlattığınızı doğrulayın.")),
            ),
        ),
    ]


__all__ = ["HelpTopic", "filter_help_topics", "fold_turkish", "get_help_topics"]

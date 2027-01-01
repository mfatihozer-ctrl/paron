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
            summary=_("Telefonunuzu USB kablosuna gerek kalmadan tamamen kablosuz (veya isteğe bağlı USB ile) 5 adımlı sihirbazla tanıtın, misafir cihazları güvenli biçimde onaylayın."),
            keywords=("eşleştirme", "yeni cihaz ekle", "5 adımlı", "sihirbaz", "kablosuz", "usb", "wifi", "birleştirme", "misafir", "eşle ve bağlan", "adb olmadan ileri", "mdns"),
            sections=(
                (_("1. Yeni Cihaz Nasıl Eklenir? (5 Adımlı Sihirbaz)"),
                 _("Sol kenar çubuğunun altındaki 'Yeni Cihaz Ekle' düğmesine tıklayarak 5 adımlı rehberli sihirbazı açın. USB kablosu zorunlu değildir — ekran yansıtma, sanal webcam ve yedekleme dahil tüm özellikler tamamen kablosuz çalışır (USB kablosu yalnızca isteğe bağlı bir alternatiftir). Adım 1'de F-Droid KDE Connect hazırlığını onaylayın, Adım 2'de cihazınızı seçip adlandırın, Adım 3'te Wi-Fi köprüsünü eşleştirin, Adım 4'te kablosuz/USB ADB bağlantısını kurun ve Adım 5'teki özetle kaydedin.")),
                (_("2. Adım 3 (Otomatik Wi-Fi) ve Adım 4 (Tek Tuş ADB)"),
                 _("Adım 3'te Paron, KDE Connect eşleştirme isteğini telefonunuza otomatik gönderir (telefondan gelen bir istek varsa kendiliğinden onaylar) ve bağlantıyı 2 saniyede bir canlı algılar. Adım 4'te telefonun Kablosuz Hata Ayıklama eşleme kodunu girip tek tuş 'Eşle ve Bağlan' düğmesine basabilirsiniz; mDNS keşfi çalışmayan ağlarda Paron, KDE Connect üzerinden telefon IP'sini alıp dinamik ADB portunu otomatik keşfeder. İsterseniz 'ADB Olmadan İleri' düğmesiyle devam edip ADB'yi daha sonra bağlayabilirsiniz.")),
                (_("3. Misafir İzolasyonu ve USB + Wi-Fi Birleştirme"),
                 _("Ortak Wi-Fi ağında görülen yabancı telefonlar ana listenize otomatik eklenmez; yalnızca kendi cihazlarınızı onaylayarak 'Tanınan Cihazlar' listesine alırsınız. Aynı telefonu daha önce Wi-Fi ile eklediyseniz sonradan USB ile bağladığınızda ikinci kez yeni cihaz açmayın; sihirbazın 2. adımında mevcut cihazınızla kanalları birleştirin.")),
            ),
        ),
        HelpTopic(
            id="fdroid-kdeconnect",
            title=_("F-Droid KDE Connect Kurulumu (Wi-Fi Köprüsü)"),
            icon_name="network-wireless-symbolic",
            summary=_("Kablosuz dosya aktarımı, SFTP yedekleme, bildirim ve SMS köprüsü için telefon tarafında F-Droid KDE Connect kurun."),
            keywords=("f-droid", "fdroid", "kde connect", "kdeconnect", "sftp", "dosya sistemi erişimi", "wifi", "ip ekle", "izinler", "kablosuz", "otomatik onay"),
            sections=(
                (_("Neden Google Play Yerine F-Droid Sürümü?"),
                 _("Google Play politika kısıtlamaları nedeniyle Play Store'daki KDE Connect sürümü telefonun tüm depolama alanına SFTP erişimi veremeyebilir ve arka planda kısıtlanabilir. F-Droid sürümü tam dosya erişimi ve kararlı Wi-Fi yedekleme sunar.")),
                (_("Kurulum ve Gerekli İzinler"),
                 _("1) Telefonunuza f-droid.org üzerinden F-Droid uygulamasını kurun.\n"
                   "2) F-Droid içinden 'KDE Connect' aratıp yükleyin.\n"
                   "3) Uygulamada 'Dosya Sistemi Erişimi' (SFTP) eklentisini açın ve tüm depolama erişimi iznini verin.\n"
                   "4) Bildirim, SMS, Rehber ve Çağrı izinlerini onaylayarak Ana Ekran canlı köprüsünü etkinleştirin.")),
                (_("Cihaz Wi-Fi Listesinde Görünmüyorsa"),
                 _("Bilgisayar ve telefonun aynı Wi-Fi ağında olduğundan emin olun. Ev yönlendiricisinde 'AP/İstemci İzolasyonu' kapalı olmalıdır. Yine de görünmezse 'Yeni Cihaz Ekle' sihirbazının 2. adımındaki 'Wi-Fi IP ile Bul' kutusuna telefondaki IP adresini yazıp 'IP Ekle' düğmesine basın. Adım 3'te Paron eşleştirme isteğini otomatik gönderip onay durumunu 2 saniyede bir algılar.")),
            ),
        ),
        HelpTopic(
            id="adb-setup",
            title=_("USB & Kablosuz ADB (Geliştirici Seçenekleri)"),
            icon_name="utilities-terminal-symbolic",
            summary=_("Ekran yansıtma, sanal webcam ve yüksek hızlı yedekleme için USB zorunluluğu olmadan Kablosuz ADB (veya isteğe bağlı USB ADB) etkinleştirin."),
            keywords=("adb", "usb", "geliştirici seçenekleri", "derleme numarası", "hata ayıklama", "kablosuz adb", "eşle ve bağlan", "adb olmadan ileri", "mdns", "dinamik port", "adb bağla"),
            sections=(
                (_("Geliştirici Seçeneklerini Açma"),
                 _("Telefonda Ayarlar > Telefon Hakkında > Yazılım Bilgileri yolunu açın ve 'Derleme Numarası' (veya MIUI/HyperOS sürümü) üzerine 7 kez art arda dokunun. Ekran kilidiniz istendiğinde onaylayın.")),
                (_("Kablosuz ADB (Önerilen — Tek Tuş 'Eşle ve Bağlan')"),
                 _("USB kablosu kullanmadan ekran yansıtma, webcam ve hızlı yedekleme için telefonda 'Kablosuz Hata Ayıklama'yı açıp 'Eşleme koduyla cihaz eşle' ekranına dokunun. Sihirbazın 4. adımında gösterilen IP:Port ve 6 haneli kodu girip 'Eşle ve Bağlan' düğmesine basın. mDNS yayınlarının çalışmadığı ağlarda Paron, KDE Connect üzerinden telefon IP'sini ön-doldurur ve dinamik ADB bağlantı portunu otomatik keşfeder (gerekirse 'Gelişmiş: Bağlantı Portunu Elle Gir' bölümünü kullanabilirsiniz). İsterseniz 'ADB Olmadan İleri' ile devam edip daha sonra Yedekleme sekmesindeki 'ADB Bağla' kısayolundan da bağlayabilirsiniz.")),
                (_("İsteğe Bağlı USB Hata Ayıklama"),
                 _("Kablolu bağlantıyı tercih ederseniz Ayarlar > Geliştirici Seçenekleri menüsünden 'USB Hata Ayıklama' anahtarını açın. Telefonu USB kablosuyla Pardus'a bağladığınızda telefonda beliren RSA parmak izi penceresinde 'Bu bilgisayara her zaman izin ver' kutusunu işaretleyip 'İzin Ver' deyin.")),
            ),
        ),
        HelpTopic(
            id="backup-offload",
            title=_("Akıllı Yedekleme ve Güvenli Boşaltma"),
            icon_name="document-save-symbolic",
            summary=_("Fotoğraf, video, belge, APK, rehber ve SMS'lerinizi SHA-256 hash doğrulaması ve otomatik uzantı kurtarma ile güvenle yedekleyin ve yer açın."),
            keywords=("yedekleme", "önizleme", "boşaltma", "sha-256", "koruma", "otomatik", "apk", "rehber", "sms", "telefon düzeni", "klasör şablonu", "source_dir", "magic-byte", "uzantısız", "whatsapp", "telegram", "dosya sistemi erişimi", "adb bağla", "son başarılı yedekleme"),
            sections=(
                (_("Önizleme, Wi-Fi SFTP İzni ve 'ADB Bağla' Kısayolu"),
                 _("Sol listeden cihazınızı seçip 'Yedekleme' sekmesine geçin. Kablosuz Wi-Fi SFTP yedeklemesi için telefonunuzda F-Droid KDE Connect → 'Dosya Sistemi Erişimi' izninin açık olduğundan emin olun. Cihazda ADB bağlantısı eksikse özet kartında beliren 'ADB Bağla' kısayoluyla doğrudan kablosuz ADB bağlantısı kurabilirsiniz. 'Önizleme' düğmesi önce kopyalanacak yeni dosyaları, atlanacak mevcut kopyaları ve toplam boyutu hesaplar; hazır olduğunuzda 'Şimdi Yedekle' ile aktarımı başlatın.")),
                (_("Klasör Şablonları ('Telefon Düzeni') ve Uzantısız Dosya Kurtarma"),
                 _("Cihaz ayarlarından klasör şablonunu Kronolojik ({device}/{year}/{month}), Kategori + Tarih ya da telefondaki özgün klasör hiyerarşisini birebir koruyan 'Telefon Düzeni — Orijinal Klasörler ({device}/{source_dir})' önayarına göre seçebilirsiniz. Ayrıca WhatsApp veya Telegram gibi uygulamalardan gelen uzantısız dosyalar Paron tarafından otomatik magic-byte (dosya başlığı) analiziyle taranarak .jpg, .png, .mp4, .avif, .webp, .heic gibi gerçek uzantılarıyla kurtarılır.")),
                (_("Doğrulamalı Güvenli Boşaltma ve Son X Gün Koruması"),
                 _("Telefondan dosya silme varsayılan olarak kapalıdır. 'Güvenli Boşaltma'yı açtığınızda Paron yalnızca hedef diske eksiksiz aktarılan ve SHA-256 bütünlük doğrulaması %100 onaylanan dosyaları telefondan kaldırır. 'Son X gün içindekileri koru' ayarıyla yeni çekilen fotoğraf ve videolarınızı telefonda tutabilirsiniz.")),
                (_("Otomatik Yedekleme, APK, Rehber ve SMS"),
                 _("Cihaz ayarlarından 'Cihaz bağlandığında otomatik yedekle' veya periyodik zamanlama tanımlayabilirsiniz; tamamlanan her yedekleme Ana Ekran'daki Cihaz Durumu kartında 'Otomatik' veya 'Elle' etiketiyle görünür. Ayrıca yüklü uygulamaların APK yedeğini, Rehberi (.vcf) ve SMS mesajlarını da tek yedekleme görevine dahil edebilirsiniz.")),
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
            summary=_("Yerleşik scrcpy-server ile ek kurulum olmadan ekranınızı yansıtın, ekran kapalıyken kontrol edin veya telefon kamerasını webcam yapın."),
            keywords=("scrcpy", "scrcpy-server", "gstreamer", "ekran yansıtma", "ekran videosu", "gömülü", "webcam", "v4l2loopback", "v4l2loopback-dkms", "kamera", "harici pencere", "sistem bileşenleri"),
            sections=(
                (_("Gömülü Canlı Ekran (Ek scrcpy Kurulumu Gerektirmez)"),
                 _("Gömülü ekran yansıtma, Paron'un yerleşik scrcpy-server bileşeni ve GStreamer altyapısıyla çalışır; bu nedenle sistemde harici 'scrcpy' paketinin kurulu olması gerekmez. USB veya kablosuz ADB yetkili cihaz seçiliyken sağ üstteki ekran yansıtma düğmesine tıklayarak telefon ekranını doğrudan Paron penceresinin sağ sütununda (3. sütun) açıp fare/klavye ile yönetebilirsiniz.")),
                (_("Ekran Videosu, Ekranı Kapatma ve Performans"),
                 _("Harici 'scrcpy' paketi yalnızca 'Ekran Videosu' kaydı ve 'Webcam' modu için gereklidir (eksikse ilgili düğmeye tıkladığınızda kurulum komutu penceresi açılır). Telefonun fiziksel ekranını kapalı tutup yalnızca bilgisayardan görüntülemek için 'Ekranı Kapat' seçeneğini kullanabilirsiniz; çözünürlük ve bit hızı ayarları cihaz profilinden özelleştirilebilir.")),
                (_("Sanal Webcam (v4l2loopback-dkms)"),
                 _("Telefon kamerasını 'Paron Webcam' sanal kamera aygıtına yönlendirmek için `v4l2loopback-dkms` çekirdek modülü gerekir. Modül yüklü değilse doğrudan 'Webcam' butonuna tıkladığınızda açılan rehber penceresinden ya da 'Genel Tercihler → Sistem Bileşenleri' sekmesinden tek satırlık kurulum ve modprobe komutlarını kopyalayabilirsiniz. Ardından Firefox, Chrome/Meet, OBS Studio veya Zoom içinde kameranız olarak seçebilirsiniz.")),
            ),
        ),
        HelpTopic(
            id="live-bridge",
            title=_("Canlı Köprü: Bildirimler, SMS, Pano ve Dosya Paylaşımı"),
            icon_name="mail-send-symbolic",
            summary=_("Bildirimleri görün, SMS yanıtlayın, panoyu paylaşın ve sürükle-bırak ile anında dosya gönderin."),
            keywords=("canlı köprü", "ana ekran", "cihaz durumu", "son başarılı yedekleme", "son yedek", "otomatik", "elle", "bildirim", "sms", "pano", "sürükle bırak", "telefonumu bul", "pil"),
            sections=(
                (_("Ana Ekran Kartları, Son Yedekleme, Bildirim ve SMS"),
                 _("Cihazın 'Ana Ekran' sekmesindeki Cihaz Durumu kartında anlık pil yüzdesi, şarj durumu, depolama çubuğu ve kablosuz ağ/konum rozetleri yer alır. Kartın sağ alt köşesinde ise Son Başarılı Yedekleme tarihi ve modu ('Otomatik' veya 'Elle') gösterilir; üzerine gelindiğinde kopyalanan dosya sayısı, boyut ve kanal özetini görebilirsiniz. Alt bölümde canlı bildirimler ve SMS konuşma akışı yer alır.")),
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
            summary=_("Miras/özel ayar mantığını anlayın, Sistem Bileşenleri sekmesinden bağımlılıkları denetleyin ve bağlantı sorunlarını çözün."),
            keywords=("profil", "miras", "genel tercihler", "sistem bileşenleri", "adb", "scrcpy", "gstreamer", "v4l2loopback", "kde connect", "gio", "mtp", "tekrar kontrol et", "kurulum komutu", "tepsi", "sss", "sorun giderme", "bağlantı", "dil"),
            sections=(
                (_("Miras ve Cihaz Bazlı Özel Ayarlar"),
                 _("Sol üstteki 'Genel Tercihler' > 'Varsayılan Cihaz Şablonu' tüm cihazlar için temel kuralları belirler. Herhangi bir cihazın 'Cihaz Ayarları' sekmesinde değiştirdiğiniz ayarlar mavi kenar şeridi ve 'Özel' rozetiyle işaretlenir; diğer cihazları etkilemeden yalnızca o cihazda geçerli olur.")),
                (_("Sistem Bileşenleri Denetimi (Genel Tercihler)"),
                 _("'Genel Tercihler' > 'Sistem Bileşenleri' sekmesinde `adb`, `scrcpy`, `GStreamer`, `v4l2loopback`, `KDE Connect` ve `gio/MTP` durumlarını tek ekranda görebilirsiniz. Eksik veya pasif bileşenler için tek satırlık kopyalanabilir kurulum/etkinleştirme komutu sunulur; işlemi tamamladıktan sonra 'Tekrar Kontrol Et' düğmesiyle durumu anında doğrulayabilirsiniz.")),
                (_("Sistem Tepsisi ve Dil Ayarları"),
                 _("'Genel Tercihler' > 'Genel Uygulama' sekmesinden pencere kapatıldığında sistem tepsisinde çalışmaya devam etme davranışını, uygulama dilini (Türkçe/İngilizce) ve masaüstü/dosya yöneticisi entegrasyonunu yönetebilirsiniz.")),
                (_("Sık Sorulan Sorunlar ve Hızlı Çözümler"),
                 _("• Cihaz görünmüyor: Aynı Wi-Fi'da olduğunuzdan ve telefonda F-Droid KDE Connect'in açık olduğundan emin olun; gerekirse sihirbazın 2. adımında IP ile ekleyin.\n"
                   "• Kablosuz ADB bağlanamıyor: Adım 4'te 'Eşle ve Bağlan'ı veya Yedekleme sekmesindeki 'ADB Bağla' kısayolunu kullanın; USB kullanıyorsanız telefondaki 'USB Hata Ayıklamaya İzin Ver' onayını kabul edin.\n"
                   "• Yedekleme dosyaları göremiyor: Telefonda F-Droid KDE Connect → 'Dosya Sistemi Erişimi' izninin ve tüm depolama erişiminin açık olduğunu kontrol edin.\n"
                   "• Sanal Webcam veya Video çalışmıyor: 'Webcam' butonundaki rehberden ya da 'Genel Tercihler → Sistem Bileşenleri' sekmesinden `scrcpy` ve `v4l2loopback-dkms` komutlarını kopyalayıp çalıştırın, ardından 'Tekrar Kontrol Et'e basın ve tarayıcıyı yeniden başlatın.")),
            ),
        ),
    ]


__all__ = ["HelpTopic", "filter_help_topics", "fold_turkish", "get_help_topics"]

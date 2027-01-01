# Paron

**Paron**, **Pardus 25** ve **Debian tabanlı Linux dağıtımları** ile **Android** cihazlar arasında bütünleşik çalışma deneyimi sunmak amacıyla geliştirilmiş **bağımsız, açık kaynaklı** bir Telefon–Bilgisayar Köprüsü, Akıllı Yedekleme ve Çoklu-Cihaz Arşiv Yöneticisidir.

> **Bağımsızlık Notu:** Paron, Pardus 25 sistem görünümü (`GTK 3.0`) ile tam uyumlu olacak şekilde tasarlanmış bağımsız bir özgür yazılım projesidir; resmi bir Pardus / TÜBİTAK ürünü değildir.

---

## Temel Özellikler

- **Çoklu Cihaz Tanıma ve Güvenli Eşleştirme:** USB (`pyudev`) ve Wi-Fi üzerinden cihazları algılar; tek seferlik onay ile yalnızca güvenilen cihazları tanır, yabancı/misafir cihazları izole eder. Her cihaz için miras alınan veya geçersiz kılınabilen bağımsız profiller sunar.
- **Canlı Wi-Fi Köprüsü (`KDE Connect` / D-Bus):** Masaüstü bildirim senkronizasyonu, SMS okuma/gönderme, paylaşılan pano, hızlı dosya gönderimi, SFTP kablosuz dosya erişimi, pil/şarj telemetrisi ve çağrı/cihaz bulma araçları.
- **Akıllı Yedekleme ve Doğrulamalı Güvenli Boşaltma:** USB (`ADB`), kablosuz (`SFTP`) ve tak-çalıştır (`MTP / GIO`) aktarım kanallarını destekler. Yerleşik `SQLite (WAL)` hash defteri ile yinelenen aktarımları önler; isteğe bağlı güvenli boşaltma modunda aktarım ve hash bütünlüğü doğrulanmadan telefondan hiçbir dosya silinmez.
- **İki Kademeli Tekilleştirme ve Çevrimdışı Arşiv Gezgini:** `SHA-256` ile birebir kopyaları, `Pillow dHash` algısal hash motoruyla görsel olarak benzer fotoğrafları tespit eder. Eski dağınık yedek klasörlerini tekilleştirerek içe aktarır ve telefon bağlı değilken dahi arşiv gezgini üzerinden arama/inceleme imkânı verir.
- **Ekran Yansıtma, Sanal Webcam ve ADB Araçları:** `scrcpy` + `GStreamer (gtksink)` tabanlı gömülü veya harici düşük gecikmeli ekran yansıtma, `v4l2loopback` ile telefon kamerasını Linux uygulamalarında sanal webcam olarak kullanma, kablosuz ADB eşleştirme ile APK/SMS/rehber yedekleme yardımcıları.
- **Pardus 25 Native Arayüz ve Sistem Tepsisi:** `GTK 3.0` ile GNOME, KDE Plasma ve XFCE sistem temalarına doğal uyum; `StatusNotifierItem (SNI)` sistem tepsisi ve Türkçe/İngilizce (`gettext`) dil desteği.

---

## Kurulum

### 1. Pardus 25 `.deb` Paketi ile Kurulum

Hazır `.deb` paketini yerel bağımlılıklarıyla birlikte `apt` üzerinden kurabilirsiniz:

```bash
sudo apt install ./paron_0.1.1-1_all.deb
```

### 2. Kaynak Koddan Çalıştırma

Pardus 25 / Debian 13 üzerinde gerekli sistem paketlerini kurun:

```bash
sudo apt update
sudo apt install \
  python3 python3-gi gir1.2-gtk-3.0 python3-pil python3-pyudev \
  kdeconnect adb scrcpy sshfs gvfs-backends gstreamer1.0-gtk3 v4l2loopback-dkms
```

Ardından projeyi doğrudan kaynak dizinden çalıştırabilirsiniz:

```bash
PYTHONPATH=src python3 -m paron
```

---

## Android Tarafı Notları (F-Droid KDE Connect & ADB)

- **F-Droid KDE Connect Önerisi:** Wi-Fi üzerinden kesintisiz SFTP dosya erişimi ve kablosuz yedekleme için telefonunuza Google Play sürümü yerine tüm dosya sistemi izinlerini kısıtsız sunabilen resmi **F-Droid KDE Connect** sürümünü kurmanız önerilir.
- **ADB ve Ekran Yansıtma:** Yüksek hızlı USB yedekleme, `scrcpy` ekran yansıtma, sanal webcam ve APK/SMS/rehber yedekleme araçlarını kullanmak için Android cihazınızda *Ayarlar → Telefon Hakkında → Yapım Numarası* (7 kez dokunun) üzerinden **Geliştirici Seçenekleri**'ni açıp **USB Hata Ayıklama**'yı etkinleştirin.
- **MTP Modu:** Geliştirici seçeneklerini açmadan yalnızca fotoğraf/belge aktarımı yapmak isterseniz cihazı USB ile bağlayıp **Dosya Aktarımı (MTP)** modunu seçmeniz yeterlidir.

---

## Testleri Çalıştırma

Paron'un birim ve entegrasyon testleri Python standart kütüphanesi `unittest` ile yazılmıştır ve gerçek Android cihazı ya da X11/Wayland ekran sunucusu gerektirmeden çalışır:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

---

## Lisans ve İletişim

- **Lisans:** [GNU Genel Kamu Lisansı v3.0 veya sonrası (`GPL-3.0-or-later`)](https://www.gnu.org/licenses/gpl-3.0.html)
- **Geliştirici:** Muammer Fatih Özer — <mfatihozer@gmail.com>

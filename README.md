<p align="center">
  <img src="assets/paron-logo.svg" alt="Paron Logo" width="96" />
</p>

<h1 align="center">Paron</h1>

<p align="center">
  <strong>Pardus 25 &amp; Debian Linux için Bütünleşik Android Köprüsü, Akıllı Yedekleme ve Çoklu-Cihaz Arşiv Yöneticisi</strong><br />
  <em>Integrated Android Bridge, Smart Backup &amp; Multi-Device Archive Manager for Pardus 25 &amp; Debian Linux</em>
</p>

<p align="center">
  <a href="#türkçe">🇹🇷 Türkçe</a> &nbsp;·&nbsp; <a href="#english">🇬🇧 English</a>
</p>

---

<a id="türkçe"></a>
## 🇹🇷 Türkçe

**Paron**, **Pardus 25** ve **Debian tabanlı Linux dağıtımları** ile **Android** cihazlar arasında bütünleşik çalışma deneyimi sunmak amacıyla geliştirilmiş **bağımsız, açık kaynaklı** bir Telefon–Bilgisayar Köprüsü, Akıllı Yedekleme ve Çoklu-Cihaz Arşiv Yöneticisidir.

> **Bağımsızlık Notu:** Paron, Pardus 25 sistem görünümü (`GTK 3.0`) ile tam uyumlu olacak şekilde tasarlanmış bağımsız bir özgür yazılım projesidir; resmi bir Pardus / TÜBİTAK ürünü değildir.

### Ekran Görüntüleri

| Ana Ekran | Yedekleme |
| :---: | :---: |
| ![Paron Ana Ekran](assets/screenshots/ana-ekran.png) | ![Paron Yedekleme](assets/screenshots/yedekleme.png) |

| Cihaz Ayarları |
| :---: |
| ![Paron Cihaz Ayarları](assets/screenshots/cihaz-ayarlari.png) |

### Temel Özellikler

- **Çoklu Cihaz Tanıma ve Güvenli Eşleştirme:** USB (`pyudev`) ve Wi-Fi üzerinden cihazları algılar; tek seferlik onay ile yalnızca güvenilen cihazları tanır, yabancı/misafir cihazları izole eder. Her cihaz için miras alınan veya geçersiz kılınabilen bağımsız profiller sunar.
- **Canlı Wi-Fi Köprüsü (`KDE Connect` / D-Bus):** Masaüstü bildirim senkronizasyonu, SMS okuma/gönderme, paylaşılan pano, hızlı dosya gönderimi, SFTP kablosuz dosya erişimi, pil/şarj telemetrisi ve çağrı/cihaz bulma araçları.
- **Akıllı Yedekleme ve Doğrulamalı Güvenli Boşaltma:** USB (`ADB`), kablosuz (`SFTP`) ve tak-çalıştır (`MTP / GIO`) aktarım kanallarını destekler. Yerleşik `SQLite (WAL)` hash defteri ile yinelenen aktarımları önler; isteğe bağlı güvenli boşaltma modunda aktarım ve hash bütünlüğü doğrulanmadan telefondan hiçbir dosya silinmez.
- **İki Kademeli Tekilleştirme ve Çevrimdışı Arşiv Gezgini:** `SHA-256` ile birebir kopyaları, `Pillow dHash` algısal hash motoruyla görsel olarak benzer fotoğrafları tespit eder. Eski dağınık yedek klasörlerini tekilleştirerek içe aktarır ve telefon bağlı değilken dahi arşiv gezgini üzerinden arama/inceleme imkânı verir.
- **Ekran Yansıtma, Sanal Webcam ve ADB Araçları:** `scrcpy` + `GStreamer (gtksink)` tabanlı gömülü veya harici düşük gecikmeli ekran yansıtma, `v4l2loopback` ile telefon kamerasını Linux uygulamalarında sanal webcam olarak kullanma, kablosuz ADB eşleştirme ile APK/SMS/rehber yedekleme yardımcıları.
- **Pardus 25 Native Arayüz ve Sistem Tepsisi:** `GTK 3.0` ile GNOME, KDE Plasma ve XFCE sistem temalarına doğal uyum; `StatusNotifierItem (SNI)` sistem tepsisi ve Türkçe/İngilizce (`gettext`) dil desteği.

### Kurulum

#### 1. Pardus 25 `.deb` Paketi ile Kurulum

Hazır `.deb` paketini yerel bağımlılıklarıyla birlikte `apt` üzerinden kurabilirsiniz:

```bash
sudo apt install ./paron_0.1.1-1_all.deb
```

#### 2. Kaynak Koddan Çalıştırma

Pardus 25 / Debian 13 üzerinde gerekli sistem paketlerini kurun:

```bash
sudo apt update
sudo apt install \
  python3 python3-gi gir1.2-gtk-3.0 python3-pil python3-pyudev \
  kdeconnect adb gvfs-backends gstreamer1.0-gtk3 gstreamer1.0-plugins-bad \
  gstreamer1.0-libav scrcpy v4l2loopback-dkms
```

Ardından projeyi doğrudan kaynak dizinden çalıştırabilirsiniz:

```bash
PYTHONPATH=src python3 -m paron
```

### Android Tarafı Notları (F-Droid KDE Connect & ADB)

- **F-Droid KDE Connect Önerisi:** Wi-Fi üzerinden kesintisiz SFTP dosya erişimi ve kablosuz yedekleme için telefonunuza Google Play sürümü yerine tüm dosya sistemi izinlerini kısıtsız sunabilen resmi **F-Droid KDE Connect** sürümünü kurmanız önerilir.
- **ADB ve Ekran Yansıtma:** Yüksek hızlı USB/kablosuz yedekleme, `scrcpy` ekran yansıtma, sanal webcam ve APK/SMS/rehber yedekleme araçlarını kullanmak için Android cihazınızda *Ayarlar → Telefon Hakkında → Yapım Numarası* (7 kez dokunun) üzerinden **Geliştirici Seçenekleri**'ni açıp **USB / Kablosuz Hata Ayıklama**'yı etkinleştirin.
- **MTP Modu:** Geliştirici seçeneklerini açmadan yalnızca fotoğraf/belge aktarımı yapmak isterseniz cihazı USB ile bağlayıp **Dosya Aktarımı (MTP)** modunu seçmeniz yeterlidir.

### Testleri Çalıştırma

Paron'un birim ve entegrasyon testleri Python standart kütüphanesi `unittest` ile yazılmıştır ve gerçek Android cihazı ya da X11/Wayland ekran sunucusu gerektirmeden çalışır:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

### Lisans ve İletişim

- **Lisans:** [GNU Genel Kamu Lisansı v3.0 veya sonrası (`GPL-3.0-or-later`)](https://www.gnu.org/licenses/gpl-3.0.html)
- **Geliştirici:** Muammer Fatih Özer — <mfatihozer@gmail.com>

---

<a id="english"></a>
## 🇬🇧 English

**Paron** is an **independent, open-source** Phone-to-PC Bridge, Smart Backup Engine, and Multi-Device Archive Manager designed to deliver a seamless, native desktop experience between **Pardus 25 / Debian-based Linux distributions** and **Android** devices.

> **Independence Note:** Paron is an independent free-software project crafted to match the native Pardus 25 (`GTK 3.0`) visual language; it is not an official Pardus / TÜBİTAK product.

### Screenshots

| Home Screen | Smart Backup |
| :---: | :---: |
| ![Paron Home Screen](assets/screenshots/ana-ekran.png) | ![Paron Smart Backup](assets/screenshots/yedekleme.png) |

| Device Settings & Profile |
| :---: |
| ![Paron Device Settings](assets/screenshots/cihaz-ayarlari.png) |

### Key Features

- **Multi-Device Discovery & Safe Pairing:** Automatically detects USB (`pyudev`) and Wi-Fi devices; isolates unknown/guest devices until explicitly approved via one-time pairing. Supports inherited or per-device overridden profiles.
- **Live Wi-Fi Bridge (`KDE Connect` / D-Bus):** Desktop notification sync & inline reply, SMS reading/sending, shared clipboard, drag-and-drop file sharing, wireless SFTP browsing, battery/charging telemetry, and ring/find-my-phone tools.
- **Smart Backup & Verified Safe Offload:** Supports USB (`ADB`), wireless (`SFTP`), and plug-and-play (`MTP / GIO`) transports. A built-in `SQLite (WAL)` SHA-256 hash ledger prevents duplicate transfers; optional safe offload never deletes any file from the phone until transfer and hash integrity are 100% verified.
- **Two-Stage Deduplication & Offline Archive Browser:** Finds exact byte-identical duplicates via `SHA-256` and visually similar photos via `Pillow dHash`. Imports and deduplicates legacy backup folders and lets you browse, search, and mirror archives even when no phone is connected.
- **Embedded Screen Mirroring, Virtual Webcam & ADB Tools:** Low-latency embedded or standalone mirroring via `scrcpy` + `GStreamer (gtksink)`, virtual Linux webcam support via `v4l2loopback`, wireless ADB pairing, plus APK, SMS, and contacts backup helpers.
- **Native Pardus 25 UI & System Tray:** Built with `GTK 3.0` to inherit GNOME, KDE Plasma, and XFCE system themes natively; includes a `StatusNotifierItem (SNI)` tray icon and full Turkish/English (`gettext`) localization.

### Installation

#### 1. Install via Pardus 25 `.deb` Package

Install the prebuilt `.deb` package along with its system dependencies using `apt`:

```bash
sudo apt install ./paron_0.1.1-1_all.deb
```

#### 2. Run from Source

Install the required system packages on Pardus 25 / Debian 13:

```bash
sudo apt update
sudo apt install \
  python3 python3-gi gir1.2-gtk-3.0 python3-pil python3-pyudev \
  kdeconnect adb gvfs-backends gstreamer1.0-gtk3 gstreamer1.0-plugins-bad \
  gstreamer1.0-libav scrcpy v4l2loopback-dkms
```

Then launch Paron directly from the source directory:

```bash
PYTHONPATH=src python3 -m paron
```

### Android Notes (F-Droid KDE Connect & ADB)

- **F-Droid KDE Connect Recommended:** For unrestricted Wi-Fi SFTP filesystem access and wireless backups, installing the official **F-Droid build of KDE Connect** is recommended over the Google Play edition.
- **ADB & Screen Mirroring:** For high-speed USB/wireless backups, `scrcpy` screen mirroring, virtual webcam, and APK/SMS/contacts helpers, enable **Developer Options** on Android (*Settings → About Phone → tap Build Number 7 times*) and turn on **USB / Wireless Debugging**.
- **MTP Mode:** If you prefer not to enable Developer Options and only need photo/document transfers, connect via USB and select **File Transfer (MTP)**.

### Running Tests

Paron's unit and integration test suite uses Python's standard `unittest` framework and runs headless without requiring a physical Android device or X11/Wayland display:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

### License & Contact

- **License:** [GNU General Public License v3.0 or later (`GPL-3.0-or-later`)](https://www.gnu.org/licenses/gpl-3.0.html)
- **Author:** Muammer Fatih Özer — <mfatihozer@gmail.com>

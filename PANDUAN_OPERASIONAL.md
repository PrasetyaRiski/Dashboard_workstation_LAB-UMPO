# Panduan Operasional JupyterHub dan Web Admin

**Laboratorium Artificial Intelligence dan Riset Komputasi**
Program Studi Teknik Informatika — Fakultas Teknik
Universitas Muhammadiyah Ponorogo (UMPO)

---

| Informasi | Keterangan |
|---|---|
| **Judul Dokumen** | Panduan Operasional JupyterHub dan Web Admin |
| **Versi** | 1.0 |
| **Edisi** | November 2026 |
| **Sasaran Pembaca** | Asisten Laboratorium, Super Admin, dan Dosen Pengelola |
| **Ruang Lingkup** | Operasional harian melalui antarmuka Web Admin dan JupyterHub |
| **Portal JupyterHub** | `http://76.76.76.188:8090` |
| **Portal Web Admin** | `http://76.76.76.188:8888` |

> **Batasan dokumen.** Panduan ini hanya membahas tindakan operasional yang tersedia melalui antarmuka web. Perintah SSH, `systemd`, proses deployment, konfigurasi cgroup, serta pemulihan di tingkat sistem operasi berada di luar cakupan dokumen ini. Apabila layanan tidak merespons atau memerlukan penanganan tingkat server, eskalasikan kepada pengelola infrastruktur.

---

## Daftar Isi

1. [Informasi Dokumen dan Ruang Lingkup](#1-informasi-dokumen-dan-ruang-kup)
2. [Gambaran Sistem dan Peran](#2-gambaran-sistem-dan-peran)
3. [Akses dan Login](#3-akses-dan-login)
4. [Operasional Web Admin](#4-operasional-web-admin)
5. [Operasional JupyterHub](#5-operasional-jupyterhub)
6. [Prosedur Rutin](#6-prosedur-rutin)
7. [Troubleshooting](#7-troubleshooting)
8. [Keamanan dan Etika Operasional](#8-keamanan-dan-etika-operasional)
9. [Lampiran](#9-lampiran)

## Daftar Gambar

- **Diagram 1.** Alur layanan JupyterHub dan Web Admin
- **Gambar 1.** Halaman login Web Admin
- **Gambar 2.** Halaman login JupyterHub
- **Gambar 3.** Ringkasan Sistem pada Mode 60
- **Gambar 4.** Manajemen Pengguna
- **Gambar 5.** File Explorer
- **Gambar 6.** Log Audit
- **Gambar 7.** Antarmuka JupyterLab dan Launcher
- **Gambar 8.** Modal Gemini API Key

*Tangkapan layar diambil langsung dari antarmuka operasional. NIM, nama pengguna, dan API key telah disamarkan; variasi tema terang atau gelap mengikuti tampilan sistem saat pengambilan gambar.*

---

## 1. Informasi Dokumen dan Ruang Lingkup

### 1.1 Tujuan

Dokumen ini disusun sebagai acuan operasional bagi Asisten Laboratorium dan Super Admin dalam mengelola layanan komputasi harian laboratorium, mulai dari memantau beban server, mengatur kapasitas kelas, memberikan akses GPU, mengelola akun pengguna, mencadangkan basis data, hingga menangani kendala akses di tingkat antarmuka.

### 1.2 Ruang Lingkup

Cakupan panduan ini meliputi pengelolaan **Web Admin** pada port `8888`, penggunaan **JupyterHub** dan **JupyterLab** pada port `8090`, prosedur pemeliharaan rutin, penanganan gangguan antarmuka, serta ketentuan keamanan operasional.

Sebaliknya, dokumen ini tidak membahas administrasi server melalui SSH, pengelolaan layanan `systemd`, deployment maupun rollback aplikasi, pengaturan cgroup dan driver NVIDIA, serta konfigurasi basis data secara langsung. Seluruh kredensial dalam dokumen ini ditulis dalam bentuk contoh atau placeholder tanpa menyertakan PIN, kata sandi, ataupun token asli.

### 1.3 Audiens dan Prasyarat

| Peran | Prasyarat |
|---|---|
| **Super Admin** | Username master dan PIN Master yang valid |
| **Aslab / Operator** | Akun SIMTIK dengan role `aslab` atau `admin` |
| **Dosen Pengelola** | Menerima laporan operasional dari Aslab atau Super Admin |

Untuk mengakses kedua portal, operator dan pengguna memerlukan peramban modern versi terbaru (Chrome, Edge, atau Firefox), koneksi ke jaringan laboratorium, serta akun yang berstatus aktif.

### 1.4 Konvensi Penulisan

Sepanjang dokumen ini, label tombol, tab, atau elemen antarmuka ditulis dengan **huruf tebal**. Urutan navigasi menu ditulis menggunakan tanda panah, misalnya `Menu → Submenu`. Kotak catatan digunakan untuk menyoroti batasan kebijakan maupun peringatan penting sebelum suatu tindakan dijalankan, sedangkan istilah teknis dirangkum pada bagian Glosarium.

### 1.5 Pemeliharaan Dokumen

Dokumen ini perlu diperbarui setiap kali terjadi perubahan fitur, batas kuota, atau kebijakan operasional laboratorium. Setiap pembaruan dicatat dengan menaikkan nomor versi pada tabel identitas dokumen serta menambahkan ringkasan perubahan di bagian Riwayat Versi.

---

## 2. Gambaran Sistem dan Peran

### 2.1 Dua Portal Layanan

Layanan komputasi laboratorium beroperasi melalui dua portal web yang saling terhubung:

1. **JupyterHub (`:8090`)** berfungsi sebagai ruang kerja mahasiswa dan peneliti untuk menjalankan notebook Python, terminal interaktif, dan pelatihan model.
2. **Web Admin (`:8888`)** berfungsi sebagai konsol pemantauan telemetri klaster sekaligus pengelolaan akun, kuota, GPU Boost, berkas pengguna, catatan audit, dan cadangan basis data.

```mermaid
flowchart LR
    U["Pengguna / Operator<br/>Peramban"] --> J["JupyterHub :8090"]
    U --> D["Web Admin :8888"]
    J --> L1["Level 1<br/>GPU 0 · 20 core · 60 GB"]
    J --> L2["Level 2<br/>CPU-only · Mode 30/60"]
    L2 -. "GPU Boost" .-> B["GPU 1<br/>4.800 MB VRAM"]
    D --> DB[("Database<br/>lab_users.db")]
    D --> BK[("Snapshot<br/>Backup")]
```

### 2.2 Tingkatan Layanan

| Tingkatan | Akun | GPU | CPU / RAM | Slot |
|---|---|---|---|---|
| **Level 1 — Prioritas Riset** | `labriset`, mahasiswa yang di-boost L1 | GPU 0 dedicated | 20 core / 60 GB | 1 |
| **Level 2 — Baseline** | Mahasiswa praktikum | CPU-only | Mode 30: 2 core / 3,0 GB<br>Mode 60: 1 core / 1,5 GB | 30 / 60 |
| **GPU Boost Level 2** | Mahasiswa Level 2 terpilih | Tambahan GPU 1 | Tidak berubah | 3 |

Secara default, seluruh mahasiswa praktikum pada **Level 2** berjalan dalam mode **CPU-only** tanpa akses kartu grafis. Akses menuju **GPU 1** hanya diberikan secara selektif oleh Aslab atau Admin melalui fitur GPU Boost, sedangkan **Level 1** selalu diprioritaskan dengan slot tersendiri sehingga tidak mengurangi kuota praktikum. Pembatasan sumber daya pada tiap tingkatan ditegakkan di tingkat kernel Linux (cgroup) agar beban kerja seorang pengguna tidak mengganggu stabilitas server.

### 2.3 Peran Pengguna

| Peran | Kewenangan Utama |
|---|---|
| **Super Admin** | Seluruh fitur: mode, boost, tambah/hapus user, backup/restore, ganti PIN |
| **Aslab / Operator** | Monitoring, GPU Boost, pembersihan cache, penghentian sesi, file explorer, audit |
| **Mahasiswa** | Login JupyterHub, menjalankan notebook, mengakses dataset bersama |

> **Catatan:** Sesi yang dibuka oleh Admin, Aslab, maupun mahasiswa Level 1 tidak dihitung dalam kuota slot praktikum Level 2. Pada dashboard, aktivitas tersebut ditampilkan terpisah sebagai sesi bypass.

---

## 3. Akses dan Login

### 3.1 Login Web Admin

1. Buka alamat `http://76.76.76.188:8888` pada peramban.
2. Pilih metode masuk sesuai peran Anda: tab **Akun SIMTIK (SSO)** untuk Aslab atau Admin menggunakan NIM dan password SIMTIK, atau tab **Root / Master Admin** untuk Super Admin menggunakan username master dan PIN Master.
3. Masukkan kredensial, lalu klik **Masuk ke Konsol Dashboard**.
4. Setelah berhasil masuk, bilah atas akan menampilkan badge peran (**Super Admin** atau **Operator**), tombol **Ganti PIN**, dan tombol keluar sesi.

![Halaman login Web Admin](docs/images/panduan/01-login-web-admin.png)

*Gambar 1. Halaman login Web Admin dengan pilihan Akun SIMTIK dan Root/Master Admin.*

Perlu diperhatikan bahwa username master default adalah `Admin` (kecuali diubah di konfigurasi server), dan PIN Master wajib dijaga kerahasiaannya serta diganti berkala melalui menu **Ganti PIN**. Demi keamanan, sistem membatasi login setelah 5 kali kegagalan dalam 5 menit per alamat IP serta 10 kali kegagalan dalam 15 menit per akun. Akun SIMTIK hanya diizinkan masuk apabila memiliki role `aslab` atau `admin`, dan akun yang dinonaktifkan tetap ditolak meskipun kredensialnya valid.

### 3.2 Login JupyterHub

1. Buka alamat `http://76.76.76.188:8090` pada peramban.
2. Isi kolom **Username** dan **Password** — mahasiswa menggunakan NIM dan password SIMTIK, sedangkan akun sistem lab (`labriset`, `training1`–`training10`, dan akun pengelola) menggunakan kredensial Linux masing-masing.
3. Klik **Sign In** dan tunggu hingga ruang kerja JupyterLab selesai dimuat.

![Halaman login JupyterHub](docs/images/panduan/02-login-jupyterhub.png)

*Gambar 2. Halaman login JupyterHub.*

Akses ke JupyterHub dibatasi khusus untuk mahasiswa Program Studi Teknik Informatika. Setiap akun hanya diperbolehkan aktif pada satu perangkat secara bersamaan; upaya masuk dari perangkat kedua akan ditolak dengan kode **HTTP 403**, begitu pula akun yang sedang diblokir oleh Admin. Apabila kapasitas praktikum Level 2 telah penuh, login baru ditolak dengan pesan **HTTP 429**, sedangkan kondisi memori server yang berada di bawah ambang aman akan menolak sesi baru sementara dengan pesan **HTTP 503**.

---

## 4. Operasional Web Admin

### 4.1 Ringkasan Sistem dan Telemetri

Tab **Ringkasan Sistem** menyajikan kondisi klaster komputasi secara langsung melalui kartu-kartu informasi berikut:

| Kartu | Isi |
|---|---|
| **Profil Lab** | Mode aktif (30/60), batas CPU/RAM, status GPU Boost |
| **Slot Praktikum** | Jumlah sesi Level 2 terpakai dari kuota mode aktif |
| **Slot Prioritas GPU 0** | Pemakaian slot Level 1 (0/1) |
| **GPU Boost Pool** | Slot GPU Boost terpakai (0/3); terkunci di Mode 60 |
| **Aktivitas Sesi** | Jumlah pengguna aktif dan sesi bypass |
| **Beban Host** | CPU load dan RAM host |
| **Penyimpanan NVMe** | Kapasitas seluruh host, bukan hanya folder workspace |
| **Akselerator GPU** | Total VRAM terpakai dan proses AI berjalan |
| **Database & Backup** | Snapshot terakhir, jadwal otomatis, tombol Cadangkan/Pulihkan |

![Ringkasan Sistem pada Mode 60](docs/images/panduan/03-dashboard-ringkasan.png)

*Gambar 3. Ringkasan Sistem saat Mode 60 aktif, termasuk slot, NVMe, GPU, dan backup.*

Pada bilah status bawah, badge **LIVE** menandakan aliran telemetri WebSocket berjalan normal, sedangkan **TERTUNDA** berarti dashboard sementara beralih ke polling HTTP setiap 10 detik. Angka pada kartu **Slot Praktikum** semata-mata menghitung mahasiswa Level 2 agar mudah dipantau terpisah dari sesi Admin, Aslab, maupun Level 1. Apabila kelas hampir penuh oleh sesi yang sudah tidak dipakai, tombol **Bebaskan Slot Idle** dapat digunakan untuk menghentikan sesi Level 2 yang menganggur (±15 menit tanpa aktivitas komputasi maupun notebook) tanpa mengganggu sesi yang masih sibuk.

### 4.2 Mengubah Mode Operasional (30/60)

1. Pada kartu **Profil Lab**, pilih tombol **Mode 30** atau **Mode 60**.
2. Tinjau ringkasan perubahan yang muncul pada jendela konfirmasi, meliputi kuota slot, batas CPU dan RAM per sesi, status GPU Boost, serta gambaran beban kerja yang mampu maupun tidak mampu dijalankan.
3. Klik tombol konfirmasi untuk menerapkan mode tujuan.

| Aspek | Mode 30 (`boost30`) | Mode 60 (`cpu60`) |
|---|---|---|
| **Slot Level 2** | 30 | 60 |
| **CPU / RAM** | 2 core / 3,0 GB | 1 core / 1,5 GB |
| **GPU Boost** | Aktif, maksimal 3 slot | Dikunci; boost baru ditolak |
| **Boost berjalan** | Tetap berlaku | Tetap berlaku sampai kedaluwarsa |
| **Peruntukan tipikal** | Kelas yang membutuhkan GPU atau beban menengah | Dua kelas paralel dengan beban ringan |

Informasi pada dialog konfirmasi menggambarkan kapabilitas perangkat keras, bukan pembatasan jenis mata kuliah. Apabila saat berpindah ke Mode 30 jumlah sesi aktif ternyata melebihi 30, sesi yang sedang berjalan tidak akan dimatikan; sistem hanya menolak permintaan sesi baru hingga jumlah pengguna aktif turun di bawah batas. Perpindahan mode juga tidak mengubah jatah Level 1, dan pada Mode 60 tombol GPU Boost dikunci sambil tetap menghormati sesi boost yang terlanjur aktif sampai masa berlakunya berakhir atau dicabut manual.

### 4.3 GPU Boost Level 2 (GPU 1)

Fitur GPU Boost memberikan akses sementara ke **GPU 1** bagi mahasiswa Level 2 tanpa mengubah batas CPU maupun RAM mereka. Fitur ini hanya aktif apabila lab berada pada **Mode 30**, mahasiswa target berstatus Level 2 (bukan Level 1), dan slot GPU Boost masih tersedia dari kuota maksimal 3 pengguna.

Untuk mengaktifkan GPU Boost:

1. Buka menu **Manajemen Pengguna**, lalu cari mahasiswa berdasarkan NIM atau nama.
2. Klik tombol **GPU** pada kolom aksi di baris mahasiswa tersebut.
3. Pilih durasi akses (**1, 2, 4, 8, 12 jam**, atau **∞ Unlimited**), isi alasan pemberian izin (misalnya *"Praktikum Deep Learning sesi 3"*), lalu klik **Konfirmasi GPU Boost**.

Setelah dikonfirmasi, mahasiswa mendapat akses GPU 1 dengan batas VRAM **4.800 MB**, sementara kuota CPU dan RAM tetap mengikuti profil kelas. Sesi notebook mahasiswa akan dihentikan agar alokasi GPU baru diterapkan saat pengguna masuk kembali ke JupyterHub. Sisa durasi tampil sebagai hitung mundur di tabel pengguna dan terekam di **Log Audit** dengan aksi `GPU_BOOST`.

Untuk mencabut izin lebih awal, klik tombol **Cabut GPU** pada baris pengguna yang bersangkutan dan lakukan konfirmasi; sesi pengguna akan dihentikan sehingga kembali ke mode CPU-only.

> **Catatan:** GPU Boost tidak dirancang untuk menggantikan Level 1. Untuk pelatihan model berskala besar yang memerlukan memori hingga 60 GB dan GPU 0 dedicated, gunakan **Prioritas Level 1**.

### 4.4 Prioritas Level 1 (GPU 0)

Prioritas Level 1 hanya dapat diberikan apabila slot Level 1 (kapasitas tunggal: 1 pengguna) sedang kosong. Jika slot sudah terisi, tombol **L1** otomatis tidak aktif hingga pengguna sebelumnya selesai atau masa boost-nya berakhir.

1. Buka **Manajemen Pengguna** dan temukan baris mahasiswa yang akan dinaikkan tingkatnya.
2. Klik tombol **L1**, pilih durasi (**1, 2, 4, 8, atau 12 jam**), tulis alasan singkat, lalu klik **Konfirmasi Boost**.

Pengguna akan memperoleh akses **GPU 0 dedicated**, RAM hingga **60 GB**, dan alokasi **20 core** CPU. Sebagaimana GPU Boost, sesi aktif pengguna akan di-restart sehingga pengguna perlu login ulang agar konfigurasi cgroup Level 1 aktif. Untuk menurunkan kembali ke Level 2 sebelum waktunya habis, klik **Cabut L1**.

### 4.5 Manajemen Pengguna

![Manajemen Pengguna](docs/images/panduan/04-manajemen-pengguna.png)

*Gambar 4. Halaman Manajemen Pengguna dengan ringkasan akun, filter, dan tombol Tambah Pengguna.*

#### 4.5.1 Filter dan Pencarian

Halaman ini menyediakan tab penyaring **Semua**, **Mahasiswa**, **Dosen & Riset**, dan **Over Quota**, disertai kotak pencarian berdasarkan NIM, nama, atau alamat IP sesi. Operator juga dapat menekan **Sinkronisasi SIMTIK** untuk memuat ulang status akun dan kapasitas disk terbaru, atau **Export CSV** untuk mengunduh rekap daftar pengguna.

#### 4.5.2 Menambah Pengguna (Super Admin)

1. Klik tombol **+ Tambah Pengguna**.
2. Lengkapi rincian akun pada formulir yang muncul:

   | Kolom | Keterangan |
   |---|---|
   | **NIM Mahasiswa / Username** | 3–32 karakter; diawali huruf/angka; boleh berisi `_`, `-`, `.` |
   | **Nama Lengkap** | Nama yang tampil di dashboard |
   | **Role** | Mahasiswa, Aslab, atau Super Admin |
   | **Jalur Prioritas Riset** | Opsional; Level 1 dengan durasi 7/14/30/90 hari |
   | **Password Linux Lokal** | Opsional; untuk akun non-SIMTIK |
   | **Buat akun Linux OS** | Membuat home 0700, grup `video,render`, dan symlink `dataset_shared` |

3. Klik **Simpan Pengguna** untuk menyelesaikan pendaftaran.

NIM atau username yang sudah ada di basis data akan ditolak sistem. Untuk NIM berbentuk angka murni, akun Linux otomatis dipetakan menjadi `m<NIM>`, sedangkan username non-angka dibuat persis sesuai masukan. Password tidak boleh memuat karakter baris baru, dan hanya **Super Admin** yang memiliki wewenang menambah akun baru.

#### 4.5.3 Mengubah Nama

Klik ikon pensil pada baris pengguna, perbarui nama tampilan, lalu klik **Simpan Nama**. Perubahan akan langsung tercermin pada tabel dashboard maupun berkas ekspor rekap.

#### 4.5.4 Mengubah Role

Pilih peran baru (`mahasiswa`, `aslab`, atau `admin`) melalui dropdown pada kolom **Role / Hak Akses**. Perubahan role langsung menentukan apakah akun tersebut diizinkan masuk ke konsol Web Admin.

#### 4.5.5 Reset Password Linux

Tombol reset password hanya berlaku untuk **akun sistem atau pelatihan** (`training1`–`training10`), bukan akun mahasiswa SIMTIK yang kata sandinya dikelola terpusat oleh portal SIMTIK. Password baru minimal terdiri atas 4 karakter dan tidak boleh mengandung karakter baris baru maupun titik dua (`:`).

#### 4.5.6 Aktif / Nonaktif

Tombol status aktif memungkinkan admin menangguhkan akses login dashboard maupun JupyterHub secara sementara tanpa menghapus data maupun berkas pengguna dari sistem.

#### 4.5.7 Menghapus Pengguna

Klik ikon hapus pada baris pengguna dan berikan konfirmasi. Sistem akan menghapus catatan akun dari database serta menghentikan proses OS yang sedang berjalan. Direktori home Linux dan berkas di dalamnya **tidak** ikut terhapus otomatis. Aksi penghapusan tercatat di Log Audit dan tidak dapat dibatalkan.

### 4.6 Membersihkan Cache Disk

Apabila ruang disk akun mahasiswa mendekati atau melampaui batas kuota, operator dapat membersihkan cache melalui baris pengguna terkait dengan menekan ikon **Bersihkan Cache Disk** lalu mengonfirmasinya. Tindakan ini menghapus cache PIP (`~/.cache/pip`), folder checkpoint notebook (`.ipynb_checkpoints`), cache Torch serta HuggingFace, dan berkas sementara di `~/.tmp` yang berusia lebih dari 1 hari.

Notebook, skrip program, dataset, serta bobot model yang disimpan di direktori kerja tetap aman dan tidak disentuh, meskipun bobot model yang hanya tersimpan di folder cache perlu diunduh ulang bila dibutuhkan lagi. Aktivitas pembersihan dicatat di Log Audit sebagai `CLEAR_CACHE`.

### 4.7 Menghentikan Sesi

Untuk memutus notebook yang menggantung, mengalami kebocoran memori, terjebak *infinite loop*, atau masih terkunci di perangkat lama, klik ikon **Kill Sesi OS Aktif** pada baris pengguna dan konfirmasi. Sistem menghentikan seluruh proses pengguna beserta sesi login-nya, sementara proses kritis sistem operasi tetap terlindungi dan tidak dapat dihentikan lewat menu ini.

### 4.8 File Explorer

![File Explorer](docs/images/panduan/05-file-explorer.png)

*Gambar 5. File Explorer dengan daftar akun pengguna dan pintasan dataset_shared. Panel kanan menampilkan isi direktori setelah akun dipilih.*

Melalui **File Explorer**, operator dan admin dapat menelusuri isi direktori `/home/<pengguna>` serta `/home/dataset_shared`. Tindakan yang didukung meliputi unggah berkas dari komputer operator, unduh berkas mahasiswa, pembuatan folder baru, ubah nama melalui ikon pensil, penghapusan berkas/folder, penyalinan berkas ke `dataset_shared`, serta operasi clipboard **Copy**, **Cut**, dan **Paste** antar direktori.

> **Perhatian:** Operasi penghapusan dan pengubahan nama berlaku langsung dan permanen. Pastikan jalur direktori target sudah sesuai sebelum mengonfirmasi tindakan.

### 4.9 Log Audit

![Log Audit](docs/images/panduan/06-log-audit.png)

*Gambar 6. Log Audit dengan filter aksi dan pencarian.*

Menu **Log Audit** merekam seluruh tindakan administratif di laboratorium, mencakup perubahan mode lab, pemberian maupun pencabutan boost, pembersihan cache, penghentian sesi, reset password, pengelolaan akun, hingga proses backup dan restore database.

Untuk menelusuri riwayat aktivitas:

1. Pilih kategori filter (**Semua**, **Mode Lab**, **Boost**, **Kill Proses**, **Reset PW**, **Akun**, atau **Over Quota**).
2. Gunakan kolom pencarian untuk menyaring nama aksi, akun pelaksana, atau target, lalu klik **Segarkan** bila ingin memuat catatan terbaru.

> **Catatan:** Log Audit merupakan rekam jejak akuntabilitas operasional. Jangan menghapus atau memodifikasi tabel audit di luar prosedur resmi.

### 4.10 Backup dan Restore Database

#### 4.10.1 Membuat Backup

Backup otomatis berjalan setiap hari pada pukul **02.00 WIB** dengan masa simpan **14 hari** (minimal **5 snapshot** terbaru tetap dipertahankan). Jika ingin membuat cadangan manual sebelum melakukan perubahan besar, klik tombol **Cadangkan** pada kartu **Database & Backup** hingga muncul notifikasi sukses dan entri baru tercatat di Log Audit.

#### 4.10.2 Memulihkan Database

1. Klik tombol **Pulihkan** pada kartu **Database & Backup**.
2. Pilih berkas snapshot yang akan dipulihkan, masukkan **PIN Master**, lalu konfirmasi.

Sebelum menimpa basis data aktif, sistem terlebih dahulu memeriksa integritas snapshot dan membuat cadangan pengaman otomatis (`pre_restore_backup_*`), kemudian memulihkan data serta mencatat kejadian tersebut di Log Audit.

> **Perhatian:** Proses pemulihan menimpa kondisi database saat ini. Pastikan snapshot yang dipilih tepat; apabila antarmuka web tidak dapat diakses, eskalasikan pemulihan kepada pengelola server.

---

## 5. Operasional JupyterHub

### 5.1 Login dan Single-Device Lock

Prosedur login mengikuti langkah pada bagian 3.2. Tabel berikut merangkum kode penolakan yang paling sering ditemui mahasiswa beserta langkah penanganannya oleh operator:

| Pesan | Arti | Tindakan |
|---|---|---|
| **HTTP 403 — aktif di perangkat lain** | Sesi lama masih berjalan | Logout dari perangkat lama, atau hentikan sesi melalui Web Admin |
| **HTTP 403 — akun dinonaktifkan** | Akun diblokir Admin | Aktifkan kembali melalui Manajemen Pengguna |
| **HTTP 403 — bukan prodi TI** | NIM bukan Teknik Informatika | Tolak dengan sopan; arahkan ke pengelola prodi |
| **HTTP 429 — kapasitas penuh** | Kuota Level 2 tercapai | Tunggu, atau pertimbangkan Mode 60 |
| **HTTP 503 — memori tidak cukup** | Guard memori aktif | Tunggu hingga beban turun |

### 5.2 Antarmuka JupyterLab

![Antarmuka JupyterLab dan Launcher](docs/images/panduan/07-jupyterlab-launcher.png)

*Gambar 7. Antarmuka JupyterLab, Launcher, dan status bar resource.*

Ruang kerja JupyterLab terbagi menjadi beberapa area utama: **File Browser** di sisi kiri yang menampilkan folder pribadi dan pintasan `dataset_shared`, panel **Launcher** untuk membuka Notebook Python 3, Console, Terminal, maupun berkas teks/Markdown, serta **Menu bar** di bagian atas. Di bilah status bawah terdapat indikator penggunaan CPU, RAM, GPU, dan Disk beserta tombol **Monitor** yang membuka modal **Workstation Resource Monitor**. Modal tersebut juga menampilkan panduan beban kerja sesuai mode lab yang sedang aktif dan pintasan pengaturan Gemini API Key.

### 5.3 Batas Resource per Mode

| Mode | Slot | CPU | RAM | GPU |
|---|---|---|---|---|
| **Mode 30** | 30 | 2 core | 3,0 GB | CPU-only; GPU 1 hanya via Boost |
| **Mode 60** | 60 | 1 core | 1,5 GB | CPU-only; Boost dikunci |

Penggunaan dataset berukuran besar atau nilai `batch_size` yang tinggi lebih cepat memicu kondisi **OOM** (Out of Memory), khususnya pada Mode 60 dengan batas RAM 1,5 GB. Mahasiswa disarankan menurunkan `batch_size`, memakai generator atau data loader bertahap, serta menutup kernel yang tidak digunakan. Apabila konsumsi memori melewati batas, kernel akan dihentikan otomatis oleh cgroup.

### 5.4 Dataset Bersama

Direktori master `/home/dataset_shared` ditautkan ke setiap akun melalui symlink `~/dataset_shared`. Bagi mahasiswa, folder ini bersifat **read-only** agar keutuhan dataset praktikum terjaga. Penambahan dataset baru dilakukan oleh operator melalui menu **File Explorer → Salin ke dataset_shared** atau unggahan langsung ke folder bersama.

### 5.5 Idle Culler dan Logout

Untuk mencegah pemborosan memori dan VRAM akibat sesi yang ditinggalkan menyala, sistem menerapkan dua lapisan penghentian otomatis: kernel yang menganggur dihentikan setelah ±15 menit tanpa aktivitas, sedangkan server notebook berhenti otomatis setelah ±30 menit idle. Berkas yang telah disimpan di disk tetap aman.

Mahasiswa perlu keluar secara resmi melalui **File → Log Out** setelah selesai bekerja. Sekadar menutup tab peramban tidak melepaskan kunci sesi sehingga login berikutnya berisiko tertahan oleh pesan "aktif di perangkat lain".

### 5.6 Menangani Sesi Bermasalah

1. Arahkan pengguna memilih **Kernel → Restart Kernel and Clear All Outputs** dari menu JupyterLab.
2. Jika notebook tetap tidak merespons, hentikan sesi melalui **Manajemen Pengguna → Kill Sesi OS Aktif** di Web Admin dan minta pengguna login ulang.
3. Apabila gangguan berulang, periksa Log Audit serta grafik beban GPU dan RAM pada Ringkasan Sistem.

### 5.7 Gemini API Key

![Modal Gemini API Key](docs/images/panduan/08-jupyterlab-gemini-key.png)

*Gambar 8. Modal Gemini API Key pada JupyterLab. Nilai key disamarkan pada dokumen ini.*

Integrasi Gemini di JupyterLab memakai API key pribadi masing-masing mahasiswa yang dapat disimpan, diuji, maupun dihapus melalui modal pengaturan. Key disimpan di server dengan izin berkas `0600` (hanya dapat dibaca oleh pemilik akun) dan tidak pernah disisipkan ke dalam file notebook. Modal ini juga menampilkan ringkasan **Penggunaan Token Hari Ini**; demi keamanan kuota, pengguna dilarang membagikan API key kepada pengguna lain.

---

## 6. Prosedur Rutin

### 6.1 Checklist Harian

| No | Pemeriksaan | Lokasi | Kriteria |
|---|---|---|---|
| 1 | Status koneksi telemetri | Ringkasan | Badge LIVE |
| 2 | Slot praktikum | Ringkasan | Tidak penuh atau sesuai jadwal |
| 3 | GPU 0 dan GPU 1 | Ringkasan | Suhu, VRAM, dan proses normal |
| 4 | Penyimpanan NVMe | Ringkasan | Sisa ruang memadai |
| 5 | Snapshot terakhir | Database & Backup | Ada snapshot hari ini |
| 6 | Anomali audit | Log Audit | Tidak ada aksi mencurigakan |

### 6.2 Checklist Mingguan

| No | Pemeriksaan | Tindakan |
|---|---|---|
| 1 | Pengguna over quota | Bersihkan cache atau minta pengguna merapikan berkas |
| 2 | Boost kedaluwarsa | Pastikan tidak ada boost menggantung |
| 3 | Akun nonaktif | Tinjau dan aktifkan jika sudah selesai |
| 4 | Sesi bypass | Pastikan hanya Admin/Aslab/Level 1 |
| 5 | Log audit | Tinjau aksi boost, kill, dan restore |

### 6.3 Checklist Bulanan

| No | Pemeriksaan | Tindakan |
|---|---|---|
| 1 | Kesesuaian mode | Evaluasi Mode 30 vs 60 berdasarkan jadwal praktikum |
| 2 | Retensi backup | Pastikan snapshot lama terhapus sesuai kebijakan |
| 3 | Daftar pengguna | Bersihkan akun duplikat atau tidak terpakai |
| 4 | PIN Master | Ganti melalui **Ganti PIN** |
| 5 | Dokumentasi | Perbarui panduan jika ada perubahan fitur |

---

## 7. Troubleshooting

| Gejala | Kemungkinan Penyebab | Tindakan di UI | Eskalasi |
|---|---|---|---|
| Login Jupyter ditolak 403 | Sesi aktif di perangkat lain | Logout dari perangkat lama; jika tidak bisa, **Kill Sesi** di Web Admin | Jika sesi tidak muncul di dashboard |
| Login Jupyter ditolak 429 | Kuota Level 2 penuh | Tunggu; pertimbangkan Mode 60 | Jika kapasitas terus penuh |
| Login Jupyter ditolak 503 | Memori server rendah | Tunggu hingga beban turun | Jika berlangsung lama |
| Kernel died / OOM | Batch size atau dataset terlalu besar | Restart kernel; turunkan batch size | Jika terjadi berulang pada banyak pengguna |
| Notebook hilang setelah idle | Server di-cull otomatis | Buka ulang JupyterHub; berkas tersimpan | Jika berkas benar-benar hilang |
| Tombol GPU tidak aktif | Mode 60, slot penuh, atau user Level 1 | Cek mode dan slot; cabut boost lain | Jika status tidak konsisten |
| GPU Boost tidak berefek | Sesi lama belum restart | Minta pengguna login ulang | Jika GPU 1 tidak terdeteksi |
| Tambah pengguna gagal | NIM duplikat atau format salah | Perbaiki format (3–32, diawali huruf/angka) | Jika database menolak |
| Reset password gagal | Akun bukan akun sistem/training | Gunakan reset melalui SIMTIK untuk mahasiswa | Jika akun sistem tetap gagal |
| Restore gagal | PIN salah atau snapshot rusak | Ulangi dengan PIN benar; pilih snapshot lain | Jika semua snapshot gagal |
| Badge TERTUNDA | WebSocket terputus | Tunggu polling 10 detik; refresh | Jika data tidak berubah |
| Disk over quota | Cache atau berkas besar | **Bersihkan Cache Disk**; hapus berkas via File Explorer | Jika kapasitas host penuh |
| Login admin gagal | Username/PIN salah atau rate limit | Pastikan username master sesuai konfigurasi (default `Admin`); tunggu 5–15 menit | Jika PIN hilang |
| Dashboard kosong | Gangguan koneksi atau layanan | Refresh peramban | Jika layanan tidak aktif |

---

## 8. Keamanan dan Etika Operasional

1. **Kerahasiaan kredensial:** PIN Master hanya boleh diketahui oleh Super Admin dan wajib diganti secara berkala maupun setiap kali terjadi pergantian pengelola.
2. **Keamanan sesi pada perangkat bersama:** Selalu lakukan logout setelah selesai menggunakan Web Admin agar sesi administratif tidak disalahgunakan.
3. **Prinsip hak akses minimum:** Berikan role `aslab` hanya kepada asisten yang bertugas dan batasi role `admin` untuk pengelola utama.
4. **Larangan berbagi akun:** Kebijakan satu akun untuk satu perangkat diterapkan guna mencegah perjokian praktikum serta kerusakan berkas notebook akibat penulisan bersamaan.
5. **Privasi dan penyamaran data:** Berkas dan data mahasiswa hanya diakses seperlunya untuk dukungan teknis; saat mengambil tangkapan layar atau menyusun laporan, samarkan NIM, nama, API key, dan token.
6. **Pelaporan insiden dan penggunaan wajar:** Catat setiap kejanggalan dengan merujuk pada Log Audit. Fasilitas komputasi laboratorium hanya diperuntukkan bagi kegiatan praktikum, riset, dan publikasi resmi; aktivitas seperti penambangan kripto atau pembebanan tidak sah akan dikenai pemblokiran akun.

---

## 9. Lampiran

### 9.1 Peta Menu Dashboard

| Menu | Fungsi Utama |
|---|---|
| **Ringkasan Sistem** | Telemetri host, GPU, slot, mode, dan backup |
| **Manajemen Pengguna** | Daftar akun, role, boost, cache, sesi, tambah/hapus |
| **File Explorer** | Jelajah, unggah, unduh, rename, hapus, salin ke dataset_shared |
| **Log Audit** | Riwayat aksi administratif dan keamanan |

### 9.2 Arti Badge dan Status

| Badge / Status | Arti |
|---|---|
| **LIVE** | Data telemetri mengalir melalui WebSocket |
| **TERTUNDA** | WebSocket terputus; data diperbarui melalui polling |
| **Online / Offline** | Status sesi pengguna |
| **Level 1 (Priority)** | Akses GPU 0, 20 core, 60 GB |
| **Level 2 (CPU only)** | Baseline CPU-only sesuai mode |
| **Level 2 + GPU Boost** | Level 2 dengan tambahan GPU 1 |
| **Normal** | Kuota disk dalam batas aman |
| **Over Quota** | Kuota disk terlampaui |
| **Aktif** | Layanan atau sesi berjalan normal |

### 9.3 Glosarium

| Istilah | Penjelasan |
|---|---|
| **SIMTIK** | Portal akademik UMPO yang menjadi sumber autentikasi mahasiswa |
| **SSO** | Single Sign-On; login memakai kredensial SIMTIK |
| **Level 1** | Tingkatan prioritas riset dengan GPU 0 dedicated |
| **Level 2** | Tingkatan baseline CPU-only untuk praktikum |
| **GPU Boost** | Izin sementara akses GPU 1 untuk mahasiswa Level 2 |
| **cgroup** | Mekanisme kernel Linux untuk membatasi CPU, RAM, dan resource |
| **VRAM** | Memori pada kartu grafis |
| **OOM** | Out of Memory; proses dihentikan karena kehabisan memori |
| **Idle Culler** | Mekanisme penghentian sesi yang tidak aktif |
| **Single-Device Lock** | Kebijakan satu akun hanya aktif pada satu perangkat |
| **WAL** | Write-Ahead Logging; mode jurnal SQLite untuk backup aman |
| **Hot Backup** | Backup saat layanan tetap berjalan |

### 9.4 Riwayat Versi

| Versi | Tanggal | Perubahan |
|---|---|---|
| 1.0 | November 2026 | Versi awal panduan operasional JupyterHub dan Web Admin |

---

*Dokumen ini menjadi acuan operasional Laboratorium AI dan Riset Komputasi, Program Studi Teknik Informatika, Fakultas Teknik, Universitas Muhammadiyah Ponorogo.*

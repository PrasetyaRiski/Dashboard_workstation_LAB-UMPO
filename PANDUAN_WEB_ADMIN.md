# Panduan Operasional Web Admin

**Laboratorium Artificial Intelligence dan Riset Komputasi**
Program Studi Teknik Informatika — Fakultas Teknik
Universitas Muhammadiyah Ponorogo (UMPO)

---

| Informasi | Keterangan |
|---|---|
| **Judul Dokumen** | Panduan Operasional Web Admin |
| **Versi** | 1.0 |
| **Edisi** | November 2026 |
| **Sasaran Pembaca** | Asisten Laboratorium, Super Admin, dan Dosen Pengelola |
| **Ruang Lingkup** | Operasional harian konsol manajemen dan monitoring Web Admin |
| **Portal Web Admin** | `http://76.76.76.188:8888` |
| **Portal Terkait** | JupyterHub (`http://76.76.76.188:8090`, dibahas pada modul terpisah) |

> **Batasan dokumen.** Panduan ini hanya membahas tindakan administratif dan pemantauan yang tersedia melalui antarmuka Web Admin. Perintah SSH, layanan `systemd`, proses deployment, konfigurasi cgroup, serta pemulihan di tingkat sistem operasi berada di luar cakupan dokumen ini. Apabila layanan tidak merespons atau memerlukan penanganan tingkat server, eskalasikan kepada pengelola infrastruktur.

---

## Daftar Isi

1. [Informasi Dokumen dan Ruang Lingkup](#1-informasi-dokumen-dan-ruang-kup)
2. [Gambaran Sistem dan Peran](#2-gambaran-sistem-dan-peran)
3. [Akses dan Login Web Admin](#3-akses-dan-login-web-admin)
4. [Monitoring dan Pengaturan Mode Lab](#4-monitoring-dan-pengaturan-mode-lab)
5. [Manajemen Pengguna, Berkas, Audit, dan Backup](#5-manajemen-pengguna-berkas-audit-dan-backup)
6. [Prosedur Rutin Operator](#6-prosedur-rutin-operator)
7. [Troubleshooting Web Admin](#7-troubleshooting-web-admin)
8. [Keamanan dan Etika Operator](#8-keamanan-dan-etika-operator)
9. [Lampiran](#9-lampiran)

## Daftar Gambar

- **Diagram 1.** Alur layanan JupyterHub dan Web Admin
- **Gambar 1.** Halaman login Web Admin dengan pilihan Akun SIMTIK dan Root/Master Admin
- **Gambar 2.** Ringkasan Sistem saat Mode 60 aktif, termasuk slot, NVMe, GPU, dan backup
- **Gambar 3.** Halaman Manajemen Pengguna dengan ringkasan akun, filter, dan tombol Tambah Pengguna
- **Gambar 4.** File Explorer dengan daftar akun pengguna dan pintasan dataset_shared
- **Gambar 5.** Log Audit dengan filter aksi dan pencarian

*Tangkapan layar diambil langsung dari antarmuka operasional. NIM, nama pengguna, dan data sensitif telah disamarkan; variasi tema terang atau gelap mengikuti tampilan sistem saat pengambilan gambar.*

---

## 1. Informasi Dokumen dan Ruang Lingkup

### 1.1 Tujuan

Modul ini menjadi acuan operasional bagi Asisten Laboratorium dan Super Admin dalam mengelola klaster komputasi laboratorium melalui konsol Web Admin: memantau telemetri perangkat keras, mengatur mode kapasitas kelas, memberikan izin GPU, mengelola akun dan berkas pengguna, memeriksa catatan audit, serta melakukan pencadangan dan pemulihan basis data.

### 1.2 Ruang Lingkup

Cakupan modul ini meliputi seluruh fitur konsol **Web Admin** pada port `8888`, prosedur pemeriksaan rutin operator, penanganan gangguan tingkat antarmuka admin, serta etika pengelolaan akses. Panduan penggunaan ruang kerja notebook bagi mahasiswa dan peneliti disajikan terpisah pada modul *Panduan Operasional JupyterHub dan JupyterLab*.

Dokumen ini tidak membahas administrasi server melalui SSH, konfigurasi layanan `systemd`, deployment maupun rollback aplikasi, pengaturan cgroup dan driver NVIDIA, serta penyuntingan basis data di tingkat sistem operasi. Seluruh kredensial ditulis sebagai placeholder tanpa menyertakan PIN, kata sandi, atau token asli.

### 1.3 Audiens dan Prasyarat

| Peran | Prasyarat |
|---|---|
| **Super Admin** | Username master dan PIN Master yang valid |
| **Aslab / Operator** | Akun SIMTIK dengan role `aslab` atau `admin` |
| **Dosen Pengelola** | Menerima laporan operasional dari Aslab atau Super Admin |

Untuk mengakses konsol Web Admin, operator memerlukan peramban modern versi terbaru (Chrome, Edge, atau Firefox), koneksi ke jaringan laboratorium, serta akun atau PIN yang berstatus aktif.

### 1.4 Konvensi Penulisan

Sepanjang modul ini, label tombol, tab, atau elemen antarmuka ditulis dengan **huruf tebal**. Urutan navigasi menu ditulis menggunakan tanda panah, misalnya `Menu → Submenu`. Kotak catatan menyoroti batasan kebijakan maupun peringatan sebelum tindakan sensitif dijalankan, sedangkan daftar istilah dirangkum pada bagian Glosarium.

### 1.5 Pemeliharaan Dokumen

Dokumen ini perlu diperbarui setiap kali ada perubahan fitur Web Admin, kebijakan kuota, atau alur administrasi. Setiap revisi dicatat dengan menaikkan nomor versi pada tabel identitas dokumen dan menambahkan ringkasan perubahan di bagian Riwayat Versi.

---

## 2. Gambaran Sistem dan Peran

### 2.1 Peran Web Admin dalam Ekosistem Lab

**Web Admin (`:8888`)** berfungsi sebagai pusat kendali dan pemantauan telemetri klaster laboratorium. Melalui antarmuka ini, operator memantau kondisi host, mengatur batas kuota praktikum yang diterapkan pada portal **JupyterHub (`:8090`)**, mencatat seluruh intervensi pada basis data `lab_users.db`, serta mengelola snapshot cadangan.

```mermaid
flowchart LR
    U["Operator / Admin<br/>Peramban"] --> D["Web Admin :8888"]
    D --> DB[("Database<br/>lab_users.db")]
    D --> BK[("Snapshot<br/>Backup")]
    D -. "Atur Mode & Boost" .-> JH["JupyterHub :8090"]
```

### 2.2 Tingkatan Layanan yang Dikelola

| Tingkatan | Akun | GPU | CPU / RAM | Slot |
|---|---|---|---|---|
| **Level 1 — Prioritas Riset** | `labriset`, mahasiswa yang di-boost L1 | GPU 0 dedicated | 20 core / 60 GB | 1 |
| **Level 2 — Baseline** | Mahasiswa praktikum | CPU-only | Mode 30: 2 core / 3,0 GB<br>Mode 60: 1 core / 1,5 GB | 30 / 60 |
| **GPU Boost Level 2** | Mahasiswa Level 2 terpilih | Tambahan GPU 1 | Tidak berubah | 3 |

Secara default, mahasiswa praktikum pada **Level 2** berjalan dalam mode **CPU-only**. Akses ke **GPU 1** hanya diberikan sementara oleh Aslab atau Admin melalui GPU Boost, sedangkan **Level 1** memakai slot tersendiri pada **GPU 0** sehingga tidak mengurangi kuota kelas. Pembatasan sumber daya diterapkan di tingkat kernel Linux (cgroup) melalui unit slice terpisah.

### 2.3 Matriks Kewenangan Operator

| Peran | Kewenangan di Web Admin |
|---|---|
| **Super Admin** | Seluruh fitur: ubah mode, GPU Boost, Prioritas L1, tambah/hapus user, ubah role, aktif/nonaktif akun, reset password akun sistem, File Explorer, Log Audit, backup/restore, ganti PIN |
| **Aslab / Operator** | Monitoring telemetri, ubah mode lab, GPU Boost, Prioritas L1, bersihkan cache, kill sesi OS, File Explorer, Log Audit, dan pemicuan backup |
| **Mahasiswa** | Tidak memiliki akses login ke konsol administratif (hanya melihat ringkasan publik bila dibuka tanpa login) |

> **Catatan:** Sesi yang dibuka oleh Admin, Aslab, maupun mahasiswa Level 1 tidak dihitung dalam kuota slot praktikum Level 2. Pada Ringkasan Sistem, sesi tersebut ditampilkan terpisah sebagai sesi bypass.

---

## 3. Akses dan Login Web Admin

### 3.1 Prosedur Login

1. Buka alamat `http://76.76.76.188:8888` pada peramban.
2. Pilih metode masuk sesuai peran Anda: tab **Akun SIMTIK (SSO)** untuk Aslab atau Admin menggunakan NIM dan password SIMTIK, atau tab **Root / Master Admin** untuk Super Admin menggunakan username master dan PIN Master.
3. Masukkan kredensial, lalu klik **Masuk ke Konsol Dashboard**.
4. Setelah berhasil masuk, bilah atas menampilkan badge peran (**Super Admin** atau **Operator**), tombol **Ganti PIN** (khusus Super Admin), dan tombol keluar sesi.

![Halaman login Web Admin](docs/images/panduan/01-login-web-admin.png)

*Gambar 1. Halaman login Web Admin dengan pilihan Akun SIMTIK dan Root/Master Admin.*

### 3.2 Ketentuan Keamanan dan Pembatasan Login

Username master default adalah `Admin` (kecuali diubah di konfigurasi server), dan PIN Master wajib dijaga kerahasiaannya serta diganti secara berkala melalui menu **Ganti PIN**. Demi mencegah serangan tebakan kredensial, sistem membatasi akses setelah 5 kali kegagalan login dalam 5 menit per alamat IP serta 10 kali kegagalan dalam 15 menit per akun. Akun SIMTIK hanya dapat masuk apabila berstatus aktif dan memiliki role `aslab` atau `admin`.

---

## 4. Monitoring dan Pengaturan Mode Lab

### 4.1 Ringkasan Sistem dan Telemetri

Tab **Ringkasan Sistem** menyajikan kondisi klaster secara langsung melalui kartu-kartu informasi berikut:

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

*Gambar 2. Ringkasan Sistem saat Mode 60 aktif, termasuk slot, NVMe, GPU, dan backup.*

Pada bilah status bawah, badge **LIVE** menandakan aliran telemetri WebSocket 1 Hz berjalan normal, sedangkan **TERTUNDA** berarti dashboard sementara memakai polling HTTP setiap 10 detik. Angka pada kartu **Slot Praktikum** semata-mata menghitung mahasiswa Level 2. Saat kuota penuh oleh sesi yang menganggur, tombol **Bebaskan Slot Idle** menghentikan sesi Level 2 yang tidak memiliki aktivitas komputasi maupun aktivitas notebook selama ±15 menit tanpa memutus sesi yang sedang aktif bekerja.

### 4.2 Mengubah Mode Operasional (30/60)

1. Pada kartu **Profil Lab**, klik tombol **Mode 30** atau **Mode 60**.
2. Tinjau ringkasan perubahan pada dialog konfirmasi, meliputi kuota slot, batas CPU dan RAM, status GPU Boost, serta panduan kapabilitas beban kerja.
3. Klik tombol konfirmasi untuk menerapkan mode tujuan.

| Aspek | Mode 30 (`boost30`) | Mode 60 (`cpu60`) |
|---|---|---|
| **Slot Level 2** | 30 | 60 |
| **CPU / RAM** | 2 core / 3,0 GB | 1 core / 1,5 GB |
| **GPU Boost** | Aktif, maksimal 3 slot | Dikunci; boost baru ditolak |
| **Boost berjalan** | Tetap berlaku | Tetap berlaku sampai kedaluwarsa |
| **Peruntukan tipikal** | Kelas yang membutuhkan GPU atau beban menengah | Dua kelas paralel dengan beban ringan |

Jika perpindahan ke Mode 30 dilakukan saat jumlah sesi aktif melebihi 30, sesi yang sudah berjalan tidak akan dihentikan; sistem hanya menolak permintaan spawn baru sampai jumlah sesi turun di bawah batas. Perpindahan mode tidak mengubah jatah Level 1, dan pada Mode 60 tombol GPU Boost dikunci sambil tetap menghormati sesi boost yang telah aktif hingga masa berlakunya habis atau dicabut manual.

### 4.3 GPU Boost Level 2 (GPU 1)

Fitur GPU Boost memberikan akses sementara ke **GPU 1** bagi mahasiswa Level 2 tanpa mengubah batas CPU maupun RAM mereka. Fitur ini hanya tersedia ketika lab berada pada **Mode 30**, target pengguna berstatus Level 2 (bukan Level 1), dan slot GPU Boost masih tersedia dari kuota maksimal 3 pengguna.

Untuk mengaktifkan GPU Boost:

1. Buka **Manajemen Pengguna**, lalu cari mahasiswa berdasarkan NIM atau nama.
2. Klik tombol **GPU** pada kolom aksi di baris mahasiswa tersebut.
3. Pilih durasi akses (**1, 2, 4, 8, 12 jam**, atau **∞ Unlimited**), isi alasan pemberian izin (misalnya *"Praktikum Deep Learning sesi 3"*), lalu klik **Konfirmasi GPU Boost**.

Setelah dikonfirmasi, mahasiswa memperoleh akses GPU 1 dengan batas VRAM **4.800 MB**, sementara kuota CPU dan RAM tetap mengikuti profil kelas. Sesi notebook mahasiswa dihentikan otomatis agar alokasi GPU baru aktif saat pengguna masuk kembali ke JupyterHub. Sisa durasi tampil sebagai hitung mundur di tabel pengguna dan dicatat di **Log Audit** sebagai `GPU_BOOST`.

Untuk mencabut izin sebelum kedaluwarsa, klik tombol **Cabut GPU** pada baris pengguna terkait lalu konfirmasi; sesi dihentikan dan akun kembali ke mode CPU-only.

> **Catatan:** GPU Boost tidak dirancang menggantikan Level 1. Untuk pelatihan model berskala besar yang membutuhkan memori hingga 60 GB dan GPU 0 dedicated, gunakan **Prioritas Level 1**.

### 4.4 Prioritas Level 1 (GPU 0)

Prioritas Level 1 hanya dapat diberikan apabila slot Level 1 (kapasitas tunggal: 1 pengguna) sedang kosong. Jika slot telah terisi, tombol **L1** otomatis tidak aktif sampai sesi sebelumnya selesai atau kedaluwarsa.

1. Buka **Manajemen Pengguna** dan temukan baris mahasiswa yang akan dinaikkan tingkatnya.
2. Klik tombol **L1**, pilih durasi (**1, 2, 4, 8, atau 12 jam**), tulis alasan singkat, lalu klik **Konfirmasi Boost**.

Pengguna memperoleh akses **GPU 0 dedicated**, RAM hingga **60 GB**, dan alokasi **20 core** CPU. Sebagaimana GPU Boost, sesi aktif pengguna akan di-restart sehingga pengguna perlu login ulang agar konfigurasi cgroup Level 1 aktif. Untuk menurunkan kembali ke Level 2, klik **Cabut L1**.

---

## 5. Manajemen Pengguna, Berkas, Audit, dan Backup

### 5.1 Manajemen Pengguna

![Manajemen Pengguna](docs/images/panduan/04-manajemen-pengguna.png)

*Gambar 3. Halaman Manajemen Pengguna dengan ringkasan akun, filter, dan tombol Tambah Pengguna.*

#### 5.1.1 Filter, Pencarian, dan Ekspor

Halaman ini menyediakan tab penyaring **Semua**, **Mahasiswa**, **Dosen & Riset**, dan **Over Quota**, disertai kolom pencarian berdasarkan NIM, nama, atau IP sesi. Operator juga dapat menekan **Sinkronisasi SIMTIK** untuk memuat ulang data akun dan pemakaian disk terbaru, atau **Export CSV** untuk mengunduh rekap daftar pengguna.

#### 5.1.2 Menambah Pengguna (Super Admin)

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

3. Klik **Simpan Pengguna** untuk menyimpan data.

NIM atau username yang sudah terdaftar akan ditolak sistem. Untuk NIM angka murni, akun Linux otomatis dipetakan ke `m<NIM>`, sedangkan username non-angka dibuat sesuai masukan. Password tidak boleh mengandung baris baru, dan hanya **Super Admin** yang berwenang menambah akun.

#### 5.1.3 Mengubah Nama

Klik ikon pensil pada baris pengguna, perbarui nama tampilan, lalu klik **Simpan Nama**. Perubahan langsung terlihat di tabel dashboard dan berkas ekspor CSV.

#### 5.1.4 Mengubah Role (Super Admin)

Pilih peran baru (`mahasiswa`, `aslab`, atau `admin`) melalui dropdown pada kolom **Role / Hak Akses**. Perubahan role menentukan hak akses akun tersebut ke konsol Web Admin.

#### 5.1.5 Reset Password Linux (Super Admin)

Tombol reset password hanya berlaku untuk **akun sistem atau pelatihan** (`training1`–`training10`), bukan mahasiswa SIMTIK yang kata sandinya dikelola portal SIMTIK. Password baru minimal 4 karakter dan tidak boleh memuat baris baru ataupun karakter `:`.

#### 5.1.6 Aktif / Nonaktif Akun (Super Admin)

Toggle status aktif memungkinkan Super Admin memblokir akses login Web Admin dan JupyterHub sementara tanpa menghapus data akun maupun berkas kerja pengguna.

#### 5.1.7 Menghapus Pengguna (Super Admin)

Klik ikon hapus pada baris pengguna dan konfirmasi. Sistem menghapus catatan akun dari database serta menghentikan proses OS aktif milik pengguna tersebut. Akun Linux dan berkas di direktori home **tidak** dihapus otomatis. Tindakan tercatat di Log Audit dan tidak dapat dibatalkan.

### 5.2 Membersihkan Cache Disk

Apabila ruang disk mahasiswa mendekati atau melampaui batas kuota (10 GB untuk Level 2, 50 GB untuk Level 1), klik ikon **Bersihkan Cache Disk** pada baris pengguna dan konfirmasi. Tindakan ini menghapus cache PIP (`~/.cache/pip`), `.ipynb_checkpoints`, cache Torch serta HuggingFace, dan berkas di `~/.tmp` yang lebih tua dari 1 hari.

Notebook, skrip, dataset, dan bobot model di direktori kerja tetap aman, sedangkan model yang hanya tersimpan di folder cache perlu diunduh ulang bila diperlukan lagi. Aksi dicatat di Log Audit sebagai `CLEAR_CACHE`.

### 5.3 Menghentikan Sesi

Untuk memutus notebook yang menggantung, mengalami kebocoran memori, terjebak *infinite loop*, atau terkunci di perangkat lama, klik ikon **Kill Sesi OS Aktif** pada baris pengguna dan konfirmasi. Sistem menghentikan seluruh proses pengguna beserta sesi login-nya, sementara proses kritis sistem tetap terlindungi.

### 5.4 File Explorer

![File Explorer](docs/images/panduan/05-file-explorer.png)

*Gambar 4. File Explorer dengan daftar akun pengguna dan pintasan dataset_shared.*

Melalui **File Explorer**, operator dan admin dapat menelusuri direktori `/home/<pengguna>` serta `/home/dataset_shared`. Tindakan yang tersedia mencakup unggah berkas dari komputer operator, unduh berkas mahasiswa, pembuatan folder baru, ubah nama, penghapusan berkas/folder, penyalinan berkas ke `dataset_shared`, serta operasi clipboard **Copy**, **Cut**, dan **Paste** antar direktori.

> **Perhatian:** Operasi penghapusan dan pengubahan nama bersifat langsung dan permanen. Pastikan target direktori sudah benar sebelum mengonfirmasi tindakan.

### 5.5 Log Audit

![Log Audit](docs/images/panduan/06-log-audit.png)

*Gambar 5. Log Audit dengan filter aksi dan pencarian.*

Menu **Log Audit** merekam seluruh aktivitas administratif, meliputi perubahan mode lab, pemberian/pencabutan boost, pembersihan cache, penghentian sesi, reset password, pengelolaan akun, peringatan kuota, hingga backup dan restore database. Operator dapat menyaring riwayat melalui kategori (**Semua**, **Mode Lab**, **Boost**, **Kill Proses**, **Reset PW**, **Akun**, **Over Quota**), kolom pencarian, serta tombol **Segarkan**.

> **Catatan:** Log Audit merupakan bukti akuntabilitas operasional. Jangan menghapus atau memodifikasi tabel audit di luar prosedur resmi.

### 5.6 Backup dan Restore Database

#### 5.6.1 Membuat Backup

Backup otomatis berjalan setiap hari pukul **02.00 WIB** dengan retensi **14 hari** (minimal **5 snapshot** terbaru dipertahankan). Untuk membuat cadangan manual, klik tombol **Cadangkan** pada kartu **Database & Backup** hingga muncul notifikasi berhasil dan entri tercatat di Log Audit.

#### 5.6.2 Memulihkan Database (Super Admin)

1. Klik tombol **Pulihkan** pada kartu **Database & Backup**.
2. Pilih berkas snapshot tujuan, masukkan **PIN Master**, lalu konfirmasi.

Sistem memeriksa integritas snapshot, membuat cadangan pengaman `pre_restore_backup_*` sebelum menimpa database aktif, memulihkan data, dan mencatat hasilnya di Log Audit.

> **Perhatian:** Proses pemulihan menimpa kondisi database saat ini. Jika antarmuka web tidak dapat diakses, eskalasikan pemulihan kepada pengelola server.

---

## 6. Prosedur Rutin Operator

### 6.1 Checklist Harian

| No | Pemeriksaan | Lokasi | Kriteria |
|---|---|---|---|
| 1 | Status koneksi telemetri | Ringkasan Sistem | Badge LIVE |
| 2 | Slot praktikum | Ringkasan Sistem | Tidak penuh atau sesuai jadwal |
| 3 | GPU 0 dan GPU 1 | Ringkasan Sistem | Suhu, VRAM, dan proses normal |
| 4 | Penyimpanan NVMe | Ringkasan Sistem | Sisa ruang memadai |
| 5 | Snapshot terakhir | Database & Backup | Ada snapshot hari ini |
| 6 | Anomali audit | Log Audit | Tidak ada aksi mencurigakan |

### 6.2 Checklist Mingguan

| No | Pemeriksaan | Tindakan |
|---|---|---|
| 1 | Pengguna over quota | Bersihkan cache atau minta pengguna merapikan berkas |
| 2 | Boost kedaluwarsa | Pastikan tidak ada boost menggantung |
| 3 | Akun nonaktif | Tinjau dan aktifkan kembali bila masa skorsing selesai |
| 4 | Sesi bypass | Pastikan hanya Admin, Aslab, atau Level 1 |
| 5 | Log audit | Tinjau aksi boost, kill sesi, dan restore |

### 6.3 Checklist Bulanan

| No | Pemeriksaan | Tindakan |
|---|---|---|
| 1 | Kesesuaian mode | Evaluasi Mode 30 vs 60 berdasarkan jadwal praktikum |
| 2 | Retensi backup | Pastikan snapshot lama terhapus sesuai kebijakan |
| 3 | Daftar pengguna | Bersihkan akun duplikat atau tidak terpakai |
| 4 | PIN Master | Ganti secara berkala melalui **Ganti PIN** |
| 5 | Dokumentasi | Perbarui panduan jika ada perubahan fitur |

---

## 7. Troubleshooting Web Admin

| Gejala | Kemungkinan Penyebab | Tindakan di UI | Eskalasi |
|---|---|---|---|
| Tombol GPU tidak aktif | Mode 60, slot penuh, atau user Level 1 | Cek mode lab dan sisa slot; cabut boost lain bila perlu | Jika status UI tidak konsisten |
| GPU Boost tidak berefek | Sesi lama pengguna belum restart | Pastikan pengguna sudah login ulang ke JupyterHub | Jika GPU 1 tetap tidak terdeteksi |
| Mahasiswa terkunci 403 di Jupyter | Sesi lama masih berjalan | Jalankan **Kill Sesi OS Aktif** di Manajemen Pengguna | Jika sesi tidak terlihat di dashboard |
| Tambah pengguna gagal | NIM duplikat atau format salah | Perbaiki format (3–32 karakter, diawali huruf/angka) | Jika database menolak |
| Reset password gagal | Akun bukan akun sistem/training | Arahkan mahasiswa reset password lewat SIMTIK | Jika akun sistem tetap gagal |
| Restore gagal | PIN salah atau snapshot rusak | Ulangi dengan PIN benar atau pilih snapshot lain | Jika semua snapshot gagal |
| Badge TERTUNDA | WebSocket terputus | Tunggu polling 10 detik atau muat ulang halaman | Jika metrik tidak berubah |
| Disk over quota | Cache atau berkas dataset besar | Jalankan **Bersihkan Cache Disk** atau kelola via File Explorer | Jika kapasitas NVMe host penuh |
| Login admin gagal | Username/PIN salah atau rate limit | Pastikan username sesuai konfigurasi (default `Admin`); tunggu 5–15 menit | Jika PIN Master hilang |
| Dashboard kosong | Gangguan koneksi atau layanan | Muat ulang peramban | Jika layanan `:8888` tidak aktif |

---

## 8. Keamanan dan Etika Operator

1. **Kerahasiaan kredensial:** PIN Master hanya boleh diketahui oleh Super Admin dan wajib diganti berkala maupun saat terjadi pergantian pengelola.
2. **Keamanan sesi pada perangkat bersama:** Selalu lakukan logout setelah selesai menggunakan Web Admin agar sesi administratif tidak disalahgunakan.
3. **Prinsip hak akses minimum:** Berikan role `aslab` hanya kepada asisten yang bertugas dan batasi role `admin` untuk pengelola utama.
4. **Privasi dan penyamaran data:** Berkas mahasiswa melalui File Explorer hanya diakses seperlunya untuk dukungan teknis; saat menyusun laporan atau tangkapan layar, samarkan NIM, nama, dan token.
5. **Pelaporan insiden:** Catat waktu, akun target, dan gejala setiap gangguan dengan merujuk pada Log Audit sebagai bukti akuntabilitas.

---

## 9. Lampiran

### 9.1 Peta Menu Dashboard

| Menu | Fungsi Utama |
|---|---|
| **Ringkasan Sistem** | Telemetri host, GPU, slot, mode lab, dan backup/restore database |
| **Manajemen Pengguna** | Daftar akun, role, boost GPU/L1, bersihkan cache, kill sesi, tambah/hapus user |
| **File Explorer** | Jelajah, unggah, unduh, rename, hapus, salin berkas ke `dataset_shared` |
| **Log Audit** | Riwayat aksi administratif, peringatan kuota, dan keamanan |

### 9.2 Arti Badge dan Status

| Badge / Status | Arti |
|---|---|
| **LIVE** | Data telemetri mengalir real-time melalui WebSocket |
| **TERTUNDA** | WebSocket terputus; data diperbarui melalui polling HTTP |
| **Online / Offline** | Status sesi pengguna |
| **Level 1 (Priority)** | Akses GPU 0, 20 core, 60 GB |
| **Level 2 (CPU only)** | Baseline CPU-only sesuai mode lab |
| **Level 2 + GPU Boost** | Level 2 dengan tambahan GPU 1 (`4.800 MB` VRAM) |
| **Normal** | Kuota disk dalam batas aman |
| **Over Quota** | Kuota disk terlampaui |
| **Aktif** | Layanan atau sesi berjalan normal |

### 9.3 Glosarium

| Istilah | Penjelasan |
|---|---|
| **SIMTIK** | Portal akademik UMPO yang menjadi sumber autentikasi operator & mahasiswa |
| **SSO** | Single Sign-On; login memakai kredensial SIMTIK |
| **Level 1** | Tingkatan prioritas riset dengan GPU 0 dedicated |
| **Level 2** | Tingkatan baseline CPU-only untuk praktikum |
| **GPU Boost** | Izin sementara akses GPU 1 untuk mahasiswa Level 2 |
| **cgroup** | Mekanisme kernel Linux untuk membatasi CPU, RAM, dan perangkat |
| **VRAM** | Memori pada kartu grafis |
| **WAL** | Write-Ahead Logging; mode jurnal SQLite untuk hot backup aman |
| **Hot Backup** | Pencadangan database saat layanan tetap berjalan |

### 9.4 Riwayat Versi

| Versi | Tanggal | Perubahan |
|---|---|---|
| 1.0 | November 2026 | Modul terpisah khusus Panduan Operasional Web Admin |

---

*Dokumen ini menjadi acuan operasional Laboratorium AI dan Riset Komputasi, Program Studi Teknik Informatika, Fakultas Teknik, Universitas Muhammadiyah Ponorogo.*

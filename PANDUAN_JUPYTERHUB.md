# Panduan Operasional JupyterHub dan JupyterLab

**Laboratorium Artificial Intelligence dan Riset Komputasi**
Program Studi Teknik Informatika — Fakultas Teknik
Universitas Muhammadiyah Ponorogo (UMPO)

---

| Informasi | Keterangan |
|---|---|
| **Judul Dokumen** | Panduan Operasional JupyterHub dan JupyterLab |
| **Versi** | 1.0 |
| **Edisi** | November 2026 |
| **Sasaran Pembaca** | Mahasiswa Praktikan, Peneliti / Tugas Akhir, dan Asisten Pendamping |
| **Ruang Lingkup** | Operasional harian melalui antarmuka web JupyterHub dan JupyterLab |
| **Portal JupyterHub** | `http://76.76.76.188:8090` |
| **Portal Terkait** | Web Admin (`http://76.76.76.188:8888`, dibahas pada modul terpisah) |

> **Batasan dokumen.** Panduan ini hanya membahas penggunaan layanan melalui antarmuka web JupyterHub dan JupyterLab. Perintah SSH, layanan `systemd`, konfigurasi cgroup, serta pengelolaan konsol admin tidak dibahas pada modul ini. Apabila terjadi kendala akun atau sesi yang tidak dapat diselesaikan dari sisi pengguna, hubungi Asisten Laboratorium atau pengelola server.

---

## Daftar Isi

1. [Informasi Dokumen dan Ruang Lingkup](#1-informasi-dokumen-dan-ruang-kup)
2. [Gambaran Layanan Komputasi Lab](#2-gambaran-layanan-komputasi-lab)
3. [Akses, Login, dan Kebijakan Sesi Tunggal](#3-akses-login-dan-kebijakan-sesi-tunggal)
4. [Antarmuka JupyterLab dan Monitor Resource](#4-antarmuka-jupyterlab-dan-monitor-resource)
5. [Batas Resource, Dataset Bersama, dan Pengelolaan Sesi](#5-batas-resource-dataset-bersama-dan-pengelolaan-sesi)
6. [Pengaturan Gemini API Key](#6-pengaturan-gemini-api-key)
7. [Troubleshooting Pengguna JupyterHub](#7-troubleshooting-pengguna-jupyterhub)
8. [Keamanan dan Etika Penggunaan Komputasi](#8-keamanan-dan-etika-penggunaan-komputasi)
9. [Lampiran](#9-lampiran)

## Daftar Gambar

- **Diagram 1.** Alur layanan JupyterHub dan Web Admin
- **Gambar 1.** Halaman login JupyterHub
- **Gambar 2.** Antarmuka JupyterLab, Launcher, dan status bar resource
- **Gambar 3.** Modal Gemini API Key pada JupyterLab (nilai key disamarkan)

*Tangkapan layar diambil langsung dari antarmuka operasional. NIM, nama pengguna, dan API key telah disamarkan; variasi tema terang atau gelap mengikuti tampilan sistem saat pengambilan gambar.*

---

## 1. Informasi Dokumen dan Ruang Lingkup

### 1.1 Tujuan

Modul ini menjadi panduan resmi bagi mahasiswa praktikan, mahasiswa peneliti/tugas akhir, serta asisten pendamping dalam mengakses dan memanfaatkan lingkungan komputasi **JupyterHub** dan **JupyterLab** secara aman, tertib, dan sesuai batas sumber daya laboratorium.

### 1.2 Ruang Lingkup

Cakupan modul ini meliputi prosedur masuk ke **JupyterHub** pada port `8090`, pemahaman tingkatan sumber daya komputasi, penggunaan ruang kerja **JupyterLab**, akses dataset bersama, mekanisme *idle culler* dan logout resmi, pengelolaan **Gemini API Key** pribadi, serta langkah penanganan awal saat terjadi kendala. Pengelolaan administratif oleh operator dibahas secara terpisah pada modul *Panduan Operasional Web Admin*.

### 1.3 Audiens dan Prasyarat

| Pengguna | Prasyarat |
|---|---|
| **Mahasiswa Praktikan / Tugas Akhir** | NIM Program Studi Teknik Informatika dengan password SIMTIK aktif |
| **Asisten Lab Pendamping** | Mendampingi mahasiswa terkait kuota sesi, OOM, dan logout |

Untuk menggunakan layanan ini, pengguna memerlukan peramban modern versi terbaru (Chrome, Edge, atau Firefox), koneksi ke jaringan laboratorium, serta akun yang berstatus aktif.

### 1.4 Konvensi Penulisan

Sepanjang modul ini, label tombol, tab, atau menu antarmuka ditulis dengan **huruf tebal**. Urutan navigasi menu ditulis menggunakan tanda panah, misalnya `File → Log Out`. Kotak catatan menyoroti kebijakan atau peringatan teknis penting, sedangkan istilah teknis dirangkum pada bagian Glosarium.

### 1.5 Pemeliharaan Dokumen

Dokumen ini diperbarui setiap kali terdapat perubahan alur login, kuota resource JupyterHub, atau fitur JupyterLab. Setiap pembaruan dicatat dengan menaikkan nomor versi pada tabel identitas dokumen dan menambahkan ringkasan perubahan di bagian Riwayat Versi.

---

## 2. Gambaran Layanan Komputasi Lab

### 2.1 Peran JupyterHub dalam Ekosistem Lab

**JupyterHub (`:8090`)** menyediakan lingkungan kerja notebook Python, konsol interaktif, terminal web, serta asisten AI di dalam peramban. Setiap sesi pengguna dijalankan secara terisolasi oleh sistem sesuai alokasi tingkat layanan yang berlaku.

```mermaid
flowchart LR
    U["Mahasiswa / Peneliti<br/>Peramban"] --> J["JupyterHub :8090"]
    J --> L1["Level 1<br/>GPU 0 · 20 core · 60 GB"]
    J --> L2["Level 2<br/>CPU-only · Mode 30/60"]
    L2 -. "GPU Boost (Izin Aslab)" .-> B["GPU 1<br/>4.800 MB VRAM"]
```

### 2.2 Tingkatan Layanan dan Isolasi Resource

| Tingkatan | Akun | GPU | CPU / RAM | Slot |
|---|---|---|---|---|
| **Level 1 — Prioritas Riset** | Mahasiswa yang di-boost L1 | GPU 0 dedicated | 20 core / 60 GB | 1 |
| **Level 2 — Baseline** | Mahasiswa praktikum | CPU-only | Mode 30: 2 core / 3,0 GB<br>Mode 60: 1 core / 1,5 GB | 30 / 60 |
| **GPU Boost Level 2** | Mahasiswa Level 2 terpilih | Tambahan GPU 1 | Tidak berubah | 3 |

Secara default, mahasiswa praktikum pada **Level 2** berjalan dalam mode **CPU-only** tanpa akses GPU. Akses sementara menuju **GPU 1** (batas VRAM `4.800 MB`) hanya diberikan oleh Aslab atau Admin melalui GPU Boost ketika kelas berada di Mode 30, sedangkan mahasiswa riset pada **Level 1** mendapat alokasi khusus pada **GPU 0**. Pembatasan sumber daya ditegakkan di tingkat kernel Linux (cgroup) agar komputasi satu pengguna tidak mengganggu pengguna lain.

### 2.3 Peran Pengguna

| Peran | Hak Penggunaan di JupyterHub |
|---|---|
| **Mahasiswa** | Login dengan NIM dan password SIMTIK, menjalankan notebook di `/home/m<NIM>`, mengakses `~/dataset_shared` (*read-only*), mengatur Gemini API Key pribadi |
| **Mahasiswa Level 1 / GPU Boost** | Sama seperti mahasiswa reguler, ditambah akses GPU 0 (Level 1) atau GPU 1 sementara (GPU Boost) sesuai durasi izin |

---

## 3. Akses, Login, dan Kebijakan Sesi Tunggal

### 3.1 Login JupyterHub

1. Buka alamat `http://76.76.76.188:8090` pada peramban.
2. Masukkan **Username** berupa **NIM** Anda dan **Password** menggunakan kata sandi SIMTIK.
3. Klik **Sign In** dan tunggu hingga ruang kerja JupyterLab selesai dimuat.

![Halaman login JupyterHub](docs/images/panduan/02-login-jupyterhub.png)

*Gambar 1. Halaman login JupyterHub.*

### 3.2 Kebijakan Prodi dan Single-Device Lock

Akses JupyterHub diperuntukkan khusus bagi mahasiswa **Program Studi Teknik Informatika**. Saat login pertama kali berhasil, sistem otomatis menyiapkan direktori pribadi `/home/m<NIM>` beserta pintasan `dataset_shared`.

Setiap akun hanya diperbolehkan aktif pada **satu perangkat secara bersamaan** (*Single-Device Session Lock*). Apabila sesi lama masih berjalan di perangkat lain lalu Anda mencoba masuk dari perangkat kedua, sistem akan menolak login baru tersebut demi mencegah konflik penulisan berkas notebook dan penyalahgunaan akun.

### 3.3 Kode Penolakan Login (HTTP 403, 429, 503)

| Pesan | Arti | Tindakan |
|---|---|---|
| **HTTP 403 — aktif di perangkat lain** | Sesi lama masih berjalan | Logout dari perangkat lama melalui `File → Log Out`; jika tidak memungkinkan, minta Aslab menghentikan sesi lewat Web Admin |
| **HTTP 403 — akun dinonaktifkan** | Akun diblokir Admin | Hubungi Asisten Lab atau Admin untuk mengaktifkan kembali akun |
| **HTTP 403 — bukan prodi TI** | NIM bukan Teknik Informatika | Akses tidak tersedia untuk prodi lain; hubungi pengelola prodi |
| **HTTP 429 — kapasitas penuh** | Kuota slot Level 2 tercapai | Tunggu hingga ada slot kosong atau Aslab membebaskan sesi idle |
| **HTTP 503 — memori tidak cukup** | Guard memori server aktif | Tunggu beberapa saat hingga beban memori server turun |

---

## 4. Antarmuka JupyterLab dan Monitor Resource

### 4.1 Komponen Ruang Kerja JupyterLab

![Antarmuka JupyterLab dan Launcher](docs/images/panduan/07-jupyterlab-launcher.png)

*Gambar 2. Antarmuka JupyterLab, Launcher, dan status bar resource.*

Area kerja JupyterLab terdiri atas empat bagian utama:

1. **File Browser** di sisi kiri menampilkan berkas pribadi milik pengguna serta pintasan folder `dataset_shared`.
2. **Launcher** di area tengah menyediakan pintasan untuk membuka **Notebook Python 3**, **Console**, **Terminal**, serta berkas teks atau Markdown.
3. **Menu bar** di bagian atas memuat menu **File**, **Edit**, **View**, **Run**, **Kernel**, **Tabs**, **Settings**, dan **Help**.
4. **Status bar** di bagian bawah menampilkan pemakaian CPU, RAM, GPU, dan kapasitas Disk secara langsung beserta tombol **Monitor**.

### 4.2 Modal Workstation Resource Monitor

Menekan tombol **Monitor** pada status bar akan membuka jendela **Workstation Resource Monitor**. Modal ini menyajikan ringkasan pemakaian CPU, RAM, GPU/VRAM, dan ruang disk akun Anda (kuota standar `10 GB` untuk Level 2 dan `50 GB` untuk Level 1), peringatan apabila penyimpanan mendekati atau melewati batas kuota, serta panduan beban kerja yang sesuai dengan mode lab aktif saat itu.

---

## 5. Batas Resource, Dataset Bersama, dan Pengelolaan Sesi

### 5.1 Batas Resource per Mode

| Mode | Slot | CPU | RAM | GPU |
|---|---|---|---|---|
| **Mode 30** | 30 | 2 core | 3,0 GB | CPU-only; GPU 1 hanya via Boost |
| **Mode 60** | 60 | 1 core | 1,5 GB | CPU-only; Boost dikunci |

Penggunaan dataset berukuran besar atau nilai `batch_size` yang tinggi lebih cepat memicu kondisi **OOM** (*Out of Memory*), terutama pada Mode 60 dengan batas RAM `1,5 GB`. Pengguna disarankan menurunkan `batch_size`, memakai generator atau data loader bertahap, serta menutup kernel notebook lain yang sudah tidak dipakai. Jika konsumsi memori melampaui batas, kernel akan dihentikan otomatis oleh cgroup.

### 5.2 Dataset Bersama (dataset_shared)

Direktori bersama `/home/dataset_shared` tertaut di dalam setiap akun melalui pintasan `~/dataset_shared`. Bagi mahasiswa, direktori ini bersifat **read-only** untuk menjaga keutuhan dataset praktikum agar tidak terhapus atau tertimpa. Jika ada dataset baru yang perlu dibagikan ke seluruh kelas, serahkan berkas kepada Asisten Lab untuk disalin melalui File Explorer Web Admin.

### 5.3 Idle Culler dan Prosedur Logout Resmi

Untuk mencegah pemborosan RAM dan VRAM akibat sesi yang dibiarkan menyala tanpa aktivitas, sistem menerapkan penghentian otomatis dua lapis: kernel notebook yang menganggur akan dimatikan setelah **±15 menit** tanpa eksekusi, sedangkan server notebook berhenti otomatis setelah **±30 menit** idle. Berkas notebook yang sudah disimpan di disk tetap aman dan tidak dihapus.

Setelah selesai bekerja, pengguna wajib keluar melalui menu **`File → Log Out`**. Sekadar menutup tab peramban tidak melepaskan kunci sesi sehingga upaya login berikutnya berisiko ditolak dengan pesan **HTTP 403**.

### 5.4 Menangani Sesi Bermasalah

1. Apabila notebook lambat atau mengalami galat memori, pilih **`Kernel → Restart Kernel and Clear All Outputs`** dari menu atas.
2. Tutup tab notebook atau kernel yang tidak lagi digunakan melalui bilah **Running Terminals and Kernels** di sisi kiri.
3. Jika ruang kerja tetap macet atau tidak dapat dibuka ulang, hubungi Asisten Lab untuk menghentikan sesi melalui konsol Web Admin, lalu login kembali.

---

## 6. Pengaturan Gemini API Key

### 6.1 Menyimpan dan Mengelola API Key

![Modal Gemini API Key](docs/images/panduan/08-jupyterlab-gemini-key.png)

*Gambar 3. Modal Gemini API Key pada JupyterLab. Nilai key disamarkan pada dokumen ini.*

Fitur asisten AI di JupyterLab menggunakan **Gemini API Key** pribadi milik masing-masing pengguna (provider `lab-gemini`). Melalui modal pengaturan Gemini API Key, pengguna dapat menempelkan API key Google AI Studio, memvalidasi serta menyimpannya ke server, menguji status key, atau menghapus key kapan saja.

### 6.2 Keamanan Key dan Pemantauan Token

API key disimpan terpisah di direktori konfigurasi pribadi pada server dengan izin berkas `0600` sehingga hanya dapat dibaca oleh akun pemilik, dan tidak pernah disisipkan ke dalam berkas `.ipynb`. Modal pengaturan juga menampilkan ringkasan **Penggunaan Token Hari Ini**. Demi menjaga keamanan dan kuota akun, jangan membagikan API key Anda kepada pengguna lain.

---

## 7. Troubleshooting Pengguna JupyterHub

| Gejala | Kemungkinan Penyebab | Langkah Pengguna | Kapan Menghubungi Aslab |
|---|---|---|---|
| Login ditolak **HTTP 403** | Sesi lama masih aktif di perangkat lain | Logout dari perangkat sebelumnya melalui `File → Log Out` | Jika perangkat lama sudah tidak bisa diakses (minta kill sesi) |
| Login ditolak **HTTP 403** | Akun nonaktif atau bukan Prodi TI | Periksa status NIM dan Prodi | Jika NIM TI aktif tetapi tetap ditolak |
| Login ditolak **HTTP 429** | Kuota slot Level 2 sedang penuh | Tunggu beberapa menit lalu coba login ulang | Jika kelas berlangsung dan perlu pembersihan sesi idle |
| Login ditolak **HTTP 503** | Memori server berada di bawah ambang aman | Tunggu sesaat hingga beban memori turun | Jika gangguan berlangsung lama |
| **Kernel died** / OOM | `batch_size` atau ukuran data melebihi batas RAM | Restart kernel, turunkan `batch_size`, tutup kernel menganggur | Jika butuh pertimbangan Mode 30 / Boost |
| Sesi tertutup saat ditinggal | Terkena **Idle Culler** (15/30 menit) | Login ulang ke JupyterHub; berkas tersimpan aman | Jika berkas terakhir hilang/korup |
| GPU tidak terdeteksi | Akun masih CPU-only atau belum restart setelah Boost | Pastikan izin Boost aktif dan lakukan logout-login ulang | Jika sudah login ulang di Mode 30 tetapi GPU 1 belum muncul |
| Peringatan **Over Quota** | Cache PIP/Torch/checkpoint menumpuk | Unduh berkas penting dan hapus file/checkpoint lama yang tidak terpakai | Minta Aslab menjalankan **Bersihkan Cache Disk** |

---

## 8. Keamanan dan Etika Penggunaan Komputasi

1. **Jangan berbagi akun:** Kebijakan satu akun satu perangkat berlaku untuk menjaga integritas pekerjaan masing-masing dan mencegah kerusakan berkas akibat penulisan bersamaan.
2. **Logout setelah selesai:** Selalu gunakan **`File → Log Out`** terutama saat memakai komputer laboratorium bersama.
3. **Jaga kerahasiaan API key dan kredensial:** Jangan menyimpan password SIMTIK maupun Gemini API Key secara terbuka di dalam sel kode notebook yang dibagikan.
4. **Kelola ruang penyimpanan secara berkala:** Cadangkan hasil eksperimen ke komputer lokal dan bersihkan file sementara atau bobot model berukuran besar yang sudah tidak dipakai.
5. **Penggunaan wajar:** Sumber daya komputasi laboratorium hanya diperuntukkan bagi kegiatan praktikum, tugas akhir, riset, dan publikasi resmi; aktivitas di luar tujuan akademik seperti penambangan kripto akan dikenai pemblokiran akses.

---

## 9. Lampiran

### 9.1 Arti Status Resource dan Pesan Error

| Status / Kode | Arti |
|---|---|
| **Level 1 (Priority)** | Akses GPU 0 dedicated, 20 core CPU, 60 GB RAM |
| **Level 2 (CPU-only)** | Mode baseline praktikum tanpa akses GPU (`Mode 30` atau `Mode 60`) |
| **Level 2 (GPU Boost)** | Akses sementara GPU 1 dengan batas VRAM `4.800 MB` |
| **Normal / Over Quota** | Status pemakaian disk terhadap kuota (`10 GB` Level 2 / `50 GB` Level 1) |
| **HTTP 403** | Ditolak karena sesi ganda, akun nonaktif, atau bukan Prodi Teknik Informatika |
| **HTTP 429** | Slot praktikum Level 2 penuh |
| **HTTP 503** | Memori server sementara tidak mencukupi untuk sesi baru |

### 9.2 Glosarium

| Istilah | Penjelasan |
|---|---|
| **SIMTIK** | Portal akademik UMPO yang menjadi sumber autentikasi login mahasiswa |
| **SSO** | Single Sign-On; masuk ke JupyterHub memakai NIM dan password SIMTIK |
| **Level 1** | Tingkatan prioritas riset dengan GPU 0 dedicated |
| **Level 2** | Tingkatan baseline CPU-only untuk praktikum |
| **GPU Boost** | Izin sementara akses GPU 1 untuk mahasiswa Level 2 |
| **cgroup** | Mekanisme kernel Linux yang membatasi CPU, RAM, dan perangkat GPU per sesi |
| **VRAM** | Memori pada kartu grafis |
| **OOM** | Out of Memory; kernel dihentikan karena pemakaian RAM melebihi batas |
| **Idle Culler** | Mekanisme penghentian otomatis kernel/server yang tidak aktif |
| **Single-Device Lock** | Kebijakan satu akun hanya aktif pada satu perangkat |

### 9.3 Riwayat Versi

| Versi | Tanggal | Perubahan |
|---|---|---|
| 1.0 | November 2026 | Modul terpisah khusus Panduan Operasional JupyterHub dan JupyterLab |

---

*Dokumen ini menjadi acuan operasional Laboratorium AI dan Riset Komputasi, Program Studi Teknik Informatika, Fakultas Teknik, Universitas Muhammadiyah Ponorogo.*

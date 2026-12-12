# Bab 07 — Simulations, Menguji Kebijakan Tanpa Menyentuh Produksi

## 7.1 Latar belakang, kenapa fitur ini nyaris wajib di dunia kredit

Kebijakan kredit punya sifat yang kejam, yaitu akibatnya baru terlihat lama sekali. Kredit yang salah diloloskan hari ini baru ketahuan macet enam sampai dua puluh empat bulan lagi. Artinya, kalau kebijakan baru langsung dilepas ke produksi tanpa uji, kesalahannya terlanjur menumpuk berbulan-bulan sebelum ada yang sadar. Di sisi lain, satu perubahan ambang saja bisa menggeser nasib ribuan pemohon dan miliaran rupiah.

Simulasi adalah jawabannya, yaitu menjalankan kebijakan kandidat terhadap data **masa lalu** untuk mencicipi masa depan. Dua keputusan desain membuatnya bisa dipercaya. Pertama, simulasi memakai **mesin yang sama persis** dengan produksi, bukan tiruan, sehingga hasil uji dan perilaku nyata tidak mungkin berbeda mesin. Kedua, simulasi **bebas efek samping sepenuhnya**, tidak melahirkan keputusan, tidak melahirkan kasus review, tidak menyentuh konfigurasi, dan hasilnya selalu bertanda SIMULATION supaya tidak pernah tertukar dengan bukti produksi.

Letaknya di menu **Simulations**, dengan dua mode.

## 7.2 Simulasi satu kasus

Untuk pertanyaan "kalau pemohonnya seperti ini, keputusannya apa".

| Parameter | Arti | Catatan |
|---|---|---|
| **Application payload** | Data aplikasi lengkap dalam JSON | Halaman menyediakan contoh payload yang tinggal diubah angkanya |
| **Strategy version** | Versi yang diuji | Kosongkan untuk strategy aktif, atau pilih **versi draft** mana pun. Kemampuan menguji draft inilah gunanya parameter ini ada, kebijakan bisa dicoba sebelum jadi apa-apa |
| **Compare with active** | Jalankan juga di versi aktif | Payload yang sama dieksekusi dua kali supaya bedanya terlihat langsung |
| **Expected decision** | Hasil yang diharapkan | Pilih keputusan dan isi kode alasan bila perlu. Gunakan kasus sintetis sesuai produk dan segmen strategi |
| **Policy reference date** | Tanggal acuan opsional dalam UTC | Kedua versi memakai tanggal yang sama untuk kalkulasi berbasis waktu |

Hasilnya memuat keputusan versi target, keputusan versi aktif bila dibandingkan, daftar perbedaan per bidang, dan trace simulasi. Gunakan **Open saved evidence** untuk membuka bukti tersimpan.

## 7.3 Simulasi massal, alias policy impact analysis

Untuk pertanyaan "kalau kebijakan ini berlaku, seluruh populasi bergeser bagaimana". Satu kasus tidak bisa menjawab itu, karena kebijakan yang bagus untuk satu orang bisa buruk untuk portofolio.

| Parameter | Arti | Catatan |
|---|---|---|
| **Candidate strategy version** | Versi kandidat | Wajib dipilih |
| **Application payloads** | Kumpulan payload dalam satu array | Sampai lima ribu sekali jalan, lazimnya diambil dari aplikasi historis |
| **Compare with active** | Bandingkan dengan strategy aktif | Nyalakan hampir selalu |

Mulailah dari jumlah kasus yang punya pembanding aktif dan alasan kasus lain
tidak masuk perbandingan. Persentase kandidat dan aktif berdampingan memakai
jumlah kasus berpasangan yang sama. Persentase kandidat untuk seluruh populasi
tersedia tersendiri. Buka **decision shifts** untuk melihat hasil yang bergeser
dan langkah pertama yang berubah pada setiap aplikasi. **Segment impact**
menampilkan jumlah kasus per produk, segmen, dan kanal.

## 7.4 Kenapa simulasi menjadi syarat aktivasi

Saat mengajukan strategi, lampirkan simulasi yang layak sebagai bukti rilis.
Isi hasil yang diharapkan untuk kasus normal, batas, dan negatif. Pastikan
produk dan segmennya cocok dengan strategi. Hasil aktual harus sesuai dengan
setiap harapan, dengan sedikitnya satu kasus sukses. Contoh uji input wajib
kosong boleh sengaja mengharapkan ERROR apabila suite juga memiliki kasus
sukses. Pemeriksa membuka bukti dari antrean persetujuan dan memeriksa hasil
pada versi yang diajukan.

## 7.5 Studi kasus

Usulannya menurunkan ambang DTI dari 0.45 menjadi 0.42.

1. Analis menyiapkan versi rule dan versi strategy draft yang memuat ambang baru.
2. Seribu payload historis bulan lalu dijalankan lewat simulasi massal, kandidat versi draft, perbandingan menyala.
3. Hasilnya, approval turun dari 44 persen ke 40 persen. Decision shifts menunjukkan mayoritas perpindahan menuju MANUAL_REVIEW dan bukan langsung REJECT, sedangkan segment impact menunjukkan pergeseran terkonsentrasi di channel dealer, persis segmen yang memang bermasalah.
4. Rapat memutuskan lanjut, dengan bukti bukan firasat. Analis mengajukan strategy berlampiran simulasi ini, manager membuka lampiran, membaca angka yang sama, lalu menyetujui.
5. Seminggu kemudian dashboard menunjukkan approval turun mendekati angka simulasi. Kebijakan berperilaku seperti ramalannya, dan begitulah seharusnya.

## 7.6 Siapa memakainya

Risk Policy Analyst menjalankannya hampir setiap menyiapkan perubahan. Risk Manager membacanya saat menyetujui. Data scientist memakainya sebagai backtest untuk usulan cutoff dan band, karena pertanyaannya memang sama, siapa yang bertukar nasib bila kebijakan berubah.

## Menguji sekumpulan kasus dari Excel atau CSV

1. Di **Simulations → Batch**, unduh **CSV template**. Isi data sintetis dengan maksimal 5.000 baris. Gunakan ID unik bertipe teks, angka tanpa pemisah ribuan dan TRUE atau FALSE untuk nilai logika. Gunakan nama kolom bertitik seperti `applicant.age`. Excel membaca lembar pertama .xlsx, maksimal 128 kolom. Tempel rumus sebagai nilai dahulu.
2. Impor berkas. Data baru menggantikan isi editor. Periksa **Expected decisions** atau tambahkan kolom `expected_decision` dan `scenario_type` (NORMAL, NEGATIVE atau BOUNDARY). Mengurutkan ulang JSON mempertahankan ekspektasi tiap ID. Setelah mengedit isi kasus, tetapkan ulang ekspektasinya.
3. Di **Scenario library** beri nama kumpulan kasus dan masukkan frasa sandi minimal 12 karakter. Simpan .cases di tempat privat. Untuk membukanya, masukkan frasa yang sama sebelum mengimpor. Frasa yang hilang tidak bisa dipulihkan. Berkas berisi kasus asli dan ekspektasinya. Pilih versi kebijakan lagi setelah memuat.
4. Pilih kandidat dan jalankan analisis. **What-if** dengan perubahan selain nol menjalankan dua simulasi pada versi kandidat yang sama. Contohnya kenaikan nilai pinjaman 10%. Nilai dibulatkan ke satuan terdekat. Ekspektasi dilewati untuk kedua simulasi. Reset ke 0 untuk menjalankan pengujian ekspektasi.
5. Baca perubahan persetujuan seluruh populasi secara terpisah dari diagram perpindahan kebijakan. Diagram hanya menghitung kasus yang memiliki pembanding aktif. **Untested** berarti aturan belum dievaluasi. **Matched** nol dapat terjadi saat aturan dievaluasi tetapi kondisi tidak terpenuhi.
6. Pilih **Export Excel** atau **Print / Save PDF** lalu pilih Simpan sebagai PDF di dialog cetak. Laporan memuat nomor baris, perpindahan, kode alasan serta aturan. Permintaan ekspor dicatat di audit.

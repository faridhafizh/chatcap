# Contoh output

Fixture JSON nyata yang dipakai oleh test Python (`tests/test_analytics.py`)
dan sebagai referensi skema pesan untuk implementasi browser (`extension/`).

| File | Isi |
|---|---|
| `Youtube-Live-Chats.json` | Live chat + replay: `timestamp` relatif (`H:MM:SS`) dan `video_offset_ms`. |
| `Youtube-VOD-Comments.json` | Komentar + reply: `like_count`, `is_reply`, `parent_id`. |

Keduanya adalah array of objects dengan skema yang sama seperti output CLI.
Jangan mengubah isinya tanpa memperbarui ekspektasi test yang bersangkutan.

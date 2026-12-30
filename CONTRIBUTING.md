# Contributing to Chatcap

Panduan singkat supaya struktur dan gaya kode tetap konsisten. Ikuti standar yang
sudah dikonfigurasi di repository — jangan andalkan preferensi editor pribadi.

## Prinsip

1. **Satu file, satu tanggung jawab.** Pecah file saat mulai mencampur beberapa
   konsep (lihat `chatcap/analytics/` dan `extension/src/core/`).
2. **API lama tetap jalan.** Modul yang dipecah harus meninggalkan *barrel* /
   re-export di path lama (`chatcap/analytics/__init__.py`,
   `extension/src/core/parse.js`, `extension/src/core/analytics.js`).
3. **Formatting diotomatisasi**, bukan diskusi per baris. Config adalah satu-satunya
   sumber kebenaran: `.editorconfig`, `pyproject.toml`, `.prettierrc.json`,
   `eslint.config.js`.
4. **Semua perubahan harus lulus test** sebelum di-commit.

## Struktur repository

```
chatcap/
├── chatcap/          # Package Python (CLI + TUI + analytics subpackage)
├── tests/            # Test Python (pytest)
├── extension/        # Extension Chrome/Edge
│   ├── src/core/     # Engine murni (parse, analytics, exporters, innertube, filter)
│   ├── src/background/, src/storage/
│   ├── sidepanel/, background/, offscreen/, options/, report/, content/
│   ├── native-host/  # Legacy Phase 1 fallback (opsional)
│   ├── tests/        # Test Node (*.test.js)
│   └── tools/        # Smoke test scripts
├── Example/          # Contoh output JSON (fixture untuk test)
├── main.py           # Entry point kompatibilitas
├── pyproject.toml    # Packaging + Ruff + Black + pytest
└── .editorconfig     # Aturan dasar seluruh file
```

## Standar Python

- **PEP 8**, format dengan **Black**, `line-length = 88`, target Python 3.10.
- **Ruff** untuk lint: `E`, `F`, `I`, `UP`, `B`, `SIM` (lihat `[tool.ruff]` di
  `pyproject.toml`). `E501` dimatikan karena sudah diurus formatter.
- Import diurutkan Ruff (`known-first-party = ["chatcap"]`).
- `from __future__ import annotations` dips di modul yang memakai `X | Y`.
- Nama file/direktori: `snake_case`. Nama publik deskriptif; helper privat
  diawali `_`.
- Docstring singkat di modul dan fungsi publik. Hindari komentar yang
  menjelaskan kode yang sudah jelas.
- Hindari `try/except: pass` — pakai `contextlib.suppress(...)`.

```bash
python -m pip install -e ".[dev]"
ruff check .              # atau: ruff check . --fix
black .                   # atau: black --check .
python -m pytest tests -q
```

## Standar JavaScript / Extension

- **ES modules** (`type: "module"`). Ekstensi memakai Manifest V3.
- **Prettier**: `printWidth: 80`, 2 spasi, semicolon, double quote, trailing
  comma, LF — lihat `extension/.prettierrc.json`.
- **ESLint 9 flat config** (`extension/eslint.config.js`), basis `eslint:recommended`.
- Nama file modul: `kebab-case.js`. Satu file = satu tanggung jawab.
- File `parse.js` dan `analytics.js` di `src/core/` adalah **barrel**: tidak
  berisi logika, hanya `export * from ...` supaya import lama tidak berubah.
- `panel.js` tetap menjadi entry point yang dimuat `panel.html`; helper UI
  ditempatkan di modul terpisah (`log-view.js`, `status.js`).

```bash
cd extension
npm install
npm run format            # prettier --write .
npm run format:check      # gagal kalau ada yang belum diformat
npm run lint              # eslint .
npm run test              # node --test tests
npm run check             # format:check + lint + test
```

## Kompatibilitas yang harus dijaga

| Entry point | Path |
|---|---|
| CLI terpasang | `chatcap = "chatcap.cli:main"` |
| `python -m chatcap` | `chatcap/__main__.py` |
| `python main.py` | `main.py` |
| `python -m chatcap.analytics` | `chatcap/analytics/__main__.py` |
| `chatcap analyze` | `chatcap/analytics/cli.py::analyze_main` |
| Import publik lama | re-export di `chatcap/analytics/__init__.py` |
| Import extension lama | barrel `src/core/parse.js`, `src/core/analytics.js` |
| Native host legacy | `extension/native-host/legacy_exporters.py` (alias: `exporters.py`) |

Saat memecah modul:

1. Ekstrak kode **verbatim** dulu, baru ubah gaya/format.
2. Tambahkan import eksplisit di modul baru (Jangan mengandalkan import yang
   tadinya berada di modul induk).
3. Re-export semua nama yang dipakai caller (termasuk `Analysis`, `write_markdown`,
   dll.) lalu jalankan test.
4. Perbarui `pyproject.toml` `[tool.setuptools.packages.find]` kalau menambah
   subpackage baru.

## Penamaan & file

- UTF-8, **LF**, akhir baris wajib, tanpa trailing whitespace (`.editorconfig`).
- Markdown: tidak perlu trim trailing whitespace (bisa dipakai untuk `<br>`).
- Jangan commit `__pycache__/`, `.venv/`, `node_modules/`, atau output JSON
  hasil capture — sudah ada di `.gitignore`.
- File contoh di `Example/` adalah fixture test; perlakukan sebagai data,
  jangan diedit sembarangan.

## Rilis & installer

Versi bersumber tunggal dari `chatcap/__init__.py` (`__version__`). `pyproject.toml`
membacanya lewat dynamic version; `extension/package.json`, `extension/manifest.json`,
dan badge README disinkronkan oleh script bump.

### Checklist rilis

1. Bump versi di semua lokasi:

   ```bash
   python scripts/bump_version.py X.Y.Z
   ```

2. Jalankan pemeriksaan lengkap:

   ```bash
   ruff check . && black --check . && python -m pytest tests -q
   ```

3. Commit, buat tag, lalu push:

   ```bash
   git commit -am "Release vX.Y.Z"
   git tag vX.Y.Z
   git push origin main --tags
   ```

4. Workflow `.github/workflows/release.yml` (trigger tag `v*`) akan:
   - memeriksa versi tag == `__version__` == versi extension, lalu lint + test;
   - membangun wheel + zip extension;
   - membangun `Chatcap-Setup-X.Y.Z.exe` (Inno Setup; runtime Python + PySide6 dibundel);
   - membangun `chatcap_X.Y.Z_amd64.deb`;
   - membuat GitHub Release berisi semua aset + `SHA256SUMS.txt`.

5. `workflow_dispatch` di `release.yml` dapat dipakai untuk uji build tanpa membuat release.

### Menguji installer secara lokal

- **Script Windows** (dari root repo):

  ```powershell
  .\install.ps1 -Source (Get-Location).Path -NoGui
  ```

  `-Source` menerima folder lokal, wheel, atau URL sehingga perubahan bisa diuji
  sebelum di-push. Setelah terpasang, cek `chatcap --version`, `chatcap doctor`,
  dan `chatcap update --check`.

- **Script Linux**: `bash -n install.sh` untuk cek sintaks;
  `CHATCAP_SOURCE="$PWD" bash install.sh` untuk uji pemasangan.

- **Staging native** (butuh `uv` + wheel hasil `uv build --wheel`):

  ```bash
  python packaging/stage.py --version X.Y.Z --method setup \
    --wheel dist/chatcap-X.Y.Z-py3-none-any.whl --out build/stage
  ```

  Di Windows, hasil staging bisa diuji tanpa Inno lewat `build\stage\bin\chatcap.cmd --version`.

- **Paket `.deb`** hanya bisa dibangun di Debian/Ubuntu:
  `bash packaging/linux/build_deb.sh X.Y.Z <wheel>`.

- **Ikon installer** di-generate dari ikon extension:
  `uv run --with pillow python packaging/make_icons.py` — commit
  `packaging/windows/chatcap.ico` dan `packaging/linux/chatcap.png`.

Kode lifecycle ada di `chatcap/lifecycle/` — tambahkan test di
`tests/test_lifecycle.py` saat mengubah perilaku `update`, `uninstall`, `doctor`,
atau `extension`.

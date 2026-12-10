# kunstArchiv

Lokale Mobile- & Desktop-Web-App (PWA) zur Verwaltung von Kunstwerken unter `/mnt/music/Kunst` auf `sdev`.

## Funktionen

- **01 Eingang (`Scans_Eingang`):** Vorschau-Thumbnails (inkl. 48-Bit 1200-DPI TIFF via `libvips`/Pillow), automatisches Auslesen von Dateidaten, EXIF & GPS-Koordinaten, Pflicht-Erstellungsdatum, automatische Werk-ID `<KÜRZEL>_<TAGE>` (Tage seit `03.11.1970`, analog zu `endless`).
- **Sichere Ablage:** Legt `<Ablage>/<Jahr>/<ID>_<Titel>/` samt `01_raw/`, `02_edit/`, `03_export/` an, verschiebt das Original umbenannt nach `01_raw/` (niemals Überschreiben!) und erstellt `info.md` (YAML-Frontmatter + Markdown, 1:1 kompatibel mit `endless`).
- **02 Archiv:** Durchsuchen & Filtern nach Ablage (`Solargrafie`, `Bilder_Zeichnungen`, `Portfolio_Ausstellungen`), Vorschau, Bearbeiten aller Angaben in `info.md` und komplettes Verschieben von Werk-Ordnern.
- **03 Kategorien:** Dynamische Verwaltung der Werk-Kategorien und Kürzel (`PEN`, `PRT`, `CYA`, `SOL`, `PIN`, `REL`, `MIX`, …).

## Aufruf & Betrieb

- **HTTPS:** `https://192.168.0.165:8444` (über `https-proxy`, eingebunden als Dienst `04` in `myHome`)
- **Starten:** `docker compose up -d --build`
- **Tests:**
  ```bash
  python3 -m unittest discover -s tests -v
  ~/.bun/bin/bun test
  ```

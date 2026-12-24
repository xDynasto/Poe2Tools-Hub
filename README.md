# Poe2Tools Hub

Windows-Helfer für **Path of Exile 2**: Preise direkt im Spiel, Lootfilter und Preischecker an einem Ort.
Der Hub **liest nur den Bildschirm** (Screenshot + Texterkennung) und lädt Dateien herunter.
Er sendet **keine Tasten, Klicks oder Mausbewegungen** ans Spiel. Nutzung auf eigenes Risiko.

## Installation

1. Neuestes Release öffnen (rechts auf der GitHub-Seite unter „Releases“) und
   `Poe2Tools-Hub-<version>.zip` herunterladen.
2. Entpacken, z. B. nach `Dokumente` (ergibt `Dokumente\Poe2Tools-Hub`). Der Ordner enthält `PoE2Hub.exe`, `hub\` und `runtime\`
   (eine eigene Python-Umgebung, nichts muss installiert werden).
3. `PoE2Hub.exe` starten. Beim ersten Start warnt Windows ggf. vor einem „unbekannten Herausgeber“
   (die exe ist nicht signiert): „Weitere Informationen“ → „Trotzdem ausführen“.

## Updates

Der Hub prüft beim Start und alle paar Stunden, ob es eine neue Version gibt. Dann steht oben im Fenster
unter **Hub-Update** „Neue Version … verfügbar“ – auf **Update installieren** klicken, der Hub lädt das
Update, prüft die Prüfsumme und startet neu. Einstellungen und Preise bleiben erhalten; die vorherige
Version liegt danach in `hub_alt\`.

## Funktionen

| Bereich | Was passiert |
|---|---|
| **Hub-Update** | Aktualisiert den Hub selbst aus den GitHub-Releases |
| **Exiled Exchange 2** | Installiert/startet den Preischecker (offizielles Release von Kvan7). Im Spiel: `Strg+D` |
| **Lootfilter (NeverSink)** | Holt NeverSinks Filter in gewählter Strictness/Style als „NeverSink Hub“ |
| **Wert-Filter** | Filter „Hub Wert“: dein NeverSink-Filter unverändert als Basis, dazu werden alle Items ab X Exalted (Preise von poe.ninja) extra groß und farbig hervorgehoben – auch wenn NeverSink sie ausblenden würde. Items mit bekanntem Preis unter X Exalted werden ausgeblendet (Stapel erst ab genug Gesamtwert sichtbar; Items ohne Preis bleiben wie bei NeverSink; abschaltbar mit `"valuefilter_hide_below": false`). Nicht-unique Amulette werden immer gezeigt (`"valuefilter_always_show": ["Amulets"]`, `[]` = aus). Button „Schnell-Update“, sonst alle 30 min automatisch |
| **Runeshape-Preise** | Expedition-Fenster „Runeshape Combinations“: Wert jeder Belohnung, bestes Rezept grün. `F8` an/aus, `F11` Debug-Bild |
| **Essence-Preise** | Maus auf ein Essence-Monster → Preis neben jeder Essence + Summe |

Lootfilter im Spiel einmal auswählen: *Optionen → Spiel → Item-Filter* → Reload-Knopf → „NeverSink Hub“
bzw. „Hub Wert“. Nach Updates reicht der Reload-Knopf.

Beim ersten Essence-Monster und beim ersten Öffnen der Runeshape Combinations lernt der Hub den
Fenstertitel als Bildvorlage (`hub_*_template.*`); danach erscheinen die Preise sehr schnell. Nach einem
Wechsel von Auflösung oder UI-Skalierung diese Dateien löschen, dann lernt er neu.

## Einstellungen & Fehlersuche

- `hub_settings.json` wird beim ersten Start angelegt (z. B. `"filter_strictness": "4-VERY-STRICT"`,
  `"essence_auto": false`, `"valuefilter_min_ex": 3`).
- Meldungen stehen in `hub_log.txt` (vom vorigen Start: `hub_log_vorher.txt`). Bei Problemen diese Datei
  schicken – sie enthält keine Passwörter, aber Pfade deines PCs.
- Preise: poe.ninja (PoE2-Economy-API), 30 Minuten zwischengespeichert.

## Für Entwickler

- Code: `hub\` (Python 3.12, Pakete aus `runtime\`: mss, numpy, opencv, rapidocr_onnxruntime, Pillow, pynput).
- Starter: `launcher.c` → `PoE2Hub.exe`
  (`x86_64-w64-mingw32-gcc -O2 -municode -mwindows -o PoE2Hub.exe launcher.c -lshell32 -lole32 -luuid`).
  Er nutzt `runtime\` neben der exe, sonst den Pfad aus `runtime_pfad.txt`.
- Release bauen: `python tools\release.py --repo BESITZER/Poe2Tools-Hub --version 0.5.1`
  → `dist\Poe2Tools-Hub-<v>.zip` (komplett), `dist\Poe2Tools-Hub-update-<v>.zip` + `.sha256` (nur `hub\`).
  Dann `gh release create v<v> dist\...` (Befehl gibt das Skript aus). Persönliche Dateien sind per
  `.gitignore` und Whitelist im Skript ausgeschlossen.

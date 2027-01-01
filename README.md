# Austria Outdoor: Daten

Niederschlagskarten (Neuschnee und Regen) und Schneestationen in Bayern für die App „Bergfenster“ (früher „Austria Outdoor“). Eine GitHub Action rechnet die Karten alle drei Stunden neu und holt die Stationen jede Stunde.

- `snow/index.json`: Zeiträume, Lauf der Prognose, Bildausschnitt, Farben
- `snow/day-<n>.png`, `snow/sum.png`: ein Bild je Kalendertag (0 bis 24 Uhr, Europe/Vienna) und die Summe; Neuschnee in cm pink, Regen in mm blau
- `snow/val-<n>.webp`, `snow/val-to-<n>.webp`, `snow/val-sum.webp`: Werte statt Farben je Tag, vom Beginn der Prognose bis zum Ende eines Tages und insgesamt
- Branch `stunden`: ein Bild je Stunde, 48 Stunden zurück gemessen (`m-…`), danach Prognose (`f-…`), dazu alle 3 Stunden eine Summe (gemessen bis jetzt `s-…`, Prognose `g-…`) und `index.json`. Immer nur ein Commit, wird stündlich ersetzt (`scripts/ablegen.sh`)
- `scripts/stunden.py`: rechnet die gemessenen Stunden und Summen
- `scripts/build.py`: rechnet die Bilder, `scripts/dem.npz`: Höhenmodell auf dem Bildraster
- `stationen/bayern.geojson`: acht Schneestationen in Bayern mit letztem Wert und Änderung über 24, 48 und 72 Stunden
- `stationen/<Nummer>.smet`, `stationen/<Nummer>-jahr.smet`: Schneehöhe (m) und Lufttemperatur (K) je Stunde, sieben Tage und 13 Monate, Zeiten in UTC
- `scripts/stationen.py`: holt die Stationen
- `.github/workflows/snowmap.yml`: der Zeitplan
- `docs/datenschutz.html`: Datenschutzerklärung der App, über GitHub Pages (Branch `main`, Ordner `/docs`) unter https://lk3d.github.io/austria-outdoor-data/datenschutz.html. Kopie von `public/datenschutz.html` aus dem App-Repo, nur dort ändern und hierher kopieren

## Quellen und Lizenzen

- Prognose: [GeoSphere Austria](https://data.hub.geosphere.at), Datensatz `nwp-v2-1h-1km`, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Die Bilder sind daraus berechnet (Summen, Neuschnee mit der Faustregel 1 mm = 1 cm, Schnee oder Regen mit dem Gelände verfeinert).
- Gemessener Niederschlag: [GeoSphere Austria](https://data.hub.geosphere.at), Datensatz `inca-v1-1h-1km` (Messstationen und Wetterradar), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Ob Schnee oder Regen, ist daraus mit Temperatur und Höhenmodell berechnet.
- Ersatzweg, wenn der Data Hub nicht antwortet: derselbe Lauf aus dem [offenen Archiv von Open-Meteo.com](https://registry.opendata.aws/open-meteo/) auf AWS (`data_run/geosphere_claef_austria`), ebenfalls [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). In `snow/index.json` steht dann `"via": "Open-Meteo"`.
- Schneestationen: Datenquelle: Bayerisches Landesamt für Umwelt, [www.lfu.bayern.de](https://www.lfu.bayern.de), Gewässerkundlicher Dienst Bayern ([gkd.bayern.de](https://www.gkd.bayern.de/de/meteo/schnee)), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), in ein anderes Format gebracht.
- Höhenmodell: [Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) (Mapzen, AWS): © offene Daten Österreichs – Digitales Geländemodell (DGM); EU-DEM; SRTM, GMTED2010 (USGS); ETOPO1 (NOAA).
- Skript: MIT.

Keine amtliche Prognose, keine Gewähr.

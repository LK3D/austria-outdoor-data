# Austria Outdoor: Daten

Niederschlagskarten (Neuschnee und Regen) für die App „Austria Outdoor“. Eine GitHub Action rechnet sie alle drei Stunden neu.

- `snow/index.json`: Zeiträume, Lauf der Prognose, Bildausschnitt, Farben
- `snow/day-<n>.png`, `snow/sum.png`: ein Bild je Kalendertag (0 bis 24 Uhr, Europe/Vienna) und die Summe; Neuschnee in cm pink, Regen in mm blau
- `snow/val-<n>.webp`, `snow/val-to-<n>.webp`, `snow/val-sum.webp`: Werte statt Farben je Tag, vom Beginn der Prognose bis zum Ende eines Tages und insgesamt
- `scripts/build.py`: rechnet die Bilder, `scripts/dem.npz`: Höhenmodell auf dem Bildraster
- `.github/workflows/snowmap.yml`: der Zeitplan

## Quellen und Lizenzen

- Prognose: [GeoSphere Austria](https://data.hub.geosphere.at), Datensatz `nwp-v2-1h-1km`, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Die Bilder sind daraus berechnet (Summen, Neuschnee mit der Faustregel 1 mm = 1 cm, Schnee oder Regen mit dem Gelände verfeinert).
- Ersatzweg, wenn der Data Hub nicht antwortet: derselbe Lauf aus dem [offenen Archiv von Open-Meteo.com](https://registry.opendata.aws/open-meteo/) auf AWS (`data_run/geosphere_claef_austria`), ebenfalls [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). In `snow/index.json` steht dann `"via": "Open-Meteo"`.
- Höhenmodell: [Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) (Mapzen, AWS): © offene Daten Österreichs – Digitales Geländemodell (DGM); EU-DEM; SRTM, GMTED2010 (USGS); ETOPO1 (NOAA).
- Skript: MIT.

Keine amtliche Prognose, keine Gewähr.

#!/usr/bin/env python3
"""Neuschnee- und Niederschlagskarten für Austria Outdoor.

Holt die stündliche Prognose (Niederschlag `tp`, Regen `rain`, Schneefallgrenze `snowlmt`) aus dem 1-km-Modell von GeoSphere Austria
(Data Hub, nwp-v2-1h-1km, CC BY 4.0), summiert sie je Kalendertag (0 bis 24 Uhr, Europe/Vienna),
vom Beginn der Prognose bis zum Ende jedes Tages („Gesamt bis …“) und über den ganzen Zeitraum. Schreibt je Zeitraum ein Wertebild,
für ältere App-Versionen dazu ein PNG-Bild (Neuschnee pink, Regen blau), und eine index.json in den Zielordner.

Gelände: Das Modell kennt je 1-km-Zelle nur eine mittlere Höhe. Für das Bild wird der Schneeanteil je Stunde mit einem
feineren Höhenmodell (Terrain Tiles, rund 500 m) nachgeführt: liegt ein Bildpunkt tiefer als seine Zelle, fällt dort mehr Regen,
liegt er höher, mehr Schnee. So bleibt der Talboden blau, während der Hang darüber pink wird. Die Mengen des Modells bleiben
im Mittel erhalten. Das Höhenmodell wird einmal geholt und neben diesem Skript abgelegt (dem.npz, rund 1,8 MB).

Dazu Bilder für die zwei Regler der App (1 km, zweiter Ordner, Namen in prognose.json): eines je Stunde und alle 3 Stunden die Summe
vom Beginn bis dahin. Das Gemessene davor und die gemeinsame index.json macht stunden.py.

Aufruf:  python3 build.py <Zielordner> [<Ordner der Stundenbilder>]        (braucht: pip install netCDF4 numpy pillow omfiles)
Läuft alle 3 Stunden per GitHub Action im öffentlichen Daten-Repo (siehe workflow.yml und README.md).
Antwortet der Data Hub nicht, kommt derselbe Lauf aus dem offenen Archiv von Open-Meteo (load_archive).
Abrufe: rund 60 je Lauf (Grenze des Data Hub: 240 je Stunde und 1 Mio. Datenpunkte je Abruf).
"""
import datetime as dt, io, json, math, os, re, sys, tempfile, time, urllib.error, urllib.request
from zoneinfo import ZoneInfo
import netCDF4, numpy as np
from PIL import Image

API = 'https://dataset.api.hub.geosphere.at/v1/grid/forecast/nwp-v2-1h-1km'
UA = 'austria-outdoor-snowmap/1 (+https://github.com/LK3D/austria-outdoor-data)'
BBOX = (46.05, 8.76, 50.72, 17.36)  # Süd, West, Nord, Ost: Österreich, Bayern und Südtirol mit Rand. Mit CHUNK = 3 sind das 995.000 Datenpunkte, mehr geht nicht in einen Abruf
PARS = {'precip': 'tp', 'rain': 'rain', 'lim': 'snowlmt'}  # Niederschlag und Regen in kg/m² in der letzten Stunde, Schneefallgrenze in m
# Dieselben Läufe im offenen Archiv von Open-Meteo (AWS Open Data, CC BY 4.0), dort heißt das Modell C-LAEF. Eine Datei je Größe und Lauf
ARCHIVE = 'https://openmeteo.s3.amazonaws.com/data_run/geosphere_claef_austria'
ARCHIVE_PARS = {'precip': 'precipitation', 'rain': 'rain', 'lim': 'snowfall_height'}
# Schnee ist alles, was nicht als Regen fällt (tp − rain). Nicht `sf` nehmen: Das Modell führt Schneeflocken und Graupel getrennt, und
# `sf` enthält nur die Flocken. Der Rest galt bis 24.12.2026 als Regen, auch bei −5 °C noch ein Viertel des Niederschlags.
DEM = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'  # Terrain Tiles (Mapzen, AWS Open Data)
DEM_Z = 9      # Kachelstufe des Höhenmodells (rund 200 m je Punkt), wird auf das Bildraster gemittelt
MELT = 400     # m: Höhenspanne, über die Schnee in Regen übergeht (Schmelzschicht)
LIM_UP = 60    # m: im Modell fällt im Mittel rund 60 m über seiner Schneefallgrenze halb Schnee, halb Regen (am Lauf 23.12.2026 nachgemessen)
# Eine Karte für beides: Neuschnee in cm (pink), sonst Regen in mm (blau). 1 kg/m² Schneefall ≈ 1 cm Neuschnee (Faustregel 1:10).
# Fällt beides (erst Regen, dann Schnee oder umgekehrt), geht der Neuschnee vor, sobald er mindestens 1 cm und ein Fünftel des
# Niederschlags ausmacht. Vorher gewann die größere Zahl: 20 cm Neuschnee verschwanden unter 45 mm Regen.
SNOW_CM, SNOW_PART = 1, 0.2
STOPS = [1, 5, 10, 20, 40, 70]          # Stützstellen der Farbverläufe (cm bzw. mm), darunter läuft die Deckkraft aus
SNOW = ['#ffe3f1', '#fbb1d6', '#f074b4', '#d63a93', '#a4197a', '#5e0f5c']
RAIN = ['#dcedfb', '#a9d3f5', '#62aee9', '#2f83d3', '#1c5aa8', '#123a73']
MIN = 0.5      # unter diesem Wert durchsichtig
SHADES = 16    # Farbstufen je Art im Bild (Palette); die App zeichnet das Bild weich interpoliert
SCALE = 2      # Bildpunkte je Gitterpunkt (1 km): 2 = rund 500 m, damit Täler und Hänge getrennt bleiben
ALPHA = 215
# Wertebilder für die App ab 1.1: ein Graustufenbild je Zeitraum, die App färbt selbst (klare Stufen, hell/dunkel) und liest Zahlen ab.
# Code 0 = nichts, 1..VAL_N = Neuschnee, VAL_N+1..2*VAL_N = Regen; Wert = (k / VAL_N)² * VAL_MAX in cm bzw. mm (unten fein, oben grob).
VAL_N, VAL_MAX = 63, 200
# Dasselbe für eine einzelne Stunde: feiner, weil dort schon 0,1 mm zählen. NO_DATA = hier gibt es keinen Wert (nur bei Gemessenem, stunden.py)
HOUR_N, HOUR_MAX, NO_DATA = 100, 80, 255
SUM_STEP = 3   # Stunden zwischen zwei Summen am Regler, gezählt ab Mitternacht Ortszeit
HOURS_AT = '../../stunden/'  # wo die Stundenbilder liegen, von der Adresse dieser index.json aus: eigener Branch „stunden“ (workflow.yml)
FADE = 32      # Breite des auslaufenden Rands in Bildpunkten (16 km), beginnt außerhalb der drei Länder
TZ = ZoneInfo('Europe/Vienna')
MIN_HOURS = 6  # angebrochene Tage am Anfang und Ende der Prognose nur zeigen, wenn mindestens so viele Stunden davon da sind
CHUNK = 3      # Stunden je Abruf (Grenze 1 Mio. Datenpunkte)
HUB_MAX = 25 * 60  # s: so lange darf der Data Hub für einen Lauf insgesamt brauchen (am 23./24.12.2026 waren es 4 bis 26 Minuten), danach das Archiv
UTC = dt.timezone.utc


def get(url, patience=5 * 60):
    """Abruf mit Geduld: Der Data Hub lehnt Verbindungen zeitweise minutenlang ab. Bis zu patience Sekunden weiter versuchen,
    mit wachsender Pause bis 60 s."""
    end, k = time.monotonic() + patience, 0
    while True:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=60) as r:
                return r.read()
        except Exception as e:  # Netzfehler oder Drosselung
            if isinstance(e, urllib.error.HTTPError) and e.code in (400, 404, 422):
                raise  # falsche Anfrage, Warten hilft nicht
            k += 1
            wait = min(60, 5 * 2 ** (k - 1))
            if time.monotonic() + wait > end:
                raise
            print(f'Versuch {k} fehlgeschlagen ({e}), weiter in {wait} s', flush=True)
            time.sleep(wait)


def windows(times):
    """Stunden (UTC, Ende des jeweiligen Stundenwerts) → Kalendertage [(von, bis, teilweise)], Mitternacht bis Mitternacht Ortszeit.
    Ein Stundenwert mit Zeit t gehört zum Fenster, wenn von < t <= bis."""
    if not times:
        return []
    first = times[0] - dt.timedelta(hours=1)
    start = first.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    while start.astimezone(UTC) < times[-1]:
        # mit Wanduhr rechnen: bei der Zeitumstellung hat der Tag 23 oder 25 Stunden
        nxt = (start.replace(tzinfo=None) + dt.timedelta(days=1)).replace(tzinfo=TZ)
        a, b = max(start.astimezone(UTC), first), min(nxt.astimezone(UTC), times[-1])
        if sum(1 for t in times if a < t <= b) >= MIN_HOURS:
            out.append((a, b, a > start.astimezone(UTC) or b < nxt.astimezone(UTC)))
        start = nxt
    return out


def shade(v):
    """Wert → Farbstufe 0 (durchsichtig) bis SHADES; logarithmisch zwischen MIN und der letzten Stützstelle"""
    x = np.log(np.maximum(v, 1e-6) / MIN) / math.log(STOPS[-1] / MIN)
    return np.where(v < MIN, 0, np.clip(np.ceil(x * SHADES), 1, SHADES)).astype(np.uint8)


def palette():
    """Palette: 0 durchsichtig, 1..SHADES Schnee, SHADES+1..2*SHADES Regen → (RGB-Liste, Alpha-Bytes)"""
    rgb = lambda c: [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    xs = [math.log(x / MIN) / math.log(STOPS[-1] / MIN) for x in STOPS]
    pal, alpha = [0, 0, 0], [0]
    for cols in (SNOW, RAIN):
        C = np.array([rgb(c) for c in cols], float)
        for k in range(1, SHADES + 1):
            x = (k - 0.5) / SHADES
            pal += [int(round(np.interp(x, xs, C[:, q]))) for q in range(3)]
            alpha.append(int(round(ALPHA * min(1, 0.45 + 0.55 * x / xs[1]))))  # bis zur zweiten Stützstelle (5) blendet die Farbe ein
    return pal, bytes(alpha)


def mercator_rows(lat, n):
    """Lage von n Bildzeilen im Gitter (als Bruchteil-Index), die in Web-Mercator gleichmäßig von Nord nach Süd liegen.
    Die Karte streckt ein Bild zwischen seinen Ecken linear in Mercator; ohne Umrechnung läge die Bildmitte rund 5 km daneben."""
    m = lambda p: math.log(math.tan(math.pi / 4 + math.radians(p) / 2))
    half = abs(float(lat[1] - lat[0])) / 2
    north, south = float(lat.max()) + half, float(lat.min()) - half
    ys = m(north) + (m(south) - m(north)) * (np.arange(n) + 0.5) / n
    lats = np.degrees(2 * np.arctan(np.exp(ys)) - math.pi / 2)
    return np.clip((lats - lat[0]) / (lat[-1] - lat[0]) * (len(lat) - 1), 0, len(lat) - 1)


def resample(a, lat):
    """Gitterwerte → Bildraster: Zeilen in Mercator-Lage, doppelte Auflösung, bilinear (weiche Kanten statt Kästchen)"""
    ny, nx = a.shape[0] * SCALE, a.shape[1] * SCALE
    r = mercator_rows(lat, ny)
    c = np.clip((np.arange(nx) + 0.5) / SCALE - 0.5, 0, a.shape[1] - 1)
    r0, c0 = np.minimum(r.astype(int), a.shape[0] - 2), np.minimum(c.astype(int), a.shape[1] - 2)
    fr, fc = (r - r0)[:, None], (c - c0)[None, :]
    A = a[r0][:, c0] * (1 - fc) + a[r0][:, c0 + 1] * fc
    B = a[r0 + 1][:, c0] * (1 - fc) + a[r0 + 1][:, c0 + 1] * fc
    return A * (1 - fr) + B * fr


def load_dem(bbox, nx, ny, cache):
    """Höhenmodell auf dem Bildraster (ny × nx, Zeilen in Mercator-Lage wie das Bild). bbox = (West, Süd, Ost, Nord) des Bildes.
    Die Kacheln sind selbst in Mercator, deshalb genügt Ausschneiden und Mitteln. Ergebnis liegt in cache (npz), solange Raster und Ausschnitt gleich bleiben."""
    key = json.dumps([[round(v, 5) for v in bbox], nx, ny, DEM_Z])
    try:
        z = np.load(cache)
        if str(z['key']) == key:
            return z['dem'].astype(np.float32)
    except Exception:
        pass
    w, s, e, n = bbox
    my = lambda lat: (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2 ** DEM_Z
    mx = lambda lon: (lon + 180) / 360 * 2 ** DEM_Z
    x0, x1, y0, y1 = mx(w), mx(e), my(n), my(s)
    tx0, tx1, ty0, ty1 = int(x0), int(x1), int(y0), int(y1)
    M = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256), np.float32)
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            a = np.asarray(Image.open(io.BytesIO(get(DEM.format(z=DEM_Z, x=tx, y=ty)))).convert('RGB'), np.float32)
            M[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
    box = ((x0 - tx0) * 256, (y0 - ty0) * 256, (x1 - tx0) * 256, (y1 - ty0) * 256)
    dem = np.asarray(Image.fromarray(M, 'F').resize((nx, ny), Image.BOX, box=box), np.float32)
    np.savez_compressed(cache, key=key, dem=np.round(dem).astype(np.int16))
    print('Höhenmodell geladen:', (tx1 - tx0 + 1) * (ty1 - ty0 + 1), 'Kacheln', flush=True)
    return dem


def shows_snow(sn, rain):
    """Zeigt der Bildpunkt Neuschnee (sonst Regen)? sn in cm, rain in mm, Summen des Zeitraums"""
    return (sn >= rain) | ((sn >= SNOW_CM) & (sn >= SNOW_PART * (sn + rain)))


def snow_share(pr, ra, lim, dem, cell):
    """Anteil des Niederschlags, der an jedem Bildpunkt als Schnee fällt (0 bis 1).
    pr, ra, lim = Modellfelder der Stunde (Niederschlag, Regen, Schneefallgrenze) auf dem Bildraster, dem = feine Höhe, cell = Höhe der Modellzelle (geglättetes dem).
    Der Schneeanteil des Modells sagt, wie hoch die Zelle über der Mitte der Schmelzschicht liegt; der Bildpunkt wird um seinen
    Höhenunterschied zur Zelle verschoben. Meldet das Modell nur Schnee oder nur Regen, gibt die Schneefallgrenze den Abstand an."""
    f = np.clip(1 - ra / np.maximum(pr, 1e-3), 0, 1)
    h = (f - 0.5) * MELT
    above = cell - (lim + LIM_UP)
    h = np.where(f > 0.98, np.maximum(h, above), np.where(f < 0.02, np.minimum(h, above), h))
    return np.clip((h + dem - cell) / MELT + 0.5, 0, 1)


def cell_height(dem):
    """Höhe der 1-km-Zellen auf dem Bildraster: feines Höhenmodell blockweise gemittelt und wieder weich vergrößert"""
    ny, nx = dem.shape
    small = Image.fromarray(dem, 'F').resize((nx // SCALE, ny // SCALE), Image.BOX)
    return np.asarray(small.resize((nx, ny), Image.BILINEAR), np.float32)


def faded(sn, rain):
    """Zum Bildrand hin auslaufen lassen, damit die Karte nicht mit einer harten Kante endet"""
    ny, nx = sn.shape
    edge = np.minimum.outer(np.minimum(np.arange(ny), np.arange(ny)[::-1]), np.minimum(np.arange(nx), np.arange(nx)[::-1]))
    fade = np.clip(edge / FADE, 0, 1)
    return sn * fade, rain * fade


def maxima(sn, rain):
    """Größte gezeigte Werte: maxSnow in cm, maxRain in mm"""
    sn, rain = faded(sn, rain)
    is_snow = shows_snow(sn, rain)
    return {'maxSnow': round(float(np.where(is_snow, sn, 0).max()), 1), 'maxRain': round(float(np.where(is_snow, 0, rain).max()), 1)}


def write_png(sn, rain, path):
    """Ein Bild für Regen und Schnee aus den Summen auf dem Bildraster"""
    sn, rain = faded(sn, rain)
    is_snow = shows_snow(sn, rain)
    idx = np.where(is_snow, shade(sn), np.where(shade(rain) > 0, shade(rain) + SHADES, 0)).astype(np.uint8)
    im = Image.fromarray(idx, 'P')
    pal, alpha = palette()
    im.putpalette(pal + [0] * (768 - len(pal)))
    im.save(path, optimize=True, transparency=alpha)


def write_codes(v, is_snow, path, n, top, low, gap=None):
    """Werte statt Farben (siehe VAL_N), verlustfrei als WebP. low = ab hier zählt ein Wert, gap = Bildpunkte ohne Daten"""
    k = np.clip(np.round(np.sqrt(np.clip(v, 0, top) / top) * n), 1, n)
    code = np.where(v < low, 0, np.where(is_snow, k, k + n)).astype(np.uint8)
    if gap is not None:
        code[gap] = NO_DATA
    Image.fromarray(code, 'L').convert('RGB').save(path, 'WEBP', lossless=True, quality=100, method=6, exact=True)


def write_values(sn, rain, path, gap=None):
    """Neuschnee oder Regen je Bildpunkt, Summe eines Zeitraums"""
    is_snow = shows_snow(sn, rain)
    write_codes(np.where(is_snow, sn, rain), is_snow, path, VAL_N, VAL_MAX, MIN, gap)


def small(a):
    """Halbe Auflösung (1 km): Ein Regler lädt viele Bilder"""
    return a.reshape(a.shape[0] // SCALE, SCALE, a.shape[1] // SCALE, SCALE).mean((1, 3))


def small_gap(gap):
    return None if gap is None else small(gap.astype(np.float32)) > 0.5


def sum_stop(t):
    """Hält der Regler der Summen zu dieser Zeit? 0, 3, 6 … 21 Uhr Ortszeit"""
    return t.astimezone(TZ).hour % SUM_STEP == 0


def write_sum(sn, rain, path, gap=None):
    """Summe für den Regler, gleiche Werte wie write_values → größte Werte"""
    write_values(small(sn), small(rain), path, small_gap(gap))
    return maxima(sn, rain) if gap is None else maxima(np.where(gap, 0, sn), np.where(gap, 0, rain))


def write_hour(sn, rain, path, gap=None):
    """Eine Stunde, das größere von Schnee und Regen: In einer Stunde fällt selten beides"""
    sn, rain = small(sn), small(rain)
    # Die Menge ist die ganze der Stunde: Im Schmelzbereich halb Schnee, halb Regen sähe sonst wie ein trockener Streifen zwischen beiden aus
    write_codes(sn + rain, sn >= rain, path, HOUR_N, HOUR_MAX, 0.1, small_gap(gap))


def load_hub(done):
    """Neuester Lauf vom Data Hub der GeoSphere, None = nicht neuer als der schon verarbeitete (done)"""
    end = time.monotonic() + HUB_MAX
    meta = json.loads(get(API + '/metadata'))
    run = dt.datetime.fromisoformat(meta['last_forecast_reftime'])
    if done and run <= dt.datetime.fromisoformat(done):  # älter: Das Archiv war beim letzten Mal schon weiter
        return None
    n = int(meta['forecast_length'])
    s, w, nn, e = BBOX
    data, times, lat, lon = {k: [] for k in PARS}, [], None, None
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(1, n, CHUNK):
            a, b = run + dt.timedelta(hours=i), run + dt.timedelta(hours=min(i + CHUNK - 1, n - 1))
            for kind, par in PARS.items():
                if time.monotonic() > end:
                    raise TimeoutError(f'nach {HUB_MAX // 60} Minuten erst bis Stunde {i - 1}')
                url = f'{API}?parameters={par}&bbox={s},{w},{nn},{e}&output_format=netcdf&forecast_offset=0&start={a:%Y-%m-%dT%H:%M}&end={b:%Y-%m-%dT%H:%M}'
                fn = os.path.join(tmp, 'x.nc')
                with open(fn, 'wb') as f:
                    f.write(get(url))
                ds = netCDF4.Dataset(fn)
                tv = ds['time']
                ts = [dt.datetime(*t.timetuple()[:6], tzinfo=UTC) for t in netCDF4.num2date(tv[:], tv.units)]
                v = np.ma.filled(ds[par][:], 0).astype(np.float32)
                lat, lon = np.array(ds['lat'][:]), np.array(ds['lon'][:])
                ds.close()
                data[kind].extend(np.maximum(v[k], 0) for k in range(len(ts)))
                if kind == 'precip':
                    times.extend(ts)
                time.sleep(0.3)
            print('geladen bis', b.isoformat(), flush=True)
    return run, times, {k: np.array(v) for k, v in data.items()}, lat, lon, None


def load_archive(done):
    """Neuester Lauf aus dem Archiv von Open-Meteo, None = nicht neuer als der schon verarbeitete (done)"""
    import omfiles  # erst hier: Fehlt das Paket oder passt es nicht mehr, geht der Weg über den Data Hub trotzdem
    meta = json.loads(get(f'{ARCHIVE}/latest.json'))
    run = dt.datetime.fromisoformat(meta['reference_time'])
    if done and run <= dt.datetime.fromisoformat(done):
        return None
    allt = [dt.datetime.fromisoformat(t) for t in meta['valid_times']]
    use = [i for i, t in enumerate(allt) if t > run]  # Summen beginnen mit der ersten Stunde nach dem Start des Laufs
    if [allt[i] for i in use] != [run + dt.timedelta(hours=k + 1) for k in range(len(use))] or len(use) < 48:
        raise ValueError('Archiv: Stunden fehlen')
    # Eckpunkte des Gitters: BBOX[Süd, West, Nord, Ost] in crs_wkt
    s0, w0, n0, e0 = map(float, re.search(r'BBOX\[([^\]]+)\]', meta['crs_wkt']).group(1).split(','))
    s, w, n, e = BBOX
    data = {}
    with tempfile.TemporaryDirectory() as tmp:
        for kind, name in ARCHIVE_PARS.items():
            fn = os.path.join(tmp, 'x.om')
            with open(fn, 'wb') as f:
                f.write(get(f'{ARCHIVE}/{run:%Y/%m/%d/%H%M}Z/{name}.om'))
            om = omfiles.OmFileReader(fn)
            lat, lon = np.linspace(s0, n0, om.shape[0]), np.linspace(w0, e0, om.shape[1])
            y, x = np.where((lat >= s) & (lat <= n))[0], np.where((lon >= w) & (lon <= e))[0]
            v = np.moveaxis(om[int(y[0]):int(y[-1]) + 1, int(x[0]):int(x[-1]) + 1, :], 2, 0)[use]
            om.close()
            # Fehlt ein Wert, ist die Datei nicht vollständig: lieber die alte Karte behalten als eine mit Löchern zeigen
            if kind != 'lim' and np.isnan(v).any():
                raise ValueError(f'Archiv: Lücken in {name}')
            data[kind] = np.maximum(np.nan_to_num(v), 0).astype(np.float32)
            print('geladen:', name, 'aus dem Archiv', flush=True)
    return run, [allt[i] for i in use], data, lat[y], lon[x], 'Open-Meteo'


def load_run(done=None):
    """Neuesten Lauf laden → (Lauf, Stunden, Felder, Breiten, Längen, Umweg); gibt es nichts Neueres als done, None.
    Zuerst der Data Hub. Antwortet er nicht, das Archiv (23./24.12.2026: 13 von 45 Kartenläufen scheiterten am Data Hub, der
    fehlende Lauf lag vollständig im Archiv). Scheitern beide, bleibt die alte Karte stehen und der Lauf ist rot."""
    try:
        return load_hub(done)
    except Exception as e:
        print(f'Data Hub: {e!r}. Weiter mit dem Archiv von Open-Meteo', flush=True)
    return load_archive(done)


def main(out, hours=None):
    os.makedirs(out, exist_ok=True)
    if hours:
        os.makedirs(hours, exist_ok=True)
    old = None
    try:
        old = json.load(open(os.path.join(out, 'index.json')))
    except Exception:
        pass
    if hours and not os.path.exists(os.path.join(hours, 'prognose.json')):
        old = None  # noch keine Bilder für die Regler: den Lauf noch einmal rechnen
    got = load_run(old.get('run') if old and '--force' not in sys.argv else None)  # rund 60 Abrufe, einige Minuten
    if not got:
        print('Kein neuerer Lauf als', old['run'], 'da, nichts zu tun')
        return
    run, times, data, lat, lon, via = got
    iso = lambda t: t.astimezone(UTC).strftime('%Y-%m-%dT%H:%MZ')
    half = lambda A: abs(float(A[1] - A[0])) / 2
    bbox = [round(float(lon.min()) - half(lon), 5), round(float(lat.min()) - half(lat), 5), round(float(lon.max()) + half(lon), 5), round(float(lat.max()) + half(lat), 5)]
    ny, nx = len(lat) * SCALE, len(lon) * SCALE
    dem = load_dem(bbox, nx, ny, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dem.npz'))
    # Je Stunde auf dem feinen Raster in Schnee und Regen teilen, in den Kalendertag und in die Summe seit Beginn zählen.
    # Die Summe wird am Ende jedes Tages geschrieben („Gesamt bis …“). Für den ersten Tag wäre sie derselbe wie der Tag.
    wins, begin = windows(times), times[0] - dt.timedelta(hours=1)
    zero = lambda: [np.zeros((ny, nx), np.float32), np.zeros((ny, nx), np.float32)]
    acc, total = [zero() for _ in wins], zero()
    ends = {b: i for i, (a, b, _) in enumerate(wins) if a > begin and b < times[-1]}
    upto, single, stops = {}, [], []
    cell = cell_height(dem)
    for k, t in enumerate(times):
        pr = resample(data['precip'][k], lat)
        share = np.zeros_like(pr)
        if pr.any():
            share = snow_share(pr, resample(data['rain'][k], lat), resample(data['lim'][k], lat), dem, cell)
            for sums in [acc[i] for i, (a, b, _) in enumerate(wins) if a < t <= b] + [total]:
                sums[0] += pr * share
                sums[1] += pr * (1 - share)
        if hours:
            single.append({'t': iso(t), 'val': f'f-{run:%m%d%H}-{t:%m%d%H}.webp'})
            write_hour(pr * share, pr * (1 - share), os.path.join(hours, single[-1]['val']))
            if sum_stop(t) or t == times[-1]:
                f = f'g-{run:%m%d%H}-{t:%m%d%H}.webp'
                stops.append({'from': iso(begin), 'to': iso(t), 'val': f, **write_sum(*total, os.path.join(hours, f))})
        if t in ends:
            i = ends[t]
            upto[i] = {'from': iso(begin), 'to': iso(t), 'val': f'val-to-{i}.webp', **maxima(*total)}
            write_values(*total, os.path.join(out, upto[i]['val']))
    days = []
    for i, (a, b, part) in enumerate(wins):
        d = {'from': iso(a), 'to': iso(b), 'partial': part, 'img': f'day-{i}.png', 'val': f'val-{i}.webp', **maxima(*acc[i])}
        write_png(*acc[i], os.path.join(out, d['img']))
        write_values(*acc[i], os.path.join(out, d['val']))
        days.append(d)
    whole = {'from': iso(begin), 'to': iso(times[-1]), 'img': 'sum.png', 'val': 'val-sum.webp', **maxima(*total)}
    write_png(*total, os.path.join(out, whole['img']))
    write_values(*total, os.path.join(out, whole['val']))
    keep = {d.get(k) for d in [*days, *upto.values(), whole] for k in ('img', 'val')}
    for f in os.listdir(out):  # Bilder früherer Läufe entfernen
        if f.endswith(('.png', '.webp')) and f not in keep:
            os.remove(os.path.join(out, f))
    source = 'GeoSphere Austria, nwp-v2-1h-1km' + (', über das Archiv von Open-Meteo.com' if via else '') + ', CC BY 4.0; Gelände: Terrain Tiles (Mapzen, AWS)'
    idx = {'v': 1, 'run': run.isoformat(), 'made': iso(dt.datetime.now(UTC)), 'source': source, **({'via': via} if via else {}),
           'bbox': bbox,
           'stops': STOPS, 'snow': SNOW, 'rain': RAIN, 'val': {'n': VAL_N, 'max': VAL_MAX}, **({'hours': HOURS_AT} if hours else {}), 'days': days, 'upto': list(upto.values()), 'sum': whole}
    json.dump(idx, open(os.path.join(out, 'index.json'), 'w'), indent=1)
    if hours:  # zuletzt: Nennt die Liste ein Bild, liegt es schon da
        json.dump({'run': run.isoformat(), **({'via': via} if via else {}), 'bbox': bbox, 'hours': single, 'sums': stops}, open(os.path.join(hours, 'prognose.json'), 'w'), indent=1)
    print('fertig:', len(days), 'Tage, Lauf', run.isoformat())


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    main(args[0] if args else 'snow', args[1] if len(args) > 1 else None)

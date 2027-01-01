#!/usr/bin/env python3
"""Gemessener Niederschlag je Stunde für den Regler „Stündlich“ der Niederschlagskarte, dazu die Tagessumme von gestern.

Quelle ist INCA von GeoSphere Austria (Data Hub, inca-v1-1h-1km, CC BY 4.0): Messstationen und Wetterradar, zusammengerechnet auf ein
1-km-Raster, jede Stunde neu. Ob es als Schnee oder Regen fiel, sagt das Radar nicht. Das rechnet das Skript aus der Temperatur der
Stunde und der Höhe des Bildpunkts, mit derselben Formel wie die Vorhersage der App (snowShare in src/data/newsnow.js).

Schreibt m-<Zeit>.webp je Stunde, gestern-<Datum>.webp und index.json; die Stunden der Prognose stehen in prognose.json (build.py).
Rohwerte der letzten Tage bleiben in einem eigenen Ordner (in der Action über actions/cache), jeder Lauf holt nur, was fehlt, und die
letzten drei Stunden neu, falls die GeoSphere sie noch nachbessert. --neu zeichnet auch fertige Bilder noch einmal.

Aufruf:  python3 stunden.py <Ordner der Stundenbilder> <Ordner der Rohwerte> [--bis 2026-12-23T01:00] [--neu]
"""
import datetime as dt, glob, json, os, sys, tempfile, time
import netCDF4, numpy as np
import build as B

API = 'https://dataset.api.hub.geosphere.at/v1/grid/historical/inca-v1-1h-1km'
BACK = 48       # so viele Stunden zeigt der Regler zurück
AGAIN = 3       # so viele der letzten Stunden immer neu holen
CHUNK = 3       # Stunden je Abruf und Größe: 401 × 701 Punkte × 3 = 843.000, erlaubt ist 1 Mio.
AREA = '45.76,8.09,49.49,17.75'  # das ganze INCA-Gebiet: Österreich, Südtirol, Bayern bis etwa Nürnberg
PATIENCE = 120  # s Geduld je Abruf. Kommt nichts, bleiben die alten Bilder, und eine Stunde später geht es weiter
MELT, WIDTH, WET = 1, 0.5, 0.0055  # wie in src/data/newsnow.js: halb Schnee, halb Regen bei +1 °C; Abkühlung je m bei Niederschlag
UTC = dt.timezone.utc
H = dt.timedelta(hours=1)
iso = lambda t: t.astimezone(UTC).strftime('%Y-%m-%dT%H:%MZ')
name = lambda t: f'{t:%Y%m%d%H}'


def fetch(a, b, raw):
    """Stunden a bis b (Ende der Stunde) holen und als Rohwerte ablegen: Niederschlag in 0,01 mm, Temperatur in 0,1 °C"""
    got = {}
    with tempfile.TemporaryDirectory() as tmp:
        for par in ('RR', 'T2M'):
            fn = os.path.join(tmp, par + '.nc')
            with open(fn, 'wb') as f:
                f.write(B.get(f'{API}?parameters={par}&start={a:%Y-%m-%dT%H:%M}&end={b:%Y-%m-%dT%H:%M}&bbox={AREA}&output_format=netcdf', PATIENCE))
            ds = netCDF4.Dataset(fn)
            grid = os.path.join(raw, 'gitter.npz')
            if not os.path.exists(grid):
                np.savez_compressed(grid, lat=np.array(ds['lat'][:]), lon=np.array(ds['lon'][:]))
            for i, t in enumerate(netCDF4.num2date(ds['time'][:], ds['time'].units)):
                got.setdefault(dt.datetime(*t.timetuple()[:6], tzinfo=UTC), {})[par] = np.ma.filled(ds[par][i].astype(np.float32), np.nan)
            ds.close()
            time.sleep(0.3)
    n = 0
    for t, d in got.items():
        # Eine Stunde mit Lücken ist noch nicht fertig: beim nächsten Mal wieder versuchen, statt „trocken“ zu zeigen
        if len(d) == 2 and not np.isnan(d['RR']).any() and not np.isnan(d['T2M']).any():
            np.savez_compressed(os.path.join(raw, name(t) + '.npz'), rr=np.round(np.maximum(d['RR'], 0) * 100).astype(np.uint16), t2=np.round(d['T2M'] * 10).astype(np.int16))
            n += 1
    return n


class Raster:
    """Umrechnung vom INCA-Gitter (Lambert) auf das Bildraster der Prognosekarte (Längen gleichmäßig, Zeilen in Mercator-Lage)"""

    def __init__(self, bbox, nx, ny, lat, lon):
        w, s, e, n = bbox
        m = lambda p: np.log(np.tan(np.pi / 4 + np.radians(p) / 2))
        X = w + (np.arange(nx) + 0.5) / nx * (e - w)
        Y = np.degrees(2 * np.arctan(np.exp(m(n) + (m(s) - m(n)) * (np.arange(ny) + 0.5) / ny)) - np.pi / 2)
        # Zeile und Spalte als Polynom von Länge und Breite, an den mitgelieferten Koordinaten angepasst: spart eine Projektionsbibliothek
        T = lambda lo, la: np.stack([((lo - 13) / 5) ** i * ((la - 47.6) / 2) ** j for i in range(6) for j in range(6 - i)], -1)
        A = T(lon[::8, ::8].ravel().astype(float), lat[::8, ::8].ravel().astype(float))
        jj, ii = np.meshgrid(np.arange(lat.shape[1])[::8], np.arange(lat.shape[0])[::8])
        full = T(*np.meshgrid(X, Y))
        out = []
        for target in (ii, jj):
            c = np.linalg.lstsq(A, target.ravel().astype(float), rcond=None)[0]
            err = np.abs(A @ c - target.ravel()).max()
            if err > 0.1:
                raise ValueError(f'Lage ungenau: {err:.2f} Zellen')
            out.append(full @ c)
        r, c = out
        self.gap = (r < 0) | (c < 0) | (r > lat.shape[0] - 1) | (c > lat.shape[1] - 1)
        r, c = np.clip(r, 0, lat.shape[0] - 1), np.clip(c, 0, lat.shape[1] - 1)
        self.r, self.c = np.minimum(r.astype(int), lat.shape[0] - 2), np.minimum(c.astype(int), lat.shape[1] - 2)
        self.fr, self.fc = (r - self.r).astype(np.float32), (c - self.c).astype(np.float32)

    def __call__(self, a):
        r, c, fr, fc = self.r, self.c, self.fr, self.fc
        return (a[r, c] * (1 - fc) + a[r, c + 1] * fc) * (1 - fr) + (a[r + 1, c] * (1 - fc) + a[r + 1, c + 1] * fc) * fr


def span(end):
    """Letzte gemessene Stunde → Beginn und Ende des gestrigen Tages (Ortszeit) und alle Stunden, die gebraucht werden: BACK für den Regler und der ganze gestrige Tag"""
    day = (end.astimezone(B.TZ) - H / 2).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)  # Mitternacht gehört noch zum Tag davor
    y0, y1 = ((day - dt.timedelta(days=d)).replace(tzinfo=B.TZ).astimezone(UTC) for d in (1, 0))
    first = min(end - (BACK - 1) * H, y0 + H)
    return y0, y1, [first + i * H for i in range(int((end - first) / H) + 1)]


def main(out, raw, until=None):
    os.makedirs(raw, exist_ok=True)
    fc = json.load(open(os.path.join(out, 'prognose.json')))  # Ausschnitt und Stunden der Prognose; build.py läuft beim ersten Mal davor
    try:
        end = until or dt.datetime.fromisoformat(json.loads(B.get(API + '/metadata', PATIENCE))['end_time'])
        y0, y1, want = span(end)
        miss = [t for t in want if not os.path.exists(os.path.join(raw, name(t) + '.npz')) or t > end - AGAIN * H]
        new = 0
        while miss:
            run = [t for t in miss if t < miss[0] + CHUNK * H]
            new += fetch(run[0], run[-1], raw)
            miss = miss[len(run):]
        print(f'INCA bis {iso(end)}, {new} Stunden geholt', flush=True)
    except Exception as e:
        # Mit dem weitermachen, was da ist: Die Prognose kann trotzdem neu sein
        print(f'::warning::INCA nicht erreichbar: {e!r}', flush=True)
        have = sorted(glob.glob(os.path.join(raw, '2*.npz')))
        if not have:
            raise
        end = dt.datetime.strptime(os.path.basename(have[-1])[:10], '%Y%m%d%H').replace(tzinfo=UTC)
        y0, y1, want = span(end)
    z = np.load(os.path.join(raw, 'gitter.npz'))
    dem = np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dem.npz'))
    if json.loads(str(dem['key']))[0] != [round(v, 5) for v in fc['bbox']]:
        raise ValueError('dem.npz passt nicht zum Ausschnitt der Prognose')
    dem = dem['dem'].astype(np.float32)
    ny, nx = dem.shape
    at, off = Raster(fc['bbox'], nx, ny, z['lat'], z['lon']), dem - B.cell_height(dem)
    hours, total, count = [], [np.zeros((ny, nx), np.float32), np.zeros((ny, nx), np.float32)], 0
    for t in want:
        fn = os.path.join(raw, name(t) + '.npz')
        if not os.path.exists(fn):
            continue
        img, settled = os.path.join(out, f'm-{name(t)}.webp'), t <= end - AGAIN * H
        if t > end - BACK * H:
            hours.append({'t': iso(t), 'val': os.path.basename(img)})
        if not y0 < t <= y1 and settled and os.path.exists(img) and '--neu' not in sys.argv:
            continue  # steht schon da und ändert sich nicht mehr
        d = np.load(fn)
        pr = at(d['rr'].astype(np.float32) / 100)
        share = 1 / (1 + np.exp(np.clip((at(d['t2'].astype(np.float32) / 10) - WET * off - MELT) / WIDTH, -30, 30)))
        sn, ra = pr * share, pr * (1 - share)
        if y0 < t <= y1:
            total[0] += sn
            total[1] += ra
            count += 1
        if t > end - BACK * H:
            B.write_hour(sn, ra, img, at.gap)
    idx = {'v': 1, 'made': iso(dt.datetime.now(UTC)), 'source': 'GeoSphere Austria, inca-v1-1h-1km (gemessen) und nwp-v2-1h-1km (Prognose), CC BY 4.0; Gelände: Terrain Tiles (Mapzen, AWS)',
           'bbox': fc['bbox'], 'val': {'n': B.HOUR_N, 'max': B.HOUR_MAX}, 'measured': hours,
           'run': fc['run'], **({'via': fc['via']} if fc.get('via') else {}), 'forecast': fc['hours']}
    if count == round((y1 - y0) / H):  # nur der vollständige Tag, sonst fehlte etwas in der Summe
        f = f'gestern-{y0.astimezone(B.TZ):%Y%m%d}.webp'
        B.write_values(*total, os.path.join(out, f), at.gap)
        total = [np.where(at.gap, 0, x) for x in total]
        idx['yesterday'] = {'from': iso(y0), 'to': iso(y1), 'val': f, **B.maxima(*total)}
    vals = lambda j: {h['val'] for h in [*j.get('measured', []), *j.get('forecast', []), *([j['yesterday']] if j.get('yesterday') else [])]}
    try:
        was = json.load(open(os.path.join(out, 'index.json')))
    except Exception:
        was = {}
    if {**was, 'made': 0} == {**idx, 'made': 0}:
        print('nichts Neues')
        return
    old = vals(was)
    json.dump(idx, open(os.path.join(out, 'index.json'), 'w'), indent=1)
    # Aufräumen. Die Liste am Handy kann eine Weile alt sein: Was in der vorigen stand, bleibt bis zum nächsten Mal liegen
    for f in glob.glob(os.path.join(out, '*.webp')):
        if os.path.basename(f) not in vals(idx) | old:
            os.remove(f)
    for f in glob.glob(os.path.join(raw, '2*.npz')):
        if os.path.basename(f)[:10] < name(want[0]):
            os.remove(f)
    print('fertig:', len(hours), 'Stunden gemessen,', len(fc['hours']), 'Stunden Prognose,', 'mit' if 'yesterday' in idx else 'ohne', 'gestern')


if __name__ == '__main__':
    A = [a for a in sys.argv[1:] if not a.startswith('--')]
    bis = dt.datetime.fromisoformat(sys.argv[sys.argv.index('--bis') + 1]).replace(tzinfo=UTC) if '--bis' in sys.argv else None
    main(A[0], A[1], bis)

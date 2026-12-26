#!/usr/bin/env python3
"""Schneemessstationen in Bayern für Austria Outdoor.

Der Gewässerkundliche Dienst Bayern (gkd.bayern.de, Landesamt für Umwelt) stellt seine Messwerte unter CC BY 4.0, erlaubt aber keinen
Abruf aus einer App heraus (kein CORS). Dieses Skript liest je Station die Tabellen der letzten Tage (Schneehöhe, Lufttemperatur) und legt
sie so ab, wie die App andere Stationen liest:
  bayern.geojson       Stationen mit dem letzten Wert und der Änderung über 24, 48 und 72 Stunden
  <Nummer>.smet        Messreihe der letzten sieben Tage
  <Nummer>-jahr.smet   stündliche Reihe der letzten 13 Monate, wird einmal am Tag erneuert

Aufruf:  python3 stationen.py <Zielordner>    (nur Standardbibliothek)
Läuft jede Stunde vor den Niederschlagskarten (siehe workflow.yml). Abrufe: zwei Seiten je Station, mit Pause. Fällt eine Station aus,
bleibt ihr letzter Stand stehen. Die übrigen Stationen des Lawinenwarndienstes Bayern gibt der Dienst nicht frei, sie fehlen hier.
"""
import datetime as dt, html, json, os, re, sys, time, urllib.request
from zoneinfo import ZoneInfo

B = 'https://www.gkd.bayern.de/de/meteo'
UA = 'Mozilla/5.0 (compatible; austria-outdoor-data; +https://github.com/LK3D/austria-outdoor-data)'
RAW = 'https://raw.githubusercontent.com/LK3D/austria-outdoor-data/main/stationen/'
SOURCE = 'Datenquelle: Bayerisches Landesamt für Umwelt, www.lfu.bayern.de (CC BY 4.0), bearbeitet'
# Nummer: (Pfad beim Dienst, Name in der App, Länge, Breite, Seehöhe); Lage und Höhe aus den Stammdaten der Station (ETRS89 / UTM 32)
STATIONS = {
    '43810000': ('inn/schneibsteinhaus', 'Schneibsteinhaus', 13.04006, 47.57207, 1670),
    '42422000': ('isar/fahrenberg', 'Fahrenberg', 11.31492, 47.60612, 1575),
    '71633192': ('isar/lenggries-seekaralm', 'Seekaralm', 11.63179, 47.65148, 1340),
    '42114000': ('bayern/karwendel-markklamm-1600m', 'Karwendel Marchklamm', 11.27893, 47.40127, 1600),
    '41212000': ('iller_lech/tegelberg-1710m', 'Tegelberg', 10.77989, 47.55916, 1710),
    '42712000': ('isar/spitzingsee-freiland-1', 'Spitzingsee', 11.89057, 47.66199, 1100),
    '40113000': ('iller_lech/hoermoos-2', 'Hörmoos', 10.00577, 47.49166, 1280),
    '42113000': ('isar/kranzberg', 'Kranzberg', 11.23628, 47.45043, 1285),
}
TZ, UTC = ZoneInfo('Europe/Berlin'), dt.timezone.utc
WEEK, YEAR = dt.timedelta(days=7), dt.timedelta(days=396)
PART = 100     # Tage je Abruf, wenn die lange Reihe neu entsteht
ROW = re.compile(r'<tr[^>]*>\s*<td[^>]*>\s*(\d\d)\.(\d\d)\.(\d{4}) (\d\d):(\d\d) Uhr\s*</td>\s*<td[^>]*>([^<]*)</td>')


def get(url):
    for k in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=60) as r:
                return r.read().decode('utf-8')
        except Exception as e:
            if k == 2:
                raise
            print(f'Versuch {k + 1} fehlgeschlagen ({e}): {url}', flush=True)
            time.sleep(10 * (k + 1))


def parse(page):
    """Tabelle einer Station → {Zeit (UTC): Wert}. Die Zeiten sind Ortszeit; „--“ und Leeres heißt kein Wert"""
    if '<table' not in page or 'class="tblsort"' not in page:
        raise ValueError('keine Tabelle')
    out = {}
    for d, m, y, H, M, v in ROW.findall(page):
        v = html.unescape(v).strip().replace('.', '').replace(',', '.')
        if re.fullmatch(r'-?\d+(\.\d+)?', v):
            out[dt.datetime(int(y), int(m), int(d), int(H), int(M), tzinfo=TZ).astimezone(UTC)] = float(v)
    return out


def table(kind, no, a, b):
    day = lambda t: t.astimezone(TZ).strftime('%d.%m.%Y')
    r = parse(get(f'{B}/{kind}/{STATIONS[no][0]}-{no}/messwerte/tabelle?beginn={day(a)}&ende={day(b)}'))
    time.sleep(1)
    return r


iso = lambda t: t.strftime('%Y-%m-%dT%H:%M:%SZ')


def read(path):
    """Eigene Reihe wieder einlesen → {Zeit: [Schneehöhe cm, Temperatur °C]}"""
    out = {}
    try:
        for line in open(path, encoding='utf-8').read().split('[DATA]\n')[1].splitlines():
            t, h, ta = line.split()
            out[dt.datetime.fromisoformat(t)] = [None if h == '-999' else round(float(h) * 100, 1), None if ta == '-999' else round(float(ta) - 273.15, 1)]
    except (OSError, IndexError, ValueError):
        return {}
    return out


def write(path, no, rows, since):
    n = STATIONS[no]
    head = ['SMET 1.1 ASCII', '[HEADER]', f'station_id = {no}', f'station_name = {n[1]}', f'latitude = {n[3]}', f'longitude = {n[2]}', f'altitude = {n[4]}',
            'nodata = -999', 'tz = 0', f'source = {SOURCE}', 'fields = timestamp HS TA', '[DATA]']
    val = lambda v, f: '-999' if v is None else f(v)
    body = [f'{iso(t)} {val(h, lambda v: f"{v / 100:.3f}")} {val(ta, lambda v: f"{v + 273.15:.2f}")}' for t, (h, ta) in sorted(rows.items()) if t > since]
    open(path, 'w', encoding='utf-8').write('\n'.join(head + body) + '\n')


def fetch(no, a, b):
    """Schneehöhe und Temperatur im Zeitraum → {Zeit: [cm, °C]}. Ohne Temperatur bleibt die Station brauchbar"""
    snow = table('schnee', no, a, b)
    try:
        temp = table('lufttemperatur', no, a, b)
    except Exception as e:
        print(f'{no}: keine Temperatur ({e})', flush=True)
        temp = {}
    return {t: [snow.get(t), temp.get(t)] for t in snow.keys() | temp.keys()}


def change(rows, last, hours):
    """Änderung der Schneehöhe in m bis zum letzten Wert, None ohne Messung zu dieser Stunde"""
    old = rows.get(last - dt.timedelta(hours=hours), [None])[0]
    return None if old is None else round((rows[last][0] - old) / 100, 3)


def feature(no, rows):
    last = max((t for t, (h, _) in rows.items() if h is not None), default=None)
    if last is None:
        return None
    path, name, lon, lat, alt = STATIONS[no]
    p = {'shortName': no, 'name': name, 'operator': 'LfU Bayern', 'date': iso(last), 'HS': round(rows[last][0] / 100, 3), 'dataURLs': [f'{RAW}{no}.smet', f'{RAW}{no}-jahr.smet']}
    for h in (24, 48, 72):
        c = change(rows, last, h)
        if c is not None:
            p[f'HSD_{h}'] = c
    if rows[last][1] is not None:
        p['TA'] = round(rows[last][1] + 273.15, 2)
    return {'type': 'Feature', 'id': no, 'geometry': {'type': 'Point', 'coordinates': [lon, lat, alt]}, 'properties': p}


def main(out, now=None):
    os.makedirs(out, exist_ok=True)
    now, feats = now or dt.datetime.now(UTC), {}
    index = os.path.join(out, 'bayern.geojson')
    try:
        feats = {f['id']: f for f in json.load(open(index, encoding='utf-8'))['features']}
    except (OSError, ValueError, KeyError):
        pass
    bad = 0
    for no in STATIONS:
        try:
            week = fetch(no, now - WEEK, now)
            f = feature(no, week)
            if not f:
                raise ValueError('kein Messwert in sieben Tagen')
            long, path = read(os.path.join(out, f'{no}-jahr.smet')), os.path.join(out, f'{no}-jahr.smet')
            if not long or max(long) < now - dt.timedelta(days=1):  # einmal am Tag, die letzte Woche steht in der kurzen Reihe
                a = max(long) if long else now - YEAR
                while a < now - WEEK:  # neu oder nach einem Ausfall: fehlende Zeit in Stücken nachholen
                    b = min(a + dt.timedelta(days=PART), now)
                    long.update(fetch(no, a, b))
                    a = b
                write(path, no, {**long, **week}, now - YEAR)
            write(os.path.join(out, f'{no}.smet'), no, week, now - WEEK)
            feats[no] = f
        except Exception as e:
            bad += 1
            print(f'::warning::Station {no} ({STATIONS[no][1]}): {e}', flush=True)
    if bad == len(STATIONS):
        raise SystemExit('Keine Station antwortet, der letzte Stand bleibt stehen')
    j = {'type': 'FeatureCollection', 'source': SOURCE, 'features': [feats[no] for no in STATIONS if no in feats]}
    json.dump(j, open(index, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('fertig:', ', '.join(f"{f['properties']['name']} {round(f['properties']['HS'] * 100)} cm" for f in j['features']))


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'stationen')

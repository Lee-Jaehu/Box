"""Daily close research watchlist. No broker access or live order path."""
from datetime import datetime, timedelta
import json
import math


def screen(p, ok, x, names):
    candidates = []
    for i, symbol in enumerate(p.symbols):
        if not ok[-1, i] or symbol not in names:
            continue
        surge, rel, pos, ret, risk, dilution = (float(x[k][-1, i]) for k in
            ('value_surge', 'rel_ret_20', 'pos_20', 'ret_1', 'atr_pct', 'dilution_20'))
        if not all(map(math.isfinite, (surge, rel, pos, ret, risk, dilution))):
            continue
        if surge < 1.5 or rel <= 0 or pos < .8 or not 0 < ret < .05 or risk > .08 or dilution:
            continue
        candidates.append(dict(symbol=str(symbol), name=names[symbol], surge=surge, relative=rel,
                               change=ret, pos=pos, risk=risk))
    return sorted(candidates, key=lambda r: (-r['relative'], -r['surge'], r['symbol']))[:5]


def replay(p, old):
    """Independent one-unit hypothetical trades. Do not roll missing fills forward."""
    days = [d.date().isoformat() for d in p.days]
    cols = {str(s): i for i, s in enumerate(p.symbols)}
    for record in old:
        if record.get('status') in ('closed', 'skipped', 'unknown'):
            continue
        day = record['day']
        if day not in days or record['symbol'] not in cols:
            record['status'] = 'unknown'
            continue
        start, i = days.index(day) + 1, cols[record['symbol']]
        f = p.f
        if start >= len(days):
            continue
        def valid(t):
            return (f['present'][t,i] == 1 and f['volume'][t,i] > 0 and f['restricted'][t,i] == 0
                    and f['pending'][t,i] == 0 and f['cum'][t,i] == f['cum'][start-1,i])
        if record['status'] == 'waiting':
            price = float(f['open'][start,i])
            if not valid(start) or not math.isfinite(price) or price <= 0 or not .97 <= price / record['base'] <= 1.03:
                record['status'] = 'skipped'
                continue
            record.update(status='open', entry=price, entered=days[start])
        end = start + 4
        if end >= len(days):
            continue
        close = float(f['close'][end,i])
        if not math.isfinite(close) or close <= 0 or not all(valid(t) for t in range(start, end+1)):
            record['status'] = 'unknown'
            continue
        record.update(status='closed', exit=close, exited=days[end], gross=close / record['entry'] - 1)
    return old


def run(conn, now, folder):
    from . import db, views, universe
    from .model import panel, features
    day = now.date()
    if db.demo_now(conn) or now.hour < 21 or views.last_day(conn) != day:
        return
    if not conn.execute("SELECT pg_try_advisory_xact_lock(512807159) AS ok").fetchone()['ok']:
        return
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / 'radar-v1.json'
    old = json.loads(path.read_text()) if path.exists() else {}
    if old.get('date', '') >= day.isoformat():
        return
    universe_today = universe.select(conn, day)
    if universe_today.attrs.get('master_as_of') != day:
        raise ValueError('당일 종목 파일 미수신')
    names = {r.symbol: r.name for r in universe_today.itertuples() if r.eligible}
    p = panel.load(conn, day, since=day - timedelta(days=385), known_at=now)
    if len(p.days) < 150 or p.days[-1].date() != day:
        raise ValueError('시세 기간 부족')
    if p.f["present"][-1].sum() < .9 * p.f["present"][-2].sum():
        raise ValueError("당일 수집 종목 수 급감")
    ok = features.eligible(p)
    rows = screen(p, ok, features.raw_features(p, ok), names)
    history = replay(p, old.get('history', []))
    for r in rows:
        s = r['symbol']
        i = list(p.symbols).index(s)
        if not any(h['symbol'] == s and h['status'] in ('waiting','open') for h in history):
            history.append(dict(day=day.isoformat(), symbol=s, name=r['name'], status='waiting',
                                base=float(p.f['close'][-1,i])))
    data = dict(date=day.isoformat(), target=p.next_day.isoformat(), rows=rows, history=history,
                scanned=sum(bool(ok[-1,i]) and s in names for i,s in enumerate(p.symbols)))
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, allow_nan=False, ensure_ascii=False))
    tmp.replace(path)


if __name__ == '__main__':
    from .config import KST, load_settings
    from . import db
    settings = load_settings()
    with db.connect(settings.dsn) as conn, conn.transaction():
        run(conn, datetime.now(KST), settings.state_dir.expanduser())

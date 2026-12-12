"""The agreed seven-team programme and league ranking rules."""
from collections import Counter
import hashlib
import json

NAMES = ['Boca Legends', 'Mandem', 'Shoe Shine & Piano', 'New Castle FC', 'Clueless', 'Morabaraba FC', 'Choko Choko']
SLOTS = [
    ('11:00', [(0,1),(4,5)]), ('11:20', [(1,2),(3,6)]),
    ('11:40', [(0,5),(4,6)]), ('12:00', [(0,2),(1,3)]),
    ('12:20', [(2,4),(5,6)]), ('12:40', [(0,3),(1,4)]),
    ('13:00', [(2,6),(3,5)]), ('13:20', [(0,4),(1,5)]),
    ('13:40', [(2,3)]), ('14:00', [(1,6)]), ('14:20', [(3,4)]),
    ('14:40', [(2,5)]), ('15:00', [(0,6)]),
]


def programme(ids, day):
    fixtures = []
    for time, pairs in SLOTS:
        for pitch, (home, away) in enumerate(pairs, 1):
            fixtures.append(dict(id=f'league-{len(fixtures)+1:02}', stage='League', group='League',
                                 homeId=ids[home], awayId=ids[away], date=day, time=time,
                                 pitch=f'Field {chr(64+pitch)}', status='Upcoming'))
    for i, seeds in enumerate([('1st place','4th place'), ('2nd place','3rd place')], 1):
        fixtures.append(dict(id=f'league-semi-{i}', stage='Semi Final', group='Knockout', homeId='', awayId='',
                             homeLabel=seeds[0], awayLabel=seeds[1], date=day, time='18:00', pitch=f'Field {chr(64+i)}', status='Upcoming'))
    fixtures.append(dict(id='league-final', stage='Final', group='Knockout', homeId='', awayId='',
                         homeLabel='Winner of semi-final 1', awayLabel='Winner of semi-final 2',
                         date=day, time='18:40', pitch='Field A', status='Upcoming'))
    return fixtures


def table(teams, fixtures):
    rows = {t['id']:dict(teamId=t['id'], name=t['name'], p=0,w=0,d=0,l=0,gf=0,ga=0,gd=0,pts=0,headToHead=0,unresolved=False) for t in teams}
    completed = [f for f in fixtures if f['stage']=='League' and f['status']=='Full Time'
                 and f.get('homeScore') is not None and f.get('awayScore') is not None]
    for f in completed:
        if f['homeId'] not in rows or f['awayId'] not in rows: continue
        h,a = rows[f['homeId']],rows[f['awayId']]
        hs,aws = f['homeScore'],f['awayScore']
        h['p']+=1; a['p']+=1; h['gf']+=hs; h['ga']+=aws; a['gf']+=aws; a['ga']+=hs
        if hs>aws: h['w']+=1; h['pts']+=3; a['l']+=1
        elif aws>hs: a['w']+=1; a['pts']+=3; h['l']+=1
        else: h['d']+=1; a['d']+=1; h['pts']+=1; a['pts']+=1
    for row in rows.values(): row['gd']=row['gf']-row['ga']
    # Head-to-head points among teams tied on points, GD and goals scored.
    key=lambda r:(r['pts'],r['gd'],r['gf'])
    for row in rows.values():
        tied={r['teamId'] for r in rows.values() if key(r)==key(row)}
        if len(tied)<2: continue
        for f in completed:
            if f['homeId'] not in tied or f['awayId'] not in tied: continue
            if row['teamId'] not in (f['homeId'],f['awayId']): continue
            own,other=(f['homeScore'],f['awayScore']) if row['teamId']==f['homeId'] else (f['awayScore'],f['homeScore'])
            row['headToHead']+=3 if own>other else 1 if own==other else 0
    counts=Counter((*key(r),r['headToHead']) for r in rows.values())
    for row in rows.values(): row['unresolved']=counts[(*key(row),row['headToHead'])]>1
    return sorted(rows.values(), key=lambda r:(-r['pts'],-r['gd'],-r['gf'],-r['headToHead'],r['name'].casefold()))


def complete(teams, fixtures):
    league=[f for f in fixtures if f['stage']=='League']
    pairs={frozenset((f['homeId'],f['awayId'])) for f in league}
    ids={t['id'] for t in teams}
    return (len(ids)==7 and len(league)==len(pairs)==21 and all(len(p)==2 and p<=ids for p in pairs)
            and all(f['status']=='Full Time' and f.get('homeScore') is not None and f.get('awayScore') is not None for f in league))


def result_signature(fixtures):
    fields=('id','homeId','awayId','status','homeScore','awayScore')
    values=sorted([tuple(str(f.get(k,'')) for k in fields) for f in fixtures if f['stage']=='League'])
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def resolved_table(teams, fixtures, decision=None):
    rows=table(teams,fixtures)
    if decision and decision.get('signature')==result_signature(fixtures) and set(decision.get('ranking',[]))=={r['teamId'] for r in rows}:
        order={identifier:i for i,identifier in enumerate(decision['ranking'])}
        rows.sort(key=lambda r:order[r['teamId']])
        for row in rows: row['unresolved']=False
    return rows

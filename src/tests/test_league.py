from collections import Counter
from copy import deepcopy
from app.db.models import Document, User
from app.db.session import SessionLocal
from app.services.league import NAMES, SLOTS, programme, table, complete
from conftest import login


def official_teams():
    return [dict(id=str(i),name=name,short=str(i),captain='Captain',city='Polokwane',group='Unassigned',logo='',
                 players=[dict(id=f'{i}-{j}',name=f'Player {j}',number=j+1,position='FW') for j in range(5)]) for i,name in enumerate(NAMES)]


def setup(client):
    login(client)
    with SessionLocal() as db:
        db.get(Document,'teams').value=official_teams(); db.commit()
    current=client.get('/api/v1/admin/bootstrap').json()
    response=client.post('/api/v1/admin/league/setup',json={'teamIds':[str(i) for i in range(7)],'date':'2026-12-19','revisions':current['revisions']})
    assert response.status_code==200,response.text
    return response.json()


def save(client, value, snapshot):
    return client.put('/api/v1/admin/content/fixtures',json={'value':value,'revision':snapshot['revisions']['fixtures']})


def finish_league(client, snapshot):
    fixtures=deepcopy(snapshot['data']['fixtures'])
    for f in fixtures:
        if f['stage']=='League': f.update(status='Full Time',homeScore=7-int(f['homeId']),awayScore=7-int(f['awayId']))
    response=save(client,fixtures,snapshot)
    assert response.status_code==200,response.text
    return response.json()


def test_exact_programme_and_recovery():
    matches=programme([str(i) for i in range(7)],'2026-12-19'); league=matches[:21]
    assert len(matches)==24 and len({frozenset((f['homeId'],f['awayId'])) for f in league})==21
    assert Counter(t for f in league for t in (f['homeId'],f['awayId']))=={str(i):6 for i in range(7)}
    assert league[0]['time']=='11:00' and league[-1]['time']=='15:00'
    for team in map(str,range(7)):
        played=[i for i,(time,_) in enumerate(SLOTS) if any(f['time']==time and team in (f['homeId'],f['awayId']) for f in league)]
        assert sum(b-a==1 for a,b in zip(played,played[1:]))==1
    for time,_ in SLOTS:
        slot=[f for f in league if f['time']==time]
        assert len({t for f in slot for t in (f['homeId'],f['awayId'])})==2*len(slot)
    assert [f['time'] for f in matches[21:]]==['18:00','18:00','18:40']


def test_setup_preserves_teams_and_prevents_overwrite(client):
    snapshot=setup(client)
    assert [t['name'] for t in snapshot['data']['teams']]==NAMES
    assert all(t['group']=='League' for t in snapshot['data']['teams'])
    assert snapshot['data']['settings']['numberOfTeams']==7
    assert snapshot['data']['settings']['eventDate']=='2026-12-19T11:00:00+02:00'
    assert snapshot['data']['settings']['competitionFormat']=='League'
    response=client.post('/api/v1/admin/league/setup',json={'teamIds':[str(i) for i in range(7)],'date':'2026-12-19','revisions':snapshot['revisions']})
    assert response.status_code==409
    assert len(client.get('/api/v1/public/bootstrap').json()['data']['fixtures'])==24


def test_advance_scores_tiebreak_winner_final_and_upstream_guard(client):
    snapshot=setup(client)
    assert client.post('/api/v1/admin/league/advance',json={'stage':'semis','revision':snapshot['revisions']['fixtures']}).status_code==409
    snapshot=finish_league(client,snapshot)
    assert snapshot['data']['leagueComplete'] is True
    assert [r['pts'] for r in snapshot['data']['leagueTable']]==[18,15,12,9,6,3,0]
    response=client.post('/api/v1/admin/league/advance',json={'stage':'semis','revision':snapshot['revisions']['fixtures']})
    assert response.status_code==200,response.text
    snapshot=response.json(); fixtures=deepcopy(snapshot['data']['fixtures'])
    assert [(f['homeId'],f['awayId']) for f in fixtures[21:23]]==[('0','3'),('1','2')]
    fixtures[0]['homeScore']=99
    assert save(client,fixtures,snapshot).status_code==409
    fixtures=deepcopy(snapshot['data']['fixtures'])
    fixtures[21].update(status='Full Time',homeScore=2,awayScore=2)
    assert save(client,fixtures,snapshot).status_code==422
    fixtures[21]['winnerId']='3'; fixtures[22].update(status='Full Time',homeScore=3,awayScore=1)
    response=save(client,fixtures,snapshot); assert response.status_code==200,response.text
    snapshot=response.json()
    assert client.post('/api/v1/admin/league/advance',json={'stage':'final','revision':snapshot['revisions']['fixtures']-1}).status_code==409
    response=client.post('/api/v1/admin/league/advance',json={'stage':'final','revision':snapshot['revisions']['fixtures']})
    assert response.status_code==200,response.text
    final=response.json()['data']['fixtures'][-1]
    assert (final['homeId'],final['awayId'])==('3','1')


def test_residual_ties_need_recorded_decision(client):
    snapshot=setup(client); fixtures=deepcopy(snapshot['data']['fixtures'])
    for f in fixtures[:21]: f.update(status='Full Time',homeScore=0,awayScore=0)
    response=save(client,fixtures,snapshot); assert response.status_code==200,response.text
    snapshot=response.json()
    assert all(row['unresolved'] for row in snapshot['data']['leagueTable'])
    request={'stage':'semis','revision':snapshot['revisions']['fixtures']}
    assert client.post('/api/v1/admin/league/advance',json=request).status_code==409
    request.update(ranking=[str(i) for i in range(7)],note='Organiser lottery recorded at the desk')
    response=client.post('/api/v1/admin/league/advance',json=request)
    assert response.status_code==200
    assert [r['teamId'] for r in response.json()['data']['leagueTable']]==request['ranking']
    assert not any(r['unresolved'] for r in response.json()['data']['leagueTable'])


def test_table_ignores_live_knockouts_and_counts_zero_scores():
    fixtures=[dict(stage='League',status='Full Time',homeId='0',awayId='1',homeScore=0,awayScore=0),
              dict(stage='League',status='Live',homeId='0',awayId='2',homeScore=8,awayScore=0),
              dict(stage='Semi Final',status='Full Time',homeId='0',awayId='3',homeScore=9,awayScore=0)]
    rows={r['teamId']:r for r in table(official_teams(),fixtures)}
    assert rows['0']['p']==1 and rows['0']['pts']==1 and rows['0']['gf']==0
    assert not complete(official_teams(),fixtures)


def test_setup_rbac_invalid_mapping_and_stale_revision(client):
    body={'teamIds':[str(i) for i in range(7)],'date':'2026-12-19','revisions':{}}
    assert client.post('/api/v1/admin/league/setup',json=body).status_code==401
    login(client)
    with SessionLocal() as db:
        db.get(Document,'teams').value=official_teams(); db.commit()
    revisions=client.get('/api/v1/admin/bootstrap').json()['revisions']
    body.update(teamIds=['0']*7,revisions=revisions)
    assert client.post('/api/v1/admin/league/setup',json=body).status_code==422
    body.update(teamIds=[str(i) for i in range(7)],revisions={**revisions,'teams':-1})
    assert client.post('/api/v1/admin/league/setup',json=body).status_code==409
    assert client.get('/api/v1/admin/bootstrap').json()['data']['fixtures']==[]
    with SessionLocal() as db:
        from sqlalchemy import select
        user=db.scalar(select(User)); user.role='editor'; db.commit()
    assert client.post('/api/v1/admin/league/setup',json=body).status_code==403


def test_head_to_head_breaks_equal_points_gd_and_goals():
    # A beats B; A loses to C while B beats D. A and B both have 3 pts, GF 1, GA 1.
    fixtures=[dict(stage='League',status='Full Time',homeId=h,awayId=a,homeScore=hs,awayScore=aws)
              for h,a,hs,aws in [('0','1',1,0),('0','2',0,1),('1','3',1,0)]]
    rows=table(official_teams()[:4],fixtures)
    a=next(r for r in rows if r['teamId']=='0'); b=next(r for r in rows if r['teamId']=='1')
    assert (a['pts'],a['gd'],a['gf'])==(b['pts'],b['gd'],b['gf'])
    assert a['headToHead']==3 and b['headToHead']==0
    assert rows.index(a)<rows.index(b)


def test_setup_can_archive_prior_fixtures_only_when_explicit(client):
    login(client)
    previous=[dict(id='old-match',stage='Group Stage',group='Group A',homeId='0',awayId='1',date='2026-12-12',time='11:00',pitch='Pitch 1',status='Full Time',homeScore=2,awayScore=1)]
    with SessionLocal() as db:
        db.get(Document,'teams').value=official_teams(); db.get(Document,'fixtures').value=previous; db.commit()
    revisions=client.get('/api/v1/admin/bootstrap').json()['revisions']
    body=dict(teamIds=list(map(str,range(7))),date='2026-12-19',revisions=revisions)
    assert client.post('/api/v1/admin/league/setup',json=body).status_code==409
    assert client.get('/api/v1/admin/league/archive').status_code==404
    body['archiveExisting']=True
    assert client.post('/api/v1/admin/league/setup',json=body).status_code==200
    assert client.get('/api/v1/admin/league/archive').json()['fixtures']==previous
    public=client.get('/api/v1/public/bootstrap').json()['data']
    assert '_leagueArchive' not in public


def test_field_aliases_cannot_double_book_a_pitch(client):
    snapshot=setup(client)
    fixtures=snapshot['data']['fixtures']
    assert fixtures[0]['pitch']=='Field A' and fixtures[1]['pitch']=='Field B'
    fixtures[1]['pitch']='Pitch 1'
    response=save(client,fixtures,snapshot)
    assert response.status_code==409
    assert client.get('/api/v1/admin/bootstrap').json()['data']['fixtures'][1]['pitch']=='Field B'

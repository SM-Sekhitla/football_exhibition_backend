from sqlalchemy import select
from app.db.models import Document, EmailJob, User
from app.db.session import SessionLocal
from conftest import login


def test_name_only_team_available_publicly_and_group_editable(client):
    login(client)
    response=client.post('/api/v1/admin/teams',json={'name':'  Boca   Legends  '})
    assert response.status_code==201,response.text
    snapshot=response.json(); team=snapshot['data']['teams'][0]
    assert team['name']=='Boca Legends' and team['short']=='BL'
    assert team['players']==[] and team['captain']==team['city']==team['logo']==''
    assert client.get('/api/v1/public/bootstrap').json()['data']['teams'][0]['id']==team['id']
    team['group']='League'
    response=client.put('/api/v1/admin/content/teams',json={'value':[team],'revision':snapshot['revisions']['teams']})
    assert response.status_code==200,response.text
    assert client.post('/api/v1/admin/teams',json={'name':'boca LEGENDS'}).status_code==409
    with SessionLocal() as db:
        assert not db.scalars(select(EmailJob)).all()


def test_quick_team_validation_capacity_and_permissions(client):
    assert client.post('/api/v1/admin/teams',json={'name':'Team'}).status_code==401
    login(client)
    for body in ({'name':'  '},{'name':'a'*101},{'name':'Test','players':[]}):
        assert client.post('/api/v1/admin/teams',json=body).status_code==422
    with SessionLocal() as db:
        row=db.get(Document,'settings'); row.value={**row.value,'numberOfTeams':2}; db.commit()
    for name in ('One','Two'):
        assert client.post('/api/v1/admin/teams',json={'name':name}).status_code==201
    assert client.post('/api/v1/admin/teams',json={'name':'Three'}).status_code==409
    with SessionLocal() as db:
        user=db.scalar(select(User)); user.role='editor'; db.commit()
    assert client.post('/api/v1/admin/teams',json={'name':'Denied'}).status_code==403


def test_name_only_teams_work_in_fixture_editor_and_league_setup(client):
    from app.services.league import NAMES
    login(client)
    for name in NAMES:
        response=client.post('/api/v1/admin/teams',json={'name':name})
        assert response.status_code==201,response.text
    snapshot=response.json()
    response=client.post('/api/v1/admin/league/setup',json={'teamIds':[t['id'] for t in snapshot['data']['teams']],'date':'2026-12-19','revisions':snapshot['revisions']})
    assert response.status_code==200,response.text
    assert len(response.json()['data']['fixtures'])==24
    assert all(not t['players'] for t in response.json()['data']['teams'])

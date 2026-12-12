from datetime import date
from typing import Literal
from fastapi import Depends, HTTPException, Request
from pydantic import Field
from app.api.deps import DB, require
from app.core.permissions import ROLES
from app.db.models import Document
from app.schemas.auth import StrictModel
from app.services.content import document, lock_operations, reserve, snapshot
from app.services.audit import audit
from app.services.league import programme, table, complete, result_signature
from app.controllers.content import validate_fixtures


class Setup(StrictModel):
    teamIds: list[str] = Field(min_length=7,max_length=7)
    date: date
    revisions: dict[str,int]
    archiveExisting: bool = False


class Advance(StrictModel):
    stage: Literal['semis','final']
    revision: int
    # An organiser may resolve a residual tie by playoff/lottery, with an audit note.
    ranking: list[str] = Field(default_factory=list,max_length=7)
    note: str = Field(default='',max_length=1000)


def setup(body: Setup, request: Request, db: DB, user=Depends(require('operations:write'))):
    if 'settings:write' not in ROLES.get(user.role,set()): raise HTTPException(403,'Tournament setup requires settings permission')
    lock_operations(db)
    teams=document(db,'teams')
    if len(teams)!=7 or len(set(body.teamIds))!=7 or set(body.teamIds)!={t['id'] for t in teams}:
        raise HTTPException(422,'Select each of the seven official teams exactly once')
    previous=document(db,'fixtures')
    if document(db,'settings').get('competitionFormat')=='League': raise HTTPException(409,'The league is already configured')
    if previous and not body.archiveExisting: raise HTTPException(409,'Confirm archiving the existing fixtures before creating the league')
    if previous:
        if db.get(Document,'_leagueArchive'): raise HTTPException(409,'A competition archive already exists. Contact the organiser before replacing it')
        db.add(Document(key='_leagueArchive',value={'teams':teams,'fixtures':previous,'settings':document(db,'settings')}))
    for key in ('teams','settings','fixtures'):
        if key not in body.revisions: raise HTTPException(422,'Reload before setting up the league')
        reserve(db,key,body.revisions[key])
    for team in teams: team['group']='League'
    config=document(db,'settings')
    config.update(competitionFormat='League', numberOfTeams=7,eventDate=f'{body.date.isoformat()}T11:00:00+02:00')
    config['modules']={**config['modules'],'fixtures':True,'results':True,'standings':True,'knockout':True}
    db.get(Document,'teams').value=teams
    db.get(Document,'settings').value=config
    fixtures=programme(body.teamIds,body.date.isoformat())
    validate_fixtures(db,fixtures)
    db.get(Document,'fixtures').value=fixtures
    audit(db,'fixtures','Seven-team league schedule created: 21 league games, two semi-finals, one final',user.id,request.state.request_id)
    db.commit()
    return snapshot(db,user)


def advance(body: Advance, request: Request, db: DB, user=Depends(require('operations:write'))):
    lock_operations(db)
    if document(db,'settings').get('competitionFormat')!='League': raise HTTPException(409,'Set up the league first')
    fixtures=document(db,'fixtures'); teams=document(db,'teams')
    reserve(db,'fixtures',body.revision)
    if body.stage=='semis':
        if not complete(teams,fixtures): raise HTTPException(409,'Complete all 21 league matches before assigning semi-finalists')
        rows=table(teams,fixtures)
        ranking=[r['teamId'] for r in rows]
        if body.ranking:
            if len(body.ranking)!=7 or set(body.ranking)!=set(ranking): raise HTTPException(422,'Provide all seven teams exactly once')
            scores={r['teamId']:(r['pts'],r['gd'],r['gf'],r['headToHead']) for r in rows}
            if any(scores[a]<scores[b] for a,b in zip(body.ranking,body.ranking[1:])): raise HTTPException(422,'Only unresolved ties may be reordered')
            if not body.note.strip(): raise HTTPException(422,'Explain the organiser’s tie resolution')
            ranking=body.ranking
        elif any(r['unresolved'] for r in rows): raise HTTPException(409,'Resolve the tied standings using a playoff or lottery and provide the final ranking with a note')
        assignments=[('league-semi-1',ranking[0],ranking[3]),('league-semi-2',ranking[1],ranking[2])]
    else:
        semis=[next((f for f in fixtures if f['id']==f'league-semi-{i}'),None) for i in (1,2)]
        if any(not f or f['status']!='Full Time' for f in semis): raise HTTPException(409,'Complete both semi-finals before assigning finalists')
        winners=[f.get('winnerId') or (f['homeId'] if f['homeScore']>f['awayScore'] else f['awayId'] if f['awayScore']>f['homeScore'] else '') for f in semis]
        if not all(winners): raise HTTPException(409,'Choose the winner of each tied semi-final')
        assignments=[('league-final',*winners)]
    for identifier,home,away in assignments:
        fixture=next((f for f in fixtures if f['id']==identifier),None)
        if not fixture or fixture['status']!='Upcoming': raise HTTPException(409,'Only upcoming knockout fixtures can be assigned')
        if fixture['homeId'] or fixture['awayId']: raise HTTPException(409,'Knockout participants are already assigned')
        fixture.update(homeId=home,awayId=away)
    validate_fixtures(db,fixtures)
    if body.stage=='semis' and body.ranking:
        decision=dict(ranking=body.ranking,note=body.note,signature=result_signature(fixtures))
        existing=db.get(Document,'_leagueDecision')
        if existing: existing.value=decision
        else: db.add(Document(key='_leagueDecision',value=decision))
    db.get(Document,'fixtures').value=fixtures
    audit(db,'fixtures',f'League {body.stage} participants assigned'+(f'; tie resolution: {body.note}' if body.ranking else ''),user.id,request.state.request_id)
    db.commit()
    return snapshot(db,user)


def archive(db: DB, user=Depends(require('operations:read'))):
    saved=db.get(Document,'_leagueArchive')
    if not saved: raise HTTPException(404,'No previous competition archive')
    return saved.value

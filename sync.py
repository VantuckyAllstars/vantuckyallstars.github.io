"""Read-only Sleeper sync. Never modifies ESPN/Yahoo seasons. Fail closed on API errors."""
import json, pathlib, urllib.request, datetime, collections, time
ROOT=pathlib.Path(__file__).parent
D=json.loads((ROOT/'archive.json').read_text()); cfg=json.loads((ROOT/'config.json').read_text())
def get(path):
 for i in range(3):
  try:
   with urllib.request.urlopen('https://api.sleeper.app/v1/'+path,timeout=40) as r:return json.load(r)
  except Exception:
   if i==2:raise
   time.sleep(2**i)
anchor=get('league/'+cfg['anchor']); assert anchor['league_id']==cfg['anchor']
state=get('state/nfl'); latest=anchor
# Discover only direct descendants, never select a league merely by its name.
for year in range(int(anchor['season'])+1,max(int(state['season'])+2,datetime.date.today().year+2)):
 candidates={}
 for uid in cfg['owner_map']:
  for league in get(f'user/{uid}/leagues/nfl/{year}') or []:
   if league.get('previous_league_id')==latest['league_id']:candidates[league['league_id']]=league
 if len(candidates)>1:raise RuntimeError('Ambiguous renewal: commissioner must choose league')
 if not candidates:break
 latest=next(iter(candidates.values()))
chain=[]; l=latest; seen=set()
while l and int(l['season'])>=2024:
 lid=l['league_id'];assert lid not in seen;seen.add(lid);chain.append(l)
 prev=l.get('previous_league_id');l=get('league/'+prev) if prev and prev!='0' else None
assert cfg['anchor'] in seen
for l in reversed(chain):
 y=int(l['season']); lid=l['league_id']; base='league/'+lid; settings=l['settings']; regular=int(settings.get('playoff_week_start',15))-1
 complete=l.get('status')=='complete'; users={u['user_id']:u for u in get(base+'/users')}; rosters=get(base+'/rosters'); assert len(rosters)==l['total_rosters']
 old=next((s for s in D['seasons'] if s[0]==y),None); oldgames=[g for g in D['games'] if g[0]==y]; olddraft=[a for a in D['drafts'] if a[0]==y]
 if old and old[1]!='Sleeper':raise RuntimeError('Historical season collision')
 owners={}; names={}; teams=[]
 for r in rosters:
  rid=r['roster_id']; uid=r.get('owner_id'); u=users.get(uid,{})
  key=cfg['owner_map'].get(uid,'s:'+uid if uid else f'vacant:{lid}:{rid}')
  D['owners'].setdefault(key,u.get('display_name') or f'Unassigned roster {rid}');owners[rid]=key;names[rid]=u.get('metadata',{}).get('team_name') or u.get('display_name') or D['owners'][key]
  z=r['settings']; teams.append([key,names[rid],None,z.get('wins',0),z.get('losses',0),z.get('ties',0),z.get('fpts',0)+z.get('fpts_decimal',0)/100])
 assert len(set(owners.values()))==len(owners)
 winners=get(base+'/winners_bracket') or []; losers=get(base+'/losers_bracket') or []
 if complete:
  for b in winners:
   if b.get('p') in (1,3,5) and b.get('w') in owners and b.get('l') in owners:
    for rid,rank in [(b['w'],b['p']),(b['l'],b['p']+1)]:next(t for t in teams if t[0]==owners[rid])[2]=rank
  if not any(t[2]==1 for t in teams):raise RuntimeError(f'{y}: completed league missing champion')
 else:
  # Preserve already recorded ranks, but never infer a champion from regular standings.
  if old:
   ranks={t[0]:t[2] for t in old[2]};
   for t in teams:t[2]=ranks.get(t[0])
 # Only finalized weeks; conservative during active season. Preserve archived games if API returns less coverage.
 last=regular+3 if complete else min(regular+3,max(0,int(settings.get('last_scored_leg',0))))
 if not complete and str(y)==str(state.get('season')):last=min(last,max(0,int(state.get('week',1))-1))
 games=[]
 for week in range(1,last+1):
  groups=collections.defaultdict(list)
  for m in get(base+f'/matchups/{week}'):
   if m.get('matchup_id') is not None:groups[m['matchup_id']].append(m)
  if week<=regular and len(groups)!=len(rosters)//2:raise RuntimeError(f'{y} week {week}: incomplete schedule')
  for pair in groups.values():
   if len(pair)!=2:raise RuntimeError('Incomplete matchup')
   a,b=pair; ra,rb=a['roster_id'],b['roster_id']; x,ypts=a.get('points'),b.get('points');assert isinstance(x,(int,float)) and isinstance(ypts,(int,float))
   stage='Regular' if week<=regular else ('Playoffs' if any({q.get('t1'),q.get('t2')}=={ra,rb} and q.get('r')==week-regular and q.get('p') in (None,1) for q in winners) else 'Consolation')
   games.append([y,week,stage,owners[ra],owners[rb],x,ypts,'HOME' if x>ypts else 'AWAY' if ypts>x else 'TIE',names[ra],names[rb]])
 if len(games)<len(oldgames):raise RuntimeError(f'{y}: refusing to reduce archived matchup count')
 # Keep original historical team names for already archived games.
 prior={(g[1],frozenset(g[3:5])):dict(zip(g[3:5],g[8:10])) for g in oldgames}
 for g in games:
  n=prior.get((g[1],frozenset(g[3:5])),{});g[8]=n.get(g[3],g[8]);g[9]=n.get(g[4],g[9])
 picks=[]
 for draft in get(base+'/drafts') or []:
  if draft.get('status')!='complete':continue
  for a in get('draft/'+draft['draft_id']+'/picks'):
   pid='s:'+str(a['player_id']); m=a.get('metadata') or {}; D['players'][pid]=(' '.join(filter(None,[m.get('first_name'),m.get('last_name')])) or pid)
   if a.get('roster_id') not in owners:raise RuntimeError('Unknown draft roster')
   picks.append([y,a['pick_no'],owners[a['roster_id']],pid,bool(a.get('is_keeper') or (y>=2026 and a.get('round',0)>=9))])
 if len(picks)<len(olddraft):raise RuntimeError('Refusing to reduce draft coverage')
 D['seasons']=[s for s in D['seasons'] if s[0]!=y]+[[y,'Sleeper',teams]];D['games']=[g for g in D['games'] if g[0]!=y]+games;D['drafts']=[a for a in D['drafts'] if a[0]!=y]+picks
D['seasons'].sort(key=lambda s:s[0]);D['games'].sort(key=lambda g:(g[0],g[1]));D['drafts'].sort(key=lambda a:(a[0],a[1]));D['sync']={'at':datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),'league_id':latest['league_id'],'season':int(latest['season'])}
encoded=json.dumps(D,separators=(',',':'),ensure_ascii=True);(ROOT/'archive.json').write_text(encoded+'\n');(ROOT/'archive.js').write_text('const D='+encoded+';\n');print('Synced',len(D['seasons']),'seasons',len(D['games']),'games')

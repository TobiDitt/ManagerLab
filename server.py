import os,json,time,threading,urllib.request,urllib.error,xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urljoin,urlparse
from pathlib import Path
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import math
ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)
state={'sources':{},'news':{},'players':[],'lineups':{},'history':{}}
try: state.update(json.loads(Path('cache.json').read_text(encoding='utf-8')))
except (OSError,ValueError): pass
lock=threading.Lock()
def now(): return datetime.now(timezone.utc).isoformat()
def fetch(url,token=None):
 h={'User-Agent':'ManagerLab private reader/1.0','Accept':'application/json, application/rss+xml, application/xml, text/xml, text/html'}
 if token:h['Authorization']='Bearer '+token
 with urllib.request.urlopen(urllib.request.Request(url,headers=h),timeout=20) as r:return r.read(8_000_000)
def api(path,token):return json.loads(fetch('https://api.kickbase.com/v4/'+path,token))
def status(name,fn):
 s=state['sources'].setdefault(name,{})
 s['attempt']=now()
 try: fn();s.update(ok=True,success=now(),message='Abruf erfolgreich')
 except KickbaseDiagnostic as e:s.update(ok=False,message=str(e));print('Kickbase:',str(e),flush=True)
 except urllib.error.HTTPError as e:s.update(ok=False,message=f'HTTP {e.code}: Abruf fehlgeschlagen')
 except Exception as e:s.update(ok=False,message=type(e).__name__ + ': Abruf fehlgeschlagen oder Datenformat unbekannt')
class KickbaseDiagnostic(Exception):pass
def kb_step(label,fn):
 try:return fn()
 except urllib.error.HTTPError as e:raise KickbaseDiagnostic(f'{label}: HTTP {e.code}') from None
 except Exception as e:raise KickbaseDiagnostic(f'{label}: {type(e).__name__}') from None
def kickbase():
 token=os.getenv('KICKBASE_TOKEN')
 if not token:
  email=os.getenv('KICKBASE_EMAIL');password=os.getenv('KICKBASE_PASSWORD')
  if not email or not password:raise KickbaseDiagnostic('Anmeldung: Zugangsdaten fehlen')
  payload=json.dumps({'em':email,'pass':password,'loy':False,'rep':{}}).encode()
  req=urllib.request.Request('https://api.kickbase.com/v4/user/login',data=payload,headers={'Content-Type':'application/json','Accept':'application/json','User-Agent':'ManagerLab/1.0'},method='POST')
  def login():
   with urllib.request.urlopen(req,timeout=20) as response:return json.load(response)['tkn']
  token=kb_step('Anmeldung',login)
  if not token:raise ValueError('Kein Zugriffstoken erhalten')
 fixtures=kb_step('Spielplan (nach Anmeldung)',lambda:api('competitions/1/matchdays',token))
 if not isinstance(fixtures,dict) or not isinstance(fixtures.get('it'),list):raise KickbaseDiagnostic('Spielplan: unerwartetes Antwortformat')
 teams={}
 for day in fixtures['it']:
  for m in day.get('it',[]):
   for prefix in ('t1','t2'):
    tid=m.get(prefix) or m.get(prefix+'i')
    if isinstance(tid,(str,int)) and tid:teams[str(tid)]=m.get(prefix+'n') or m.get(prefix+'sy') or str(tid)
 if len(teams)!=18:raise KickbaseDiagnostic(f'Spielplan: {len(teams)} von 18 Teams erkannt')
 rows=[]
 for tid,name in teams.items():
  profile=kb_step('Teamprofil',lambda:api(f'competitions/1/teams/{tid}/teamprofile',token))
  name=profile.get('tn') or profile.get('n') or name
  for p in kb_step('Teamprofil Spieler',lambda:profile['it']):
   rows.append({'id':str(p['i']),'name':p['n'],'club':name,'team_id':tid,'position':{1:'TOR',2:'ABW',3:'MIT',4:'ANG'}.get(p.get('pos'),'–'),'market':p['mv']/1e6,'trend':p['tfhmvt']/1e6 if isinstance(p.get('tfhmvt'),(int,float)) else None,'average':p.get('ap'),'chance':None,'status_code':p.get('st'),'trend_direction':p.get('mvt'),'exact_trend_eur':p.get('tfhmvt') if type(p.get('tfhmvt')) in (int,float) else None})
  time.sleep(.5)
 if not rows:raise KickbaseDiagnostic('Teamprofile: keine Spieler erhalten')
 state['players']=rows
 collect_recent_stats(token,fixtures)
 # Rotate detail requests so exact daily changes are refreshed across the roster.
 cursor=state.get('detail_cursor',0)%len(rows)
 for offset in range(min(60,len(rows))):
  p=rows[(cursor+offset)%len(rows)]
  try:
   time.sleep(.5)
   detail=api(f"competitions/1/players/{p['id']}",token)
   if type(detail.get('tfhmvt')) in (int,float):
    p['exact_trend_eur']=detail['tfhmvt'];p['trend']=detail['tfhmvt']/1e6
   if type(detail.get('st')) is int:p['status_code']=detail['st']
  except urllib.error.HTTPError as e:
   if e.code in (401,403,429):break
  except (ValueError,TypeError,KeyError,OSError):pass
 state['detail_cursor']=(cursor+offset+1)%len(rows)
 print(f"Spielerstatus: {sum(p['status_code'] is not None for p in rows)}/{len(rows)}; exakte 24h-Trends: {sum(p['exact_trend_eur'] is not None for p in rows)}",flush=True)
 print(f'Kickbase: {len(teams)} Teams, {len(rows)} Spieler geladen',flush=True)
 for p in rows:
  hist=state['history'].setdefault(p['id'],[])
  current=datetime.now(timezone.utc)
  samples=[]
  for h in hist:
   try:
    age=(current-datetime.fromisoformat(h[0].replace('Z','+00:00'))).total_seconds()/3600
    if 18<=age<=30 and isinstance(h[1],(int,float)):samples.append((abs(age-24),age,h[1]))
   except (ValueError,TypeError,IndexError):continue
  if p['trend'] is None and samples:
   _,age,previous=min(samples)
   p['trend']=(p['market']-previous)*24/age
   p['trend_source']='Historische Messwerte (auf 24h normiert)'
  elif p['trend'] is not None:p['trend_source']='Kickbase'
  hist.append([now(),p['market']]);del hist[:-24*30]
 print(f"Trading: {sum(p['trend'] is not None for p in rows)}/{len(rows)} bekannte Trends, {sum(p['trend'] is not None and p['trend']>0 for p in rows)} positive Trends",flush=True)
def collect_recent_stats(token,fixtures):
 import re
 matches={}
 completed_days=[]
 for group in fixtures['it']:
  games=group.get('it',[])
  numbers={m.get('day',group.get('day')) for m in games}
  if len(games)==9 and all(m.get('st')==2 for m in games) and len(numbers)==1:
   number=next(iter(numbers))
   if isinstance(number,int):completed_days.append(number)
 state['last_completed_day']=max(completed_days,default=None)
 for day in fixtures['it']:
  for m in day.get('it',[]):
   if m.get('st')==2 and m.get('mi') and isinstance(m.get('day',day.get('day')),int):
    d=m.get('day',day.get('day'))
    for side in ('t1','t2'):
     tid=str(m.get(side) or m.get(side+'i'))
     matches.setdefault(tid,[]).append((d,str(m['mi']),side))
 cache=state.setdefault('recent_stats_cache',{})
 linecache=state.setdefault('completed_lineup_cache',{})
 season_year=datetime.now(timezone.utc).year-(datetime.now(timezone.utc).month<7)
 season=f'{season_year}/{season_year+1}'
 if cache.get('season')!=season:
  cache.clear();cache['season']=season;linecache.clear()
 count=0;requests=0;blocked=False
 for p in state['players']:
  games=sorted(matches.get(p['team_id'],[]),reverse=True)[:5]
  key=','.join(mid for _,mid,_ in games)
  entry=cache.get(p['id'],{})
  if key and entry.get('key')==key:
   p['recent_stats']=entry['stats'];count+=1;continue
  if not games or blocked or requests>=60:continue
  try:
   starters={}
   for d,mid,side in games:
    if mid not in linecache:
     time.sleep(1);requests+=1
     detail=api(f'matches/{mid}/details',token)
     if all(isinstance(detail.get(s+'lp'),list) and len(detail[s+'lp'])==11 for s in ('t1','t2')):
      linecache[mid]={s:[str(x['i']) for x in detail[s+'lp']] for s in ('t1','t2')}
    if mid in linecache:starters[d]=p['id'] in linecache[mid][side]
   time.sleep(1);requests+=1
   perf=api(f"competitions/1/players/{p['id']}/performance",token)
   seasons=[s for s in perf.get('it',[]) if s.get('n')=='Bundesliga' and s.get('ti')==season]
   if len(seasons)!=1:continue
   byday={x.get('day'):x for x in seasons[0].get('ph',[]) if x.get('mdst')==2 and str(x.get('pt'))==p['team_id']}
   recent=[]
   for d,mid,side in games:
    x=byday.get(d,{})
    mp=x.get('mp')
    minutes=int(mp) if isinstance(mp,int) and 0<=mp<=130 else None
    if isinstance(mp,str) and re.fullmatch(r"[0-9]{1,3}'?",mp):minutes=int(mp.rstrip("'"))
    points=x.get('p')
    recent.append({'day':d,'minutes':minutes,'points':points if isinstance(points,(int,float)) else None,'started':starters.get(d)})
   stats={'games':recent,'start_rate':sum(starters.values())/len(games) if len(starters)==len(games) else None,'minutes':sum(x['minutes'] for x in recent) if all(x['minutes'] is not None for x in recent) else None,'points_average':sum(x['points'] for x in recent)/len(recent) if all(x['points'] is not None for x in recent) else None}
   p['recent_stats']=stats;count+=1
   if all(x['started'] is not None for x in recent):cache[p['id']]={'key':key,'stats':stats}
  except urllib.error.HTTPError as e:
   if e.code in (401,403,429):blocked=True
  except (ValueError,TypeError,KeyError,AttributeError,OSError):pass
 print(f'ManagerLab Spielhistorie: {count}/{len(state["players"])} Spieler, {requests} Zusatzabrufe; Startelfquote bekannt: {sum(p.get("recent_stats",{}).get("start_rate") is not None for p in state["players"])}',flush=True)
class ArticleLinks(HTMLParser):
 def __init__(self,base,pattern):
  super().__init__();self.base=base;self.pattern=pattern;self.items=[];self.href=None;self.parts=[]
 def handle_starttag(self,tag,attrs):
  if tag=='a':
   self.href=dict(attrs).get('href');self.parts=[]
 def handle_data(self,data):
  if self.href:self.parts.append(data)
 def handle_endtag(self,tag):
  if tag=='a' and self.href:
   url=urljoin(self.base,self.href);title=' '.join(' '.join(self.parts).split())
   if urlparse(url).hostname==urlparse(self.base).hostname and self.pattern(urlparse(url).path) and len(title)>=20 and not any(i['url']==url for i in self.items):
    self.items.append({'title':title,'url':url,'date':None})
   self.href=None
def website_news(name,url,pattern):
 parser=ArticleLinks(url,pattern);parser.feed(fetch(url).decode('utf-8',errors='replace'))
 if not parser.items:raise ValueError('Keine Artikellinks erkannt')
 state['news'][name]=parser.items[:30]
def predictions():
 website_news('LigaInsider.de','https://www.ligainsider.de/',lambda p: p.rstrip('/').split('/')[-1].rsplit('-',1)[-1].isdigit() and len(p.split('/'))>=3)
def news(name,url):
 root=ET.fromstring(fetch(url));items=[]
 for item in root.findall('.//item')[:30]:
  items.append({'title':item.findtext('title'),'url':item.findtext('link'),'date':item.findtext('pubDate')})
 if not items:raise ValueError('Keine RSS-Einträge erkannt')
 state['news'][name]=items
def estimate_lineups():
 import unicodedata,re
 def norm(s):
  return ''.join(c for c in unicodedata.normalize('NFKD',str(s).lower()) if not unicodedata.combining(c))
 def evidence(p):
  matches=[]
  name=norm(p['name']).strip()
  if not name:return matches
  for source,items in state['news'].items():
   if not state['sources'].get(source,{}).get('ok'):continue
   for a in items:
    title=norm(a.get('title') or '')
    if not re.search(r'\b'+re.escape(name)+r'\b',title):continue
    try:
     date=parsedate_to_datetime(a['date'])
     if date.tzinfo is None:date=date.replace(tzinfo=timezone.utc)
     age=(datetime.now(timezone.utc)-date).total_seconds()/86400
     if not 0<=age<=7:continue
    except (TypeError,ValueError,KeyError,OverflowError):continue
    risk=bool(re.search(r'fallt aus|fehlt|gesperrt|muss pausieren|nicht einsatzbereit|verletzungsbedingt',title))
    recovery=bool(re.search(r'wieder fit|einsatzbereit|ruckkehr|comeback',title))
    if risk and not recovery:matches.append(dict(a,source=source,signal='Ausfallhinweis',age=age))
    elif recovery:matches.append(dict(a,source=source,signal='Rueckkehrhinweis',age=age))
  return sorted(matches,key=lambda a:a['age'])
 def rate(p):
  avg=p.get('average')
  quality=max(0,min(1,(avg or 0)/200)) if isinstance(avg,(int,float)) else 0
  market=max(0,p.get('market') or 0)
  role=min(1,math.log1p(market)/math.log(51))
  ev=evidence(p)
  risk=bool(ev and ev[0]['signal']=='Ausfallhinweis')
  # Market value is only a proxy for role, not a measured starting probability.
  stats=p.get('recent_stats',{})
  factors=[(role,.65),(quality,.35)]
  if stats.get('start_rate') is not None:factors.append((stats['start_rate'],2.0))
  if stats.get('minutes') is not None:factors.append((min(1,stats['minutes']/(90*len(stats['games']))),1.0))
  if stats.get('points_average') is not None:factors.append((max(0,min(1,stats['points_average']/200)),.7))
  score=sum(v*w for v,w in factors)/sum(w for v,w in factors)-(2 if risk else 0)
  p['lineup_model']={'score':round(score,4),'availability':'Ausfallhinweis' if risk else 'Unbekannt','evidence':ev[:5],'starts':stats.get('start_rate'),'recent_form':stats.get('points_average'),'minutes':stats.get('minutes'),'start_probability':None}
  return score
 for p in state['players']:rate(p)
 print('ManagerLab Modell: Marktwert-Rollenproxy, Punkteschnitt und datierte Personalhinweise; Startelfquote/Form/Einsatzwahrscheinlichkeit nicht verifiziert',flush=True)
 formations=[(1,3,4,3),(1,4,4,2),(1,4,3,3),(1,3,5,2),(1,4,5,1),(1,5,3,2),(1,5,4,1)]
 for club in sorted({p['club'] for p in state['players']}):
  pool=[p for p in state['players'] if p['club']==club and p.get('name')]
  best=None
  for formation in formations:
   chosen=[]
   for pos,count in zip(('TOR','ABW','MIT','ANG'),formation):
    chosen.extend(sorted([p for p in pool if p['position']==pos],key=lambda p:p['lineup_model']['score'],reverse=True)[:count])
   if len(chosen)==11:
    score=sum(p['lineup_model']['score'] for p in chosen)
    if best is None or score>best[0]:best=(score,formation,chosen)
  if not best:continue
  _,formation,chosen=best
  related=[]
  for source,items in state['news'].items():
   for a in items:
    title=norm(a.get('title') or '')
    if any(len(norm(p['name']).split()[-1])>=5 and re.search(r'\b'+re.escape(norm(p['name']).split()[-1])+r'\\b',title) for p in chosen if p.get('name')):
     related.append(dict(a,source=source))
  state['lineups'][club]={'formation':'-'.join(map(str,formation[1:])), 'names':[p['name'] for p in chosen], 'ids':[p['id'] for p in chosen], 'time':now(),'source':'ManagerLab – Rollenproxy, Punkteschnitt und datierte Personalhinweise','related':related[:15], 'model_details':[dict(name=p['name'],**p['lineup_model']) for p in chosen]}
def validate_lineups():
 clubs=sorted({p['club'] for p in state['players']})
 valid=0
 slots=0
 for club in clubs:
  l=state['lineups'].get(club,{})
  names=l.get('names',[])
  ids=l.get('ids',[])
  roster={p['id']:p['name'] for p in state['players'] if p['club']==club}
  formation=l.get('formation','')
  ok=len(names)==11 and len(ids)==11 and len(set(ids))==11 and all(n and roster.get(i)==n for i,n in zip(ids,names)) and formation in {'3-4-3','4-4-2','4-3-3','3-5-2','4-5-1','5-3-2','5-4-1'}
  valid+=int(ok)
  slots+=len(set(i for i,n in zip(ids,names) if n and roster.get(i)==n))
  print(f"Aufstellung: {club} | {formation or '-'} | {len(names)}/11 | {'OK' if ok else 'UNVOLLSTAENDIG'} | "+' ; '.join(f'{n} [{i}]' for i,n in zip(ids,names)),flush=True)
 complete=len(clubs)==18 and valid==18 and slots==198 and len(state['lineups'])==18
 state['lineup_validation']={'clubs':len(clubs),'complete_lineups':valid,'named_slots':slots,'complete':complete,'checked':now()}
 print(f"ManagerLab Aufstellungspruefung: {valid}/18 vollstaendige Aufstellungen, {slots}/198 Spielernamen | {'OK' if complete else 'WARNUNG'}",flush=True)
 if not complete:raise ValueError('Aufstellungen unvollstaendig')
def sync():
 if not lock.acquire(False):return
 try:
  config=json.loads(Path('sources.json').read_text(encoding='utf-8'))
  allowed={'Kickbase','LigaInsider.de','Kicker','Sportschau','Bundesliga.de','Transfermarkt.de','ManagerLab Prognosen','Aufstellungsprüfung'}
  for key in ('sources','news'):
   state[key]={k:v for k,v in state[key].items() if k in allowed}
  state['lineups']={}
  state['source_links']=config['official_links']
  status('Kickbase',kickbase)
  status('LigaInsider.de',predictions)
  status('Kicker',lambda:news('Kicker','https://newsfeed.kicker.de/news/bundesliga'))
  status('Sportschau',lambda:news('Sportschau','https://www.sportschau.de/fussball/bundesliga/index~rss2.xml'))
  status('Bundesliga.de',lambda:website_news('Bundesliga.de','https://www.bundesliga.com/de/bundesliga/news',lambda p:p.startswith('/de/bundesliga/news/') and len(p)>25))
  status('Transfermarkt.de',lambda:news('Transfermarkt.de',config['transfermarkt_rss']))
  status('ManagerLab Prognosen',estimate_lineups)
  status('Aufstellungsprüfung',validate_lineups)
  state['finished']=now();Path('cache.tmp').write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8');Path('cache.tmp').replace('cache.json')
 finally:lock.release()
def loop():
 while True:
  start=time.monotonic();sync();time.sleep(max(1,3600-(time.monotonic()-start)))
class Handler(SimpleHTTPRequestHandler):
 def do_GET(self):
  if self.path=='/api/state':
   b=json.dumps(state,ensure_ascii=False).encode();self.send_response(200);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b)
  elif self.path in ('/','/index.html'):self.path='/index.html';super().do_GET()
  else:self.send_error(404)
 def do_POST(self):
  if self.path!='/api/sync':return self.send_error(404)
  threading.Thread(target=sync,daemon=True).start();self.send_response(202);self.end_headers()
if __name__=='__main__':
 threading.Thread(target=loop,daemon=True).start();print('ManagerLab: http://127.0.0.1:8765');ThreadingHTTPServer(('127.0.0.1',8765),Handler).serve_forever()

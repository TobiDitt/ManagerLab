import os,json,time,threading,urllib.request,xml.etree.ElementTree as ET
from pathlib import Path
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)
state={'sources':{},'news':{},'players':[],'lineups':{},'history':{}}
try: state.update(json.loads(Path('cache.json').read_text(encoding='utf-8')))
except (OSError,ValueError): pass
lock=threading.Lock()
def now(): return datetime.now(timezone.utc).isoformat()
def fetch(url,token=None):
 h={'User-Agent':'ManagerLab private reader/1.0','Accept':'application/json, application/rss+xml, application/xml, text/xml'}
 if token:h['Authorization']='Bearer '+token
 with urllib.request.urlopen(urllib.request.Request(url,headers=h),timeout=20) as r:return r.read(8_000_000)
def api(path,token):return json.loads(fetch('https://api.kickbase.com/v4/'+path,token))
def status(name,fn):
 s=state['sources'].setdefault(name,{})
 s['attempt']=now()
 try: fn();s.update(ok=True,success=now(),message='Abruf erfolgreich')
 except Exception as e:s.update(ok=False,message=type(e).__name__ + ": Abruf fehlgeschlagen oder Zugang fehlt")
def kickbase():
 token=os.getenv('KICKBASE_TOKEN')
 if not token:raise ValueError('KICKBASE_TOKEN fehlt; kein Live-Zugriff')
 fixtures=api('competitions/1/matchdays',token)
 teams={}
 for day in fixtures['it']:
  for m in day.get('it',[]):
   for prefix in ('t1','t2'):
    if m.get(prefix+'i') and m.get(prefix+'n'):teams[str(m[prefix+'i'])]=m[prefix+'n']
 if len(teams)!=18:raise ValueError('Teamformat nicht erkannt oder unvollständig')
 rows=[]
 for tid,name in teams.items():
  for p in api(f'competitions/1/teams/{tid}/teamprofile',token)['it']:
   rows.append({'id':str(p['i']),'name':p['n'],'club':name,'position':{1:'TOR',2:'ABW',3:'MIT',4:'ANG'}.get(p.get('pos'),'–'),'market':p['mv']/1e6,'trend':p.get('mvt',0)/1e6,'average':p.get('ap'),'chance':None})
  time.sleep(.5)
 if not rows:raise ValueError('Keine Spieler erhalten')
 state['players']=rows
 for p in rows:
  hist=state['history'].setdefault(p['id'],[]);hist.append([now(),p['market']]);del hist[:-24*30]
def predictions():
 token=os.getenv('KICKBASE_TOKEN')
 if not token:raise ValueError('Kickbase-Token für LigaInsider-Prognosegrafiken fehlt')
 raw=api('base/predictions/teams/1',token);items=raw if isinstance(raw,list) else raw['it'];out={}
 for p in items:
  path=p.get('plpim')
  if path:out[p['tn']]={'image':'https://kickbase.b-cdn.net/'+path.lstrip('/') if not path.startswith('https://') else path,'time':p.get('ts')}
 if not out:raise ValueError('Keine Prognosegrafiken verfügbar')
 state['lineups']=out
def news(name,url):
 root=ET.fromstring(fetch(url));items=[]
 for item in root.findall('.//item')[:30]:
  items.append({'title':item.findtext('title'),'url':item.findtext('link'),'date':item.findtext('pubDate')})
 if not items:raise ValueError('Keine RSS-Einträge erkannt')
 state['news'][name]=items
def extra_sources():
 config=json.loads(Path('sources.json').read_text(encoding='utf-8'))
 for name,url in [('Transfermarkt',config.get('transfermarkt_rss',''))]+[('Instagram · '+club,url) for club,url in config.get('instagram_feeds',{}).items()]:
  if url:status(name,lambda:news(name,url))
  else:status(name,lambda:(_ for _ in ()).throw(ValueError('Autorisierter Feed nicht konfiguriert')))
 if not config.get('instagram_feeds'):status('Instagram · Vereine',lambda:(_ for _ in ()).throw(ValueError('Autorisierte Vereinsfeeds fehlen')))
 state['source_links']=config.get('official_links',{})
def sync():
 if not lock.acquire(False):return
 try:
  status('Kickbase',kickbase);status('LigaInsider via Kickbase',predictions)
  for name,default in [('Kicker','https://newsfeed.kicker.de/news/bundesliga'),('Sportschau','https://www.sportschau.de/fussball/bundesliga/index~rss2.xml'),('Bundesliga',''),('Vereine','')]:
   url=os.getenv(name.upper()+'_RSS',default)
   if url:status(name,lambda:news(name,url))
   else:status(name,lambda:(_ for _ in ()).throw(ValueError('RSS-URL noch nicht konfiguriert')))
  status('Zusatzquellen-Konfiguration',extra_sources)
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

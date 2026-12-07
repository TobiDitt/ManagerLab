import os,json,shutil
from pathlib import Path
import server
if os.getenv('ALLOW_PUBLIC_DATA') == 'yes':
    server.sync()
else:
    server.state['sources']={'Freigabe':{'ok':False,'message':'Öffentliche Datenfreigabe noch nicht bestätigt'}}
    server.state['finished']=server.now()
    server.state['players']=[];server.state['history']={};server.state['news']={};server.state['lineups']={}
Path('site').mkdir(exist_ok=True)
shutil.copy('index.html','site/index.html')
Path('site/state.json').write_text(json.dumps(server.state,ensure_ascii=False),encoding='utf-8')

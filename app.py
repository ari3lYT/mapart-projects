from __future__ import annotations
import io,os,re,json,sqlite3,secrets,time,zipfile,threading,shutil,math,gzip
from pathlib import Path
from collections import Counter,defaultdict
from contextlib import closing,contextmanager
from functools import wraps
from concurrent.futures import ThreadPoolExecutor
from flask import Flask,request,jsonify,session,send_file,g,abort
from werkzeug.security import generate_password_hash,check_password_hash
from PIL import Image
import nbtlib
from structure_parser import parse_uploaded_artifact
from map_effort import analyze_carpet_layout
ROOT=Path(os.environ.get('MAPART_PROJECTS_DATA',"instance"))
ROOT.mkdir(parents=True,exist_ok=True)
DB=ROOT/'projects.sqlite3'
app=Flask(__name__,static_folder='static',static_url_path='/static')
app.secret_key = os.environ.get('MAPART_PROJECTS_SECRET') or secrets.token_hex(32)
app.config.update(MAX_CONTENT_LENGTH=512*1024*1024,SESSION_COOKIE_NAME='mapart_projects_session',SESSION_COOKIE_PATH='/mapart/',SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SECURE=os.environ.get('MAPART_PROJECTS_SECURE','0')=='1',SESSION_COOKIE_SAMESITE='Lax',PERMANENT_SESSION_LIFETIME=2592000)
worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix='mapart-import')
rate_limits={}
SCHEMA='''
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,title TEXT NOT NULL,note TEXT NOT NULL DEFAULT '',created REAL NOT NULL,lease_hours INTEGER NOT NULL DEFAULT 72);
CREATE TABLE IF NOT EXISTS members(id INTEGER PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),login TEXT NOT NULL COLLATE NOCASE,name TEXT NOT NULL,password_hash TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'builder',created REAL NOT NULL,UNIQUE(project_id,login));
CREATE TABLE IF NOT EXISTS maps(id INTEGER PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),row_index INTEGER NOT NULL,col_index INTEGER NOT NULL,title TEXT NOT NULL,filename TEXT NOT NULL,source_path TEXT NOT NULL,preview_path TEXT NOT NULL,block_count INTEGER NOT NULL,materials TEXT NOT NULL,effort TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'free',assigned_to INTEGER REFERENCES members(id),platform_id INTEGER REFERENCES platforms(id),started REAL,expires REAL,submitted REAL,completed REAL,screenshot_path TEXT,note TEXT NOT NULL DEFAULT '',review_note TEXT NOT NULL DEFAULT '',UNIQUE(project_id,row_index,col_index));
CREATE TABLE IF NOT EXISTS platforms(id INTEGER PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),name TEXT NOT NULL,coordinates TEXT NOT NULL DEFAULT '',guide TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),status TEXT NOT NULL,done INTEGER NOT NULL DEFAULT 0,total INTEGER NOT NULL DEFAULT 0,message TEXT NOT NULL DEFAULT '',created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,project_id TEXT NOT NULL,map_id INTEGER,user_id INTEGER,action TEXT NOT NULL,note TEXT NOT NULL DEFAULT '',created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS map_project_status ON maps(project_id,status);
CREATE INDEX IF NOT EXISTS member_project ON members(project_id,id);
'''
def connection():
 db=sqlite3.connect(DB,timeout=20,isolation_level=None);db.row_factory=sqlite3.Row;db.execute('PRAGMA foreign_keys=ON');db.execute('PRAGMA journal_mode=WAL');return db
@contextmanager
def transaction():
 db=connection()
 try:db.execute('BEGIN IMMEDIATE');yield db;db.commit()
 except:db.rollback();raise
 finally:db.close()
with closing(connection()) as db:
 db.executescript(SCHEMA)
 db.execute("UPDATE jobs SET status='error',message='Обработка прервалась при перезапуске. Загрузите архив повторно.' WHERE status IN ('queued','running')")
def error(message,status=400):return jsonify(error=message),status
@app.errorhandler(413)
def oversized(e):return error('Загрузка больше 512 МБ.',413)
def token():
 if not session.get('csrf'):session['csrf']=secrets.token_urlsafe(24)
 return session['csrf']
@app.before_request
def protect():
 if request.method not in {'GET','HEAD','OPTIONS'}:
  origin=request.headers.get('Origin')
  allowed={request.host_url.rstrip('/')}
  allowed.update(item.strip().rstrip('/') for item in os.environ.get('MAPART_PROJECTS_ALLOWED_ORIGINS','').split(',') if item.strip())
  if origin and origin not in allowed:abort(403)
  if not secrets.compare_digest(request.headers.get('X-CSRF-Token',''),session.get('csrf','!')):return error('Обновите страницу и повторите действие.',403)
@app.after_request
def headers(response):
 response.headers['Cache-Control']='private, no-store';response.headers['X-Content-Type-Options']='nosniff';return response

def limited(key,maximum,seconds=900):
 now=time.time();ip=request.remote_addr;ident=(ip,key)
 times=[x for x in rate_limits.get(ident,[]) if now-x<seconds]
 rate_limits[ident]=times+[now]
 if len(rate_limits)>10000:
  for k in list(rate_limits)[:2000]:rate_limits.pop(k,None)
 return len(times)>=maximum

def member_for(pid,db):
 uid=(session.get('members') or {}).get(pid)
 return db.execute('SELECT id,project_id,login,name,role FROM members WHERE id=? AND project_id=?',(uid,pid)).fetchone() if uid else None

def require_member(admin=False):
 def decorator(fn):
  @wraps(fn)
  def wrapped(pid,*args,**kwargs):
   with closing(connection()) as db:user=member_for(pid,db)
   if user is None:return error('Войдите в этот проект.',401)
   if admin and user['role']!='admin':return error('Нужны права администратора проекта.',403)
   g.user=user;return fn(pid,*args,**kwargs)
  return wrapped
 return decorator

def login_member(pid,uid):
 members=dict(session.get('members') or {});members[pid]=uid;session['members']=members;session.permanent=True

def validate_account(data):
 login=str(data.get('login','')).strip();password=str(data.get('password',''));name=str(data.get('name') or login).strip()[:40]
 if not re.fullmatch(r'[A-Za-z0-9_]{3,32}',login) or not 10<=len(password)<=200:raise ValueError('Логин: 3–32 латинских буквы, цифры или _. Пароль: не менее 10 символов.')
 return login,password,name

@app.get('/')
@app.get('/p/<pid>/')
def index(pid=None):return send_file(Path(__file__).parent/'static/index.html')
@app.get('/healthz')
def health():return {'ok':True}
@app.get('/api/session')
def session_state():
 projects=[]
 with closing(connection()) as db:
  for pid in (session.get('members') or {}):
   user=member_for(pid,db)
   if user:
    row=db.execute('SELECT id,title FROM projects WHERE id=?',(pid,)).fetchone()
    if row:projects.append(dict(row)|{'role':user['role']})
 return {'csrf':token(),'projects':projects}

@app.post('/api/projects')
def create_project():
 if limited('create',5,3600):return error('Лимит создания проектов. Попробуйте через час.',429)
 data=request.get_json(silent=True) or {}
 try:login,password,name=validate_account(data)
 except ValueError as e:return error(str(e))
 title=str(data.get('title','')).strip()[:100]
 if not title:return error('Укажите название проекта.')
 pid=secrets.token_hex(16);now=time.time();hashed=generate_password_hash(password)
 with transaction() as db:
  if db.execute('SELECT COUNT(*) FROM projects').fetchone()[0]>=500:return error('Лимит проектов на сервере.',429)
  db.execute('INSERT INTO projects(id,title,note,created) VALUES(?,?,?,?)',(pid,title,str(data.get('note',''))[:2000],now))
  uid=db.execute("INSERT INTO members(project_id,login,name,password_hash,role,created) VALUES(?,?,?,?,'admin',?)",(pid,login,name,hashed,now)).lastrowid
 login_member(pid,uid);(ROOT/pid).mkdir(mode=0o700)
 return {'id':pid,'url':f'/mapart/p/{pid}/'},201

@app.post('/api/projects/<pid>/auth')
def authenticate(pid):
 if limited('auth',25):return error('Слишком много попыток входа. Подождите 15 минут.',429)
 data=request.get_json(silent=True) or {}
 try:login,password,name=validate_account(data)
 except ValueError as e:return error(str(e))
 with transaction() as db:
  if not db.execute('SELECT 1 FROM projects WHERE id=?',(pid,)).fetchone():abort(404)
  user=db.execute('SELECT * FROM members WHERE project_id=? AND login=?',(pid,login)).fetchone()
  if data.get('action')=='register':
   if user:return error('Логин в этом проекте занят.',409)
   if db.execute('SELECT COUNT(*) FROM members WHERE project_id=?',(pid,)).fetchone()[0]>=1000:return error('Лимит участников проекта.',429)
   uid=db.execute("INSERT INTO members(project_id,login,name,password_hash,role,created) VALUES(?,?,?,?,'builder',?)",(pid,login,name,generate_password_hash(password),time.time())).lastrowid
  else:
   if not user or not check_password_hash(user['password_hash'],password):return error('Неверный логин или пароль.',401)
   uid=user['id']
 login_member(pid,uid);return {'ok':True}

@app.post('/api/projects/<pid>/logout')
def logout(pid):
 members=dict(session.get('members') or {});members.pop(pid,None);session['members']=members;return {'ok':True}

def map_payload(m):
 keys=['id','row_index','col_index','title','filename','block_count','status','assigned_to','platform_id','started','expires','submitted','completed','note','review_note','builder']
 value={k:m[k] for k in keys};pid=m['project_id'];value['materials']=json.loads(m['materials']);value['effort']=json.loads(m['effort']);value['preview']=f'/mapart/api/projects/{pid}/maps/{m["id"]}/preview';value['screenshot']=f'/mapart/api/projects/{pid}/maps/{m["id"]}/screenshot' if m['screenshot_path'] else None
 return value

@app.get('/api/projects/<pid>')
def project_state(pid):
 with transaction() as db:
  project=db.execute('SELECT * FROM projects WHERE id=?',(pid,)).fetchone()
  if not project:abort(404)
  user=member_for(pid,db)
  db.execute("UPDATE maps SET status='free',assigned_to=NULL,platform_id=NULL,started=NULL,expires=NULL WHERE project_id=? AND status='building' AND expires<?",(pid,time.time()))
  maps=db.execute('SELECT m.*,u.name AS builder FROM maps m LEFT JOIN members u ON u.id=m.assigned_to WHERE m.project_id=? ORDER BY row_index,col_index',(pid,)).fetchall()
  platforms=[dict(r) for r in db.execute('SELECT * FROM platforms WHERE project_id=? ORDER BY id',(pid,))]
  people=[dict(r) for r in db.execute("SELECT u.id,u.name,u.role,COUNT(CASE WHEN m.status='done' THEN 1 END) AS completed,COALESCE(SUM(CASE WHEN m.status='done' THEN m.block_count ELSE 0 END),0) AS blocks FROM members u LEFT JOIN maps m ON m.assigned_to=u.id WHERE u.project_id=? GROUP BY u.id ORDER BY completed DESC,u.name",(pid,))]
  job=db.execute('SELECT id,status,done,total,message FROM jobs WHERE project_id=? ORDER BY created DESC LIMIT 1',(pid,)).fetchone()
  events=[dict(r) for r in db.execute('SELECT e.action,e.note,e.created,e.map_id,u.name FROM events e LEFT JOIN members u ON u.id=e.user_id WHERE e.project_id=? ORDER BY e.id DESC LIMIT 30',(pid,))]
 return {'project':dict(project),'user':dict(user) if user else None,'csrf':token(),'maps':[map_payload(m) for m in maps],'platforms':platforms,'members':people,'job':dict(job) if job else None,'events':events}

@app.patch('/api/projects/<pid>')
@require_member(True)
def update_project(pid):
 data=request.get_json(silent=True) or {};title=str(data.get('title','')).strip()[:100];note=str(data.get('note',''))[:2000]
 if not title:return error('Укажите название.')
 with transaction() as db:db.execute('UPDATE projects SET title=?,note=? WHERE id=?',(title,note,pid))
 return {'ok':True}

@app.post('/api/projects/<pid>/platforms')
@require_member(True)
def add_platform(pid):
 data=request.get_json(silent=True) or {};name=str(data.get('name','')).strip()[:80]
 if not name:return error('Укажите название площадки.')
 with transaction() as db:
  if db.execute('SELECT COUNT(*) FROM platforms WHERE project_id=?',(pid,)).fetchone()[0]>=100:return error('Допустимо до 100 площадок.')
  db.execute('INSERT INTO platforms(project_id,name,coordinates,guide) VALUES(?,?,?,?)',(pid,name,str(data.get('coordinates',''))[:200],str(data.get('guide',''))[:2000]))
 return {'ok':True}

def event(db,pid,mid,uid,action,note=''):db.execute('INSERT INTO events(project_id,map_id,user_id,action,note,created) VALUES(?,?,?,?,?,?)',(pid,mid,uid,action,note,time.time()))
def owned_map(db,pid,mid):return db.execute('SELECT * FROM maps WHERE id=? AND project_id=?',(mid,pid)).fetchone()
@app.post('/api/projects/<pid>/maps/<int:mid>/<action>')
@require_member()
def change_map(pid,mid,action):
 data=request.get_json(silent=True) or {};uid=g.user['id'];admin=g.user['role']=='admin';now=time.time()
 with transaction() as db:
  item=owned_map(db,pid,mid)
  if not item:abort(404)
  if action=='take':
   if item['status']!='free':return error('Карту уже взял другой участник.',409)
   if db.execute("SELECT 1 FROM maps WHERE project_id=? AND assigned_to=? AND status IN ('building','review')",(pid,uid)).fetchone():return error('У вас уже есть активная карта.',409)
   platform_id=data.get('platformId')
   if platform_id:
    platform=db.execute('SELECT * FROM platforms WHERE id=? AND project_id=?',(platform_id,pid)).fetchone()
    if not platform:return error('Площадка не найдена.')
    if db.execute("SELECT 1 FROM maps WHERE project_id=? AND platform_id=? AND status='building'",(pid,platform_id)).fetchone():return error('Площадка занята.',409)
   lease=db.execute('SELECT lease_hours FROM projects WHERE id=?',(pid,)).fetchone()[0]
   db.execute("UPDATE maps SET status='building',assigned_to=?,platform_id=?,started=?,expires=?,note='',review_note='' WHERE id=? AND project_id=? AND status='free'",(uid,platform_id,now,now+lease*3600,mid,pid))
  elif action=='cancel':
   if (item['assigned_to']!=uid and not admin) or item['status'] not in {'building','review'}:return error('Эту карту нельзя освободить.',403)
   db.execute("UPDATE maps SET status='free',assigned_to=NULL,platform_id=NULL,started=NULL,expires=NULL,screenshot_path=NULL,note='',review_note='' WHERE id=? AND project_id=?",(mid,pid))
  elif action in {'approve','reject'}:
   if not admin:return error('Нужны права администратора проекта.',403)
   if item['status']!='review':return error('Карта уже обработана.',409)
   note=str(data.get('note','')).strip()[:500]
   if action=='reject' and len(note)<3:return error('Укажите причину возврата.')
   db.execute('UPDATE maps SET status=?,completed=?,review_note=?,expires=?,platform_id=NULL WHERE id=? AND project_id=?',('done' if action=='approve' else 'building',now if action=='approve' else None,note, None if action=='approve' else now+72*3600,mid,pid))
  else:abort(404)
  event(db,pid,mid,uid,action,str(data.get('note',''))[:500])
 return {'ok':True}

@app.post('/api/projects/<pid>/maps/<int:mid>/submit')
@require_member()
def submit_map(pid,mid):
 upload=request.files.get('screenshot')
 if not upload:return error('Добавьте скриншот готовой карты.')
 payload=upload.read(8*1024*1024+1)
 if len(payload)>8*1024*1024:return error('Скриншот больше 8 МБ.')
 try:
  image=Image.open(io.BytesIO(payload));image.load()
  if image.width*image.height>16_000_000:raise ValueError()
  image=image.convert('RGB');image.thumbnail((2560,2560));out=io.BytesIO();image.save(out,'JPEG',quality=88)
 except Exception:return error('Нужен скриншот PNG, JPEG или WebP до 16 мегапикселей.')
 with transaction() as db:
  item=owned_map(db,pid,mid)
  if not item:abort(404)
  if item['assigned_to']!=g.user['id'] or item['status']!='building':return error('Это не ваша карта в работе.',403)
  path=ROOT/pid/f'screenshot-{mid}-{secrets.token_hex(8)}.jpg';path.write_bytes(out.getvalue());note=str(request.form.get('note',''))[:500]
  db.execute("UPDATE maps SET status='review',screenshot_path=?,note=?,submitted=?,expires=NULL,platform_id=NULL WHERE id=? AND project_id=?",(str(path),note,time.time(),mid,pid));event(db,pid,mid,g.user['id'],'submit',note)
 return {'ok':True}

@app.get('/api/projects/<pid>/maps/<int:mid>/<kind>')
def map_file(pid,mid,kind):
 with closing(connection()) as db:
  item=owned_map(db,pid,mid)
  if not item:abort(404)
  if kind=='source':
   if not member_for(pid,db):return error('Войдите, чтобы скачать схему.',401)
   path=item['source_path'];mime='application/octet-stream'
  elif kind=='preview':path=item['preview_path'];mime='image/png'
  elif kind=='screenshot':path=item['screenshot_path'];mime='image/jpeg'
  else:abort(404)
 if not path or not Path(path).is_file():abort(404)
 return send_file(path,mimetype=mime,as_attachment=kind=='source',download_name=item['filename'] if kind=='source' else None)

@app.get('/api/projects/<pid>/mosaic')
def mosaic(pid):
 if not re.fullmatch('[a-f0-9]{32}',pid):abort(404)
 path=ROOT/pid/'mosaic.webp'
 if not path.is_file():abort(404)
 return send_file(path,mimetype='image/webp')

@app.post('/api/projects/<pid>/import')
@require_member(True)
def import_archive(pid):
 if limited('upload',8,3600):return error('Лимит загрузок. Попробуйте позже.',429)
 if shutil.disk_usage(ROOT).free < float(os.environ.get('MAPART_PROJECTS_MIN_FREE_GIB', '1')) * 1024**3:return error('На сервере недостаточно места для нового архива.',507)
 if sum(p.stat().st_size for p in ROOT.rglob('*') if p.is_file())>12*1024**3:return error('Лимит хранилища сервиса достигнут.',507)
 upload=request.files.get('archive')
 if not upload:return error('Выберите ZIP-архив со схемами карт.')
 try:columns=max(1,min(100,int(request.form.get('columns','10'))))
 except ValueError:return error('Число колонок: от 1 до 100.')
 with transaction() as db:
  if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():return error('Сейчас обрабатывается другой архив. Повторите через минуту.',429)
  job=secrets.token_hex(16);db.execute("INSERT INTO jobs(id,project_id,status,created) VALUES(?,?,'queued',?)",(job,pid,time.time()))
 path=ROOT/pid/(job+'.zip');upload.save(path)
 worker.submit(process_archive,pid,job,path,columns,g.user['id'])
 return {'job':job},202

def layer_nbt(blocks,min_x,min_y,min_z,width,height,depth):
 names=sorted({b.name for b in blocks});idx={n:i for i,n in enumerate(names)};palette=[]
 for name in names:
  canonical,_,props=name.partition('[');entry={'Name':nbtlib.String(canonical)}
  if props:entry['Properties']=nbtlib.Compound({k:nbtlib.String(v) for k,v in (p.split('=',1) for p in props.rstrip(']').split(','))})
  palette.append(nbtlib.Compound(entry))
 root=nbtlib.File({'DataVersion':nbtlib.Int(3465),'size':nbtlib.List[nbtlib.Int]([width,height,depth]),'palette':nbtlib.List[nbtlib.Compound](palette),'blocks':nbtlib.List[nbtlib.Compound]([nbtlib.Compound({'pos':nbtlib.List[nbtlib.Int]([b.x-min_x,b.y-min_y,b.z-min_z]),'state':nbtlib.Int(idx[b.name])}) for b in blocks]),'entities':nbtlib.List[nbtlib.Compound]()})
 out=io.BytesIO();root.write(out);return gzip.compress(out.getvalue())

def process_archive(pid,job,path,columns,uid):
 staging=ROOT/pid/('staging-'+job);staging.mkdir(mode=0o700);entries=[];total_bytes=0
 try:
  with transaction() as db:db.execute("UPDATE jobs SET status='running' WHERE id=?",(job,))
  with zipfile.ZipFile(path) as archive:
   files=[i for i in archive.infolist() if not i.is_dir() and Path(i.filename).suffix.lower() in {'.nbt','.litematic','.schem'} and not any(p.startswith('.') or p=='__MACOSX' for p in Path(i.filename).parts)]
   if not files:raise ValueError('В архиве нет .nbt, .litematic или .schem.')
   if len(files)>2000 or sum(i.file_size for i in files)>2*1024**3 or any(i.file_size>32*1024**2 for i in files):raise ValueError('Допустимо до 2 000 схем, до 32 МБ на схему и до 2 ГБ суммарно после распаковки.')
   with closing(connection()) as db:
    occupied={(r[0],r[1]) for r in db.execute('SELECT row_index,col_index FROM maps WHERE project_id=?',(pid,))}
   with transaction() as db:db.execute('UPDATE jobs SET total=? WHERE id=?',(len(files),job))
   fallback=0
   for index,info in enumerate(sorted(files,key=lambda f:f.filename)):
    name=Path(info.filename).name
    if len(name)>180:name=name[-180:]
    match=re.search(r'(?:mapart|tile)[_-](?:r)?(\d+)[_-](?:c)?(\d+)',Path(name).stem,re.I)
    if match:
     if match[0].lower().startswith('mapart'):col,row=int(match[1]),int(match[2])
     else:row,col=int(match[1]),int(match[2])
    else:
     while (fallback//columns,fallback%columns) in occupied:fallback+=1
     row,col=divmod(fallback,columns);fallback+=1
    if max(row,col)>500:raise ValueError('Координаты карты больше 500. Используйте mapart_ряд_колонка.nbt.')
    payload=archive.read(info);artifact=parse_uploaded_artifact(name,payload)
    if artifact.kind!='structure' or not artifact.model or not artifact.model.blocks:raise ValueError('Нужна непустая схема: '+name)
    model=artifact.model;width=artifact.preview_image.width;depth=artifact.preview_image.height
    pieces=[]
    if width>128 or depth>128:
     buckets=defaultdict(list)
     for block in model.blocks:buckets[((block.z-model.bounds_min[2])//128,(block.x-model.bounds_min[0])//128)].append(block)
     for (dy,dx),blocks in sorted(buckets.items()):
      x=model.bounds_min[0]+dx*128;z=model.bounds_min[2]+dy*128
      data=layer_nbt(blocks,x,model.bounds_min[1],z,min(128,width-dx*128),model.bounds_max[1]-model.bounds_min[1]+1,min(128,depth-dy*128))
      pieces.append((row+dy,col+dx,f'{Path(name).stem}_{dy}_{dx}.nbt',data,blocks,artifact.preview_image.crop((dx*128,dy*128,min(width,(dx+1)*128),min(depth,(dy+1)*128)))))
    else:pieces=[(row,col,name,payload,model.blocks,artifact.preview_image)]
    for r,c,filename,data,blocks,preview in pieces:
     if (r,c) in occupied:raise ValueError(f'Повтор позиции {r}, {c}. Переименуйте схемы или измените сетку.')
     occupied.add((r,c));stem=f'{r}_{c}';source=staging/(stem+Path(filename).suffix.lower());previewpath=staging/(stem+'.png');source.write_bytes(data);preview.convert('RGBA').save(previewpath,'PNG')
     counts=Counter(b.name for b in blocks);effort=analyze_carpet_layout(blocks)
     entries.append((r,c,filename,source,previewpath,len(blocks),json.dumps(counts,ensure_ascii=False),json.dumps(effort,ensure_ascii=False)))
     if len(entries)>2000:raise ValueError('После нарезки получилось больше 2 000 карт.')
    with transaction() as db:db.execute('UPDATE jobs SET done=?,message=? WHERE id=?',(index+1,f'Обработано схем: {index+1} / {len(files)}',job))
  with transaction() as db:
   if db.execute('SELECT COUNT(*) FROM maps WHERE project_id=?',(pid,)).fetchone()[0]+len(entries)>2000:raise ValueError('В проекте допустимо до 2 000 карт.')
   final=ROOT/pid/('batch-'+job);staging.rename(final)
   for r,c,name,source,preview,count,materials,effort in entries:
    db.execute('INSERT INTO maps(project_id,row_index,col_index,title,filename,source_path,preview_path,block_count,materials,effort) VALUES(?,?,?,?,?,?,?,?,?,?)',(pid,r,c,f'{r}:{c}',name,str(final/source.name),str(final/preview.name),count,materials,effort))
   db.execute("UPDATE jobs SET status='success',message=? WHERE id=?",(f'Добавлено карт: {len(entries)}',job));event(db,pid,None,uid,'import',f'Добавлено карт: {len(entries)}')
  build_mosaic(pid)
 except Exception as exc:
  with transaction() as db:db.execute("UPDATE jobs SET status='error',message=? WHERE id=?",(str(exc)[:400],job))
 finally:
  path.unlink(missing_ok=True);shutil.rmtree(staging,ignore_errors=True)

def build_mosaic(pid):
 with closing(connection()) as db:maps=db.execute('SELECT row_index,col_index,preview_path FROM maps WHERE project_id=?',(pid,)).fetchall()
 if not maps:return
 maxr=max(m['row_index'] for m in maps)+1;maxc=max(m['col_index'] for m in maps)+1
 size=max(1,min(64,2048//max(maxr,maxc)));image=Image.new('RGB',(maxc*size,maxr*size),'#11131d')
 for m in maps:
  with Image.open(m['preview_path']) as part:image.paste(part.convert('RGB').resize((size,size)),(m['col_index']*size,m['row_index']*size))
 target=ROOT/pid/'mosaic.webp';temp=target.with_suffix('.tmp');image.save(temp,'WEBP',quality=85);temp.replace(target)

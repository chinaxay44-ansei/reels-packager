"""Freeze an input list. Give each active editor a unique workdir. No background daemon."""
from pathlib import Path
import argparse,hashlib,json,os,re,sys,datetime,uuid,shutil,itertools
from runtime import load,save,lock
VIDEO={'.mp4','.mov','.m4v','.mkv','.webm','.avi','.mts','.mxf'}
OUT='Reels 成片'
WORK='.reels-work'
CUT=re.compile(r'(?:\s*[-_–—]\s*|\s+)(?:reels?|成片|包装后|已剪辑|精剪|final|export|edited)(?:\s*[-_ ]?\s*v?\d+)?$',re.I)
def natural(p):
    return tuple((0,int(x)) if x.isdigit() else (1,x) for x in re.split(r'([0-9]+)',re.sub(r'(?<=\d)[,，](?=\d)','.',re.sub(r'\s+',' ',p.stem.casefold()))))+( (2,p.name.casefold()), )
def require(ok,msg):
    if not ok:raise ValueError(msg)
def stat_id(path):
    st=path.stat();return [st.st_size,st.st_mtime_ns]
def sha(path):
    d=hashlib.sha256()
    with Path(path).open('rb') as s:
        for b in iter(lambda:s.read(1024*1024),b''):d.update(b)
    return d.hexdigest()
def emit(obj):print(json.dumps(obj,ensure_ascii=False,indent=2))
def queues(root):
    return sorted((root/WORK).glob('*/queue.json'))
def booked(root,except_run=None):
    held=set();active=0
    for f in queues(root):
        if except_run and f.parent==except_run:continue
        for j in load(f)['jobs']:
            if j['state'] in ('running','pending'):held.add(j['name'].casefold())
            if j['state']=='running':active+=1
    return held,active
def candidates(root,args):
    require(root.is_dir(),'Input folder not found')
    out=root/OUT
    require(not out.exists() or (out.is_dir() and out.resolve().parent==root),'Unexpected output directory')
    files=sorted((p for p in root.iterdir() if p.is_file() and p.suffix.lower() in VIDEO and not p.name.startswith(('.','~')) and not p.is_symlink()),key=natural)
    done=set()
    for p in itertools.chain(files,(out.iterdir() if out.is_dir() else ())):
        if p.is_file() and p.suffix.lower() in VIDEO:
            m=CUT.search(p.stem)
            if m:done.add(p.stem[:m.start()].casefold())
            elif p.parent==out:done.add(p.stem.casefold())
    claimed,_=booked(root)
    raw=[f for f in files if not CUT.search(f.stem)]
    suffix=''
    if args.revision:
        require(args.only and re.fullmatch('V[1-9][0-9]*',args.revision),'A revision needs --only and --revision V2 (or next unused number)')
        suffix=' '+args.revision
    if args.only:
        lookup={p.name:p for p in raw}
        require(len(set(args.only))==len(args.only) and all(x in lookup for x in args.only),'--only must use exact original basenames including extension, once each')
        raw=[lookup[x] for x in args.only]
    picked=[];destinations=set()
    for f in raw:
        key=f.stem.casefold()
        target=f.stem+' - Reels'+suffix+'.mp4'
        reason=None
        if f.name.casefold() in claimed:reason='Already reserved by another batch'
        elif (key in done and not args.revision) or (out/target).exists() or (root/target).exists():reason='Edited version already exists'
        if reason:
            if args.only:raise ValueError(reason+' — '+f.name)
            continue
        require(target.casefold() not in destinations,'Two originals share the same output stem. Select one by exact filename.')
        destinations.add(target.casefold())
        picked.append(dict(id=f'{len(picked)+1:03d}',name=f.name,output=target,source_stamp=stat_id(f),state='pending'))
        if args.limit and len(picked)>=args.limit:break
    return picked
def start(root,args):
    require(args.limit is None or args.limit>0,'--limit must be positive')
    require(1<=args.slots<=6,'--slots must be 1 to 6')
    chosen=candidates(root,args)
    if args.dry_run or not chosen:
        return dict(batch=None,count=len(chosen),inputs=[j['name'] for j in chosen])
    run=root/WORK/(datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:7])
    run.mkdir(exist_ok=False,parents=True)
    q=dict(schema=1,root=str(root),slots=args.slots,stopped=False,jobs=chosen)
    save(run/'queue.json',q)
    return dict(batch=str(run),count=len(chosen),slots=args.slots,inputs=[j['name'] for j in chosen])
def paths(run,row):
    root=run.parent.parent
    source=root/row['name'];out=root/OUT/row['output']
    require(source.parent==root and out.parent==root/OUT and out.resolve().parent==root/OUT,'Unsafe media path')
    return source,out
def getrow(q,code):
    return next(r for r in q['jobs'] if r['id']==code)
def claim(run,q,count):
    if q['stopped']:return {'launched':[],'stopped':True}
    require(1<=count<=6,'--count must be 1 to 6')
    other,used=booked(run.parent.parent,run)
    used_here=sum(j['state']=='running' for j in q['jobs'])
    free=min(count,q['slots']-used_here,6-used-used_here)
    launched=[]
    for row in q['jobs']:
        if len(launched)>=free:break
        if row['state']!='pending':continue
        src,out=paths(run,row)
        if not src.is_file() or src.is_symlink() or stat_id(src)!=row['source_stamp'] or out.exists() or row['name'].casefold() in other:
            row.update(state='blocked',reason='Source changed, missing, reserved or destination exists')
            continue
        wd=run/(row['id']+'-'+uuid.uuid4().hex[:8])
        wd.mkdir()
        job=dict(batch=str(run),id=row['id'],source=str(src),output=str(out),work=str(wd),source_stamp=row['source_stamp'])
        save(wd/'job.json',job)
        row.update(state='running',work=wd.name)
        launched.append(job)
    save(run/'queue.json',q)
    return dict(launched=launched,remaining=sum(j['state']=='pending' for j in q['jobs']))
def verify_job(wd,*,check_source=True):
    wd=Path(wd).resolve()
    item=load(wd/'job.json')
    run=wd.parent;q=load(run/'queue.json');r=getrow(q,item['id'])
    require(wd.name==r['work'] and r['state']=='running' and Path(q['root'])==run.parent.parent,'Inactive or superseded job')
    src,out=paths(run,r)
    require(Path(item['source'])==src and Path(item['output'])==out and wd==Path(item['work']),'Wrong job paths')
    if check_source:require(src.is_file() and not src.is_symlink() and stat_id(src)==r['source_stamp'],'Original missing or changed after planning')
    return item
def publish(wd,args):
    # The editor calls publish only after checking actual MP4 visuals and listening.
    run=wd.parent;root=run.parent.parent
    require(root.is_dir() and run.parent.name==WORK,'Unexpected work folder')
    locked=root/WORK/'.lock'
    with lock(locked):job=verify_job(wd)
    rep=load(wd/'audit.json');master=wd/'master.mp4';plan=wd/'plan.json'
    require(master.is_file() and Path(rep['file']).resolve()==master and rep['sha256']==sha(master) and sha(plan)==rep['plan_sha256'],'Verify the current master.mp4 and plan.json first')
    require(rep['speaker_ratio']>=.6 and rep['width']*16==rep['height']*9,'Face time or ratio')
    require((wd/'proof.jpg').is_file(),'Review proof.jpg first')
    out=Path(job['output'])
    out.parent.mkdir(exist_ok=True)
    part=wd/('staged-'+uuid.uuid4().hex+'.mp4')
    try:
        shutil.copyfile(master,part)
        require(sha(part)==rep['sha256'],'Staging copy failed')
        with lock(locked):
            verify_job(wd);q=load(run/'queue.json');row=getrow(q,job['id'])
            if out.exists():
                require(not out.is_symlink() and sha(out)==rep['sha256'],'Output conflict, existing file preserved')
            else:
                # Link a verified staging file atomically and never overwrite an unrelated version.
                try:os.link(part,out)
                except FileExistsError:raise
                except OSError:
                    with out.open('xb') as dst,part.open('rb') as src:shutil.copyfileobj(src,dst)
            require(sha(out)==rep['sha256'],'Delivery hash mismatch')
            note=dict(output=str(out),source=job['source'],sha256=rep['sha256'],frames=rep['frames'],seconds=rep['seconds'],speaker_ratio=rep['speaker_ratio'],note=args.note)
            save(wd/'done.json',note)
            row.update(state='done',sha256=rep['sha256'],note=args.note)
            save(run/'queue.json',q)
        return note
    finally:part.unlink(missing_ok=True)
def status(q,run):
    rows=[]
    for r in q['jobs']:
        t={k:v for k,v in r.items() if k not in ('source_stamp','sha256')}
        if 'work' in t:t['work']=str(run/t['work'])
        if r['state']=='done':
            _,p=paths(run,r);t['verified']=p.is_file() and sha(p)==r['sha256']
        rows.append(t)
    return dict(batch=str(run),slots=q['slots'],stopped=q['stopped'],jobs=rows)
def parse():
    p=argparse.ArgumentParser(description=__doc__)
    sp=p.add_subparsers(dest='mode',required=True)
    a=sp.add_parser('start');a.add_argument('root',type=Path)
    g=a.add_mutually_exclusive_group(required=True)
    g.add_argument('--limit',type=int);g.add_argument('--only',action='append');g.add_argument('--all',action='store_true')
    a.add_argument('--slots',type=int,default=6);a.add_argument('--revision');a.add_argument('--dry-run',action='store_true')
    for k in ['claim','status','stop','release','publish']:
        b=sp.add_parser(k);b.add_argument('path',type=Path)
        if k=='claim':b.add_argument('--count',type=int,default=6)
        if k=='release':b.add_argument('--retry',action='store_true')
        if k=='publish':b.add_argument('--note',default='')
    return p.parse_args()
def main():
    a=parse()
    if a.mode=='start':
        root=a.root.resolve()
        require(root.is_dir() and (root/WORK).resolve().parent==root,'Not a valid project directory')
        if a.dry_run:return start(root,a)
        with lock(root/WORK/'.lock'):return start(root,a)
    p=a.path.resolve()
    if a.mode=='publish':return publish(p,a)
    run=p.parent if a.mode=='release' else p
    require(run.parent.name==WORK and (run/'queue.json').is_file(),'Expected a batch directory or job workdir')
    with lock(run.parent/'.lock'):
        q=load(run/'queue.json')
        require(Path(q['root'])==run.parent.parent,'Incorrect project root')
        if a.mode=='claim':return claim(run,q,a.count)
        if a.mode=='stop':
            q['stopped']=True
            for j in q['jobs']:
                if j['state']=='pending':j['state']='skipped'
        if a.mode=='release':
            job=verify_job(p,check_source=a.retry and not q['stopped'])
            row=getrow(q,job['id'])
            row['state']='pending' if a.retry and not q['stopped'] else 'skipped'
        if a.mode in ('stop','release'):save(run/'queue.json',q)
    return status(q,run)
if __name__=='__main__':
    try:emit(main())
    except (ValueError,OSError,KeyError,StopIteration) as exc:sys.exit('Batch error: '+str(exc))

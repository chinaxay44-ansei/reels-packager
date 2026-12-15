"""Find one media environment and share a machine-wide render allowance per user."""
from pathlib import Path
import argparse,contextlib,ctypes,os,subprocess,sys,json,time,uuid,shutil
HERE=Path(__file__).resolve().parent
CACHE=Path(os.environ.get('LOCALAPPDATA') or (Path.home()/'.cache'))/'reels-packager'
def save(path,obj):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    part=path.with_name('.'+path.name+'.'+uuid.uuid4().hex+'.tmp')
    part.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    os.replace(part,path)
def load(path):
    return json.loads(Path(path).read_text('utf-8-sig'))
@contextlib.contextmanager
def lock(path,block=True):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as h:
        if not h.seek(0,os.SEEK_END):h.write(b'*');h.flush()
        if os.name=='nt':
            import msvcrt
            def take():
                h.seek(0);msvcrt.locking(h.fileno(),msvcrt.LK_NBLCK,1)
            def give():
                h.seek(0);msvcrt.locking(h.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            def take():fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB)
            def give():fcntl.flock(h,fcntl.LOCK_UN)
        while True:
            try:take();break
            except (BlockingIOError,PermissionError):
                if not block:
                    yield False
                    return
                time.sleep(.075)
        try:yield True
        finally:give()
def free_mb():
    if os.name=='nt':
        class Mem(ctypes.Structure):
            _fields_=[('size',ctypes.c_ulong),('load',ctypes.c_ulong),('total',ctypes.c_ulonglong),('free',ctypes.c_ulonglong),('rest',ctypes.c_ulonglong*5)]
        v=Mem();v.size=ctypes.sizeof(v)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(v)):return v.free//2**20
    memfile=Path('/proc/meminfo')
    if memfile.exists():
        for row in memfile.read_text().splitlines():
            if row.startswith('MemAvailable:'):return int(row.split()[1])//1024
    return None
@contextlib.contextmanager
def render_slot():
    while True:
        free=free_mb()
        for n in range(1 if free is None or free<1850 else 2):
            with lock(CACHE/f'heavy-{n}.lock',False) as got:
                if got:
                    print(f'Render slot {n+1}',file=sys.stderr,flush=True)
                    yield n
                    return
        time.sleep(.85)
def thread_budget():
    os.environ.update({k:'1' for k in ('OPENBLAS_NUM_THREADS','NUMEXPR_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','OPENCV_FOR_THREADS_NUM')})
    os.environ['PYTHONUTF8']='1'
    os.environ['PYTHONDONTWRITEBYTECODE']='1'
    os.environ['PYTHONPATH']=os.pathsep.join([str(HERE),*filter(None,[os.environ.get('PYTHONPATH')])])
def find_python(root):
    root=Path(root).resolve()
    env=Path('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    pointer=CACHE/'python.json'
    choices=[]
    if os.environ.get('REELS_PYTHON'):choices.append(Path(os.environ['REELS_PYTHON']))
    if pointer.is_file():choices.append(Path(load(pointer)['python']))
    choices.extend([Path(sys.executable),CACHE/'venv'/env,root/'.venv'/env])
    choices.extend(p/'.venv'/env for p in root.glob('.edit-*') if p.is_dir())
    if os.name=='nt':choices.extend(p/'.venv'/'Scripts/python.exe' for p in root.glob('.reels-*') if p.is_dir())
    probe="import numpy,scipy,cv2,av,soundfile,PIL,json;from PIL import features;print(json.dumps(dict(raqm=features.check('raqm'),av=av.__version__,numpy=numpy.__version__,cv=cv2.__version__,pillow=PIL.__version__,scipy=scipy.__version__,soundfile=soundfile.__version__)))"
    seen=set()
    for exe in choices:
        # Keep venv symlink semantics on macOS/Linux.
        exe=exe.absolute()
        if exe in seen or not exe.is_file():continue
        seen.add(exe)
        try:
            raw=subprocess.run([str(exe),'-B','-X','utf8','-c',probe],capture_output=True,timeout=35)
            if raw.returncode:continue
            info=json.loads(raw.stdout.strip().splitlines()[-1])
            if not info['raqm']:continue
            if not pointer.exists() or Path(load(pointer)['python'])!=exe:save(pointer,{'python':str(exe)})
            return str(exe),info
        except (OSError,ValueError,IndexError,subprocess.TimeoutExpired):continue
    raise SystemExit('No shared media interpreter found. See references/workflow.md for a single shared venv. Set REELS_PYTHON to its python executable.')
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root',type=Path,default=Path.cwd())
    ap.add_argument('mode',choices=['doctor','run','heavy','tool'])
    ap.add_argument('command',nargs=argparse.REMAINDER)
    args=ap.parse_args()
    thread_budget()
    if args.mode=='doctor':
        exe,info=find_python(args.root)
        binaries={n:shutil.which(n) for n in ('ffmpeg','ffprobe','blender')}
        if not binaries['blender'] and Path('D:/blender/blender.exe').is_file():binaries['blender']='D:/blender/blender.exe'
        print(json.dumps(dict(python=exe,**info,**binaries,free_mb=free_mb(),assets=str(HERE.parent/'assets')),ensure_ascii=False))
        return 0 if binaries['ffmpeg'] and binaries['ffprobe'] else 2
    if not args.command:ap.error('Missing program or Python script')
    guard=render_slot() if args.mode in ('heavy','tool') else contextlib.nullcontext()
    with guard:
        cmd=args.command
        if args.mode!='tool':
            exe,_=find_python(args.root)
            cmd=[exe,'-B','-X','utf8',*cmd]
        return subprocess.call(cmd)
if __name__=='__main__':sys.exit(main())

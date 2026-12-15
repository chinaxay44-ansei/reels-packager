"""Prepare frames and overlapping WAVs for the model. Never performs speech or face recognition."""
import argparse,contextlib,json,math,subprocess,wave,sys
from pathlib import Path
from fractions import Fraction
from runtime import thread_budget,load,save,render_slot
thread_budget()
from batch import verify_job,require
from check_reel import inspect,ffprobe
import av,numpy as np
from PIL import Image,ImageDraw,ImageOps
def pcm(cmd,source,path):
    subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-threads','1','-i',str(source),'-map','0:a:0','-vn','-ac','1',*cmd,'-c:a','pcm_s16le','-y',str(path)],check=True)
def listen(source,folder,length=12,overlap=.7):
    """12 s with shared context. File names/manifest use position in the original."""
    folder.mkdir(exist_ok=True,parents=True)
    mono=folder/'mono.wav'
    pcm(['-ar','24000'],source,mono)
    rows=[]
    with contextlib.closing(wave.open(str(mono),'rb')) as s:
        rate=s.getframerate();size=s.getnframes()
        a=0
        while a<size:
            b=min(size,a+round(length*rate))
            f=folder/('part-%03d.wav'%len(rows))
            with wave.open(str(f),'wb') as t:
                t.setparams(s.getparams());s.setpos(a);t.writeframes(s.readframes(b-a))
            rows.append(dict(start=round(a/rate,5),end=round(b/rate,5),file=f.name))
            if b==size:break
            a=b-round(overlap*rate)
    mono.unlink()
    save(folder/'index.json',rows)
    return len(rows)
def snapshot(source,out,indices,rotation=0):
    idx=sorted(set(indices));require(idx and idx[0]>=0,'No valid review frames')
    cells=[];rot=round(rotation/90)*90
    with av.open(str(source)) as r:
        s=r.streams.video[0];s.thread_count=1
        for n,fr in enumerate(r.decode(s)):
            if n!=idx[len(cells)]:continue
            pic=fr.to_image()
            if rot:pic=pic.rotate(rot,expand=True)
            im=ImageOps.contain(pic,(210,372),method=Image.Resampling.LANCZOS)
            cells.append((n,fr.time,im))
            if len(cells)>=len(idx):break
    require(len(cells)==len(idx),'Requested frame was outside the decoded source')
    cols=min(4,len(cells))
    result=Image.new('RGB',(cols*210,math.ceil(len(cells)/cols)*397),(18,21,24))
    draw=ImageDraw.Draw(result)
    for j,(n,time,im) in enumerate(cells):
        x=j%cols*210;y=j//cols*397
        result.paste(im,(x+(210-im.width)//2,y+(372-im.height)//2))
        draw.text((x+5,y+375),f'{n}   {time or 0:.3f} s',fill='white')
    result.save(out,quality=93,subsampling=0)
def mark_quiet(path,duration):
    import soundfile as sf
    amp=[]
    with sf.SoundFile(str(path)) as f:
        rate=f.samplerate
        for arr in f.blocks(blocksize=rate*2,dtype='float32'):
            size=rate//100
            block=arr[:len(arr)//size*size].reshape(-1,size)
            if len(block):amp.extend(np.sqrt(np.mean(block**2,axis=1)))
    if len(amp)<20:return []
    db=20*np.log10(np.array(amp)+1e-7)
    threshold=float(np.clip(np.percentile(db,85)-25,-56,-36))
    below=(db<threshold).astype(np.int8)
    edges=np.where(np.diff(np.r_[0,below,0])!=0)[0].reshape(-1,2)
    return [[i/100,min(j/100,duration)] for i,j in edges if j-i>=14 and i/100<duration]
def frames_clock(src,v):
    details=subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries','packet=pts_time','-of','csv=p=0',str(src)])
    stamps=sorted(float(x.split(b',')[0]) for x in details.splitlines() if x.strip() and x.split(b',')[0] not in (b'',b'N/A'))
    require(stamps,'Could not determine video PTS')
    rate=Fraction(v['avg_frame_rate'] if v.get('avg_frame_rate','0/0')!='0/0' else v['r_frame_rate'])
    require(rate>0,'Missing frame rate')
    drift=np.abs(np.subtract(stamps,stamps[0])*float(rate)-np.arange(len(stamps)))
    bad=np.flatnonzero(drift>.055)
    # A displaced last timestamp does not invalidate the verified CFR prefix.
    mode='cfr'
    if len(bad):
        mode='normalize_first'
        if bad[0]==len(stamps)-1 and len(stamps)>1:
            offset=(stamps[-1]-stamps[0])*float(rate)-(len(stamps)-1)
            mode='last_pts_only' if abs(offset-1)<.055 else 'trim_last_frame'
    return rate,stamps,mode
def prepare(wd):
    job=verify_job(wd);src=Path(job['source'])
    info=ffprobe(src)
    v=next((s for s in info['streams'] if s['codec_type']=='video'),None)
    a=next((s for s in info['streams'] if s['codec_type']=='audio'),None)
    require(v and a,'Expected one original video and a speech track')
    fps,pts,mode=frames_clock(src,v)
    rotation=next((r['rotation'] for r in v.get('side_data_list',[]) if 'rotation' in r),-float(v.get('tags',{}).get('rotate',0)))
    offsets=float(a.get('start_time') or 0)-pts[0]
    n=len(pts);dur=float(v.get('duration') or info['format'].get('duration') or n/fps)
    grid=sorted({round(x*(n-1)) for x in [0,.013,.067,.163,.27,.39,.52,.65,.76,.84,.943,1]})
    snapshot(src,wd/'overview.jpg',grid,rotation)
    # Keep unprocessed speech for all editorial choices, align origin to the first displayed video frame.
    voice=wd/'voice.wav'
    delay=round(offsets*48000)
    filters='aresample=48000:async=1'
    if delay>0:filters+=f',adelay={delay}S:all=1'
    if delay<0:filters+=f',atrim=start_sample={-delay},asetpts=PTS-STARTPTS'
    subprocess.run(['ffmpeg','-v','error','-xerror','-nostdin','-threads','1','-i',str(src),'-map','0:a:0','-vn','-ac','1','-af',filters,'-ar','48000','-c:a','pcm_s24le','-y',str(voice)],check=True)
    clips=listen(voice,wd/'listen')
    meta=dict(input=str(src),width=v['width'],height=v['height'],rotation=rotation,frames=n,fps=str(fps),duration=dur,
              clock=mode,audio_offset_sec=round(offsets,6),space=v.get('color_space'),transfer=v.get('color_transfer'),clips=clips)
    if mode in ('last_pts_only','trim_last_frame'):
        meta['tail_pts_frames']=round((pts[-1]-pts[0])*float(fps)-n+1,6)
        meta['tail_audio_end_sec']=round(float(a['duration'])+offsets,6) if a.get('duration') not in (None,'N/A') else None
    save(wd/'meta.json',meta);save(wd/'quiet.json',mark_quiet(voice,dur))
    return meta
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['prepare','frames','verify'])
    p.add_argument('work',type=Path)
    p.add_argument('indices',nargs='*',type=int)
    a=p.parse_args();wd=a.work.resolve()
    if a.action=='prepare':out=prepare(wd)
    elif a.action=='frames':
        job=verify_job(wd)
        snapshot(job['source'],wd/'close.jpg',a.indices,load(wd/'meta.json')['rotation'])
        out=dict(image=str(wd/'close.jpg'))
    else:
        job=verify_job(wd)
        with render_slot():
            review=inspect(wd/'master.mp4',wd/'plan.json',wd/'proof.jpg')
            clips=listen(wd/'master.mp4',wd/'listen-final')
            save(wd/'audit.json',review)
        out={k:v for k,v in review.items() if k!='checkpoints'}
        out['clips']=clips
    print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

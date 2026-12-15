"""Review the actual MP4. Requires a human/model-authored presenter map, never face detection."""
from pathlib import Path
from fractions import Fraction
import sys,os,argparse,hashlib,subprocess,re,json,math
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):os.environ[k]='1'
import av, numpy as np
from PIL import Image,ImageDraw
def require(ok,detail):
    if not ok:raise ValueError(str(detail))
def digest(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def ffprobe(p):
    return json.loads(subprocess.check_output(['ffprobe','-v','error','-of','json','-show_streams','-show_format',str(p)]))
def meter(p):
    run=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-nostats','-xerror','-threads','1','-i',str(p),'-map','0:a:0','-af','ebur128=peak=true:framelog=verbose','-f','null','-'],capture_output=True,check=True)
    s=run.stderr.decode('utf8','replace').split('Summary:')[-1]
    l=float(re.search(r'\bI:\s+([-\d.]+) LUFS',s)[1])
    tp=float(re.search(r'Peak:\s+([-\d.]+) dBFS',s)[1])
    return l,tp
def face_count(spans,total,minimum=.6):
    require(isinstance(spans,list) and spans,'Missing presenter review intervals')
    count=prev=0
    for a,b in spans:
        require(type(a) is int and type(b) is int and prev<=a<b<=total,('Bad speaker spans',a,b))
        count+=b-a;prev=b
    require(count>=minimum*total,('Insufficient host footage',count,total,count/total))
    return count
def check_audio(path,decoded,sr,pts,rate,expected):
    import soundfile as sf
    from scipy.signal import correlate
    with sf.SoundFile(str(path)) as s:
        require(s.samplerate==sr and abs(s.frames-expected)<=1,('Incorrect mix sample rate or length',s.samplerate,s.frames,expected))
        checks=[]
        for k in sorted(set(pts)):
            require(isinstance(k,int) and 0<=k<round(expected*rate/sr),('Out of range edit check',k))
            j=min(max(0,expected-sr),max(0,round(k*sr/rate)-sr//3))
            s.seek(j);b=s.read(min(sr,expected-j),always_2d=True,dtype='float32').mean(1)
            a=decoded[j:j+len(b)]
            # MP4 edit lists can round adjacent AAC boundaries by a fraction of a millisecond.
            b=b[:len(a)]
            require(len(a)>0,('No decoded audio to compare at frame',k))
            if np.std(b)<.0001:
                require(float(np.std(a))<.001,'Non-silent rendered interval')
                checks.append(dict(frame=k,silent=True))
                continue
            lag=int(np.argmax(correlate(a,b,mode='full'))-len(b)+1)
            score=float(np.corrcoef(a,b)[0,1])
            require(abs(lag)<12 and score>.965,('Check audio sync against master at frame',k,lag,score))
            checks.append(dict(frame=k,lag_samples=lag,correlation=round(score,7)))
        return checks
def inspect(path,plan,sheet=None):
    path=Path(path).resolve();plan=Path(plan).resolve()
    d=json.loads(plan.read_text(encoding='utf-8-sig'));n=d['frames'];fps=Fraction(str(d['fps']));sr=48000
    require(type(n) is int and n>0 and fps>0,'video length')
    live=face_count(d.get('speaker'),n)
    seconds=float(n/fps);samples=round(n*sr/fps)
    meta=ffprobe(path)
    require(len(meta['streams'])==2,'Deliver one video stream and one audio stream')
    v=next(x for x in meta['streams'] if x['codec_type']=='video')
    a=next(x for x in meta['streams'] if x['codec_type']=='audio')
    width=int(d.get('width',1080));height=int(d.get('height',1920))
    require(width*16==height*9 and (v['width'],v['height'])==(width,height),'9:16 resolution')
    require(v.get('sample_aspect_ratio','1:1') in ('1:1','N/A') and not any(r.get('rotation',0)%360 for r in v.get('side_data_list',[])),'Pixel aspect / unexpected display rotation')
    require((v['codec_name'],v['pix_fmt'],v.get('color_space'))==('h264','yuv420p','bt709'),'Use H.264 4:2:0 SDR BT.709')
    require(Fraction(v['avg_frame_rate'])==fps and int(v['nb_frames'])==n,'Unexpected frames/fps')
    require((a['codec_name'],int(a['sample_rate']),int(a['channels']))==('aac',sr,2),'AAC stereo 48 kHz')
    for s in [v,a]:
        require(abs(float(s.get('start_time',0)))<.001,'Non-zero stream offset')
        require(abs(float(s['duration'])-seconds)<.023,'Stream duration mismatch')
    with open(path,'rb') as f:head=f.read(1024*128)
    require(b'moov' in head and (b'mdat' not in head or head.index(b'moov')<head.index(b'mdat')),'Missing faststart moov')
    l,tp=meter(path)
    warnings=[]
    if not -17<=l<=-12:warnings.append('Check perceived level and dialogue intelligibility')
    if tp>-.8:warnings.append('True peak higher than -0.8 dBTP, listen for distortion')
    require(tp<0,'Possible clipping')
    vcnt=acnt=0;pcm=[];prev=None;still=0;longest=0;low=[];light=[]
    wanted=d.get('screens',[0,round(.32*fps),round(.72*fps),*[round(i) for i in np.linspace(1.37*float(fps),max(0,n-2*float(fps)),12)],n-1])
    wanted=sorted(set(max(0,min(n-1,i)) for i in wanted))
    if sheet:
        cols=min(4,len(wanted));w=207;h=368
        panel=Image.new('RGB',(cols*w,h*math.ceil(len(wanted)/cols)),(20,20,20));draw=ImageDraw.Draw(panel)
    with av.open(str(path)) as r:
        r.streams.video[0].thread_count=2
        for f in r.decode():
            require(not f.is_corrupt,'Corrupt packet')
            if isinstance(f,av.VideoFrame):
                require(abs(f.time*float(fps)-vcnt)<.003,('Video PTS discontinuity',vcnt,f.time))
                pl=f.planes[0]
                luma=np.frombuffer(pl,np.uint8).reshape(-1,pl.line_size)[:height:14,:width:12].copy()
                if luma.std()<5 or luma.mean()<15:low.append(vcnt)
                if luma.mean()>246:light.append(vcnt)
                if prev is not None:
                    e=np.mean(np.abs(prev.astype(np.int16)-luma))
                    still=still+1 if e<.08 else 0;longest=max(longest,still)
                prev=luma
                if sheet and vcnt in wanted:
                    j=wanted.index(vcnt);xy=(w*(j%cols),h*(j//cols))
                    img=f.reformat(width=w,height=h,format='rgb24',src_colorspace='ITU709',interpolation='AREA').to_image()
                    panel.paste(img,xy)
                    draw.text((xy[0]+4,xy[1]+7),f'{vcnt} / {f.time:.2f}s',fill='white',stroke_width=1,stroke_fill='black')
                vcnt+=1
            elif isinstance(f,av.AudioFrame):
                require(abs(f.time*sr-acnt)<2,('Audio PTS discontinuity',acnt,f.time))
                if d.get('master'):pcm.append(f.to_ndarray().reshape(2,-1).mean(axis=0) if f.format.is_planar else f.to_ndarray().reshape(-1,2).mean(axis=1))
                acnt+=f.samples
    require(vcnt==n and abs(acnt-samples)<=1024,('Decode length mismatch',vcnt,acnt,n,samples))
    if low or light:warnings.append({'inspect_dark_or_flat':low[:15],'inspect_bright':light[:15]})
    if longest>float(fps)*.51:warnings.append({'inspect_still_duration_frames':int(longest)})
    if sheet:
        Path(sheet).parent.mkdir(parents=True,exist_ok=True);panel.save(sheet,quality=94,subsampling=0)
    points=sorted(set([0,n-1,*d.get('checkpoints',[])]))
    checks=check_audio(plan.parent/d['master'],np.concatenate(pcm),sr,points,fps,samples) if d.get('master') else []
    return dict(version=1,file=str(path),sha256=digest(path),plan_sha256=digest(plan),bytes=path.stat().st_size,frames=vcnt,seconds=seconds,fps=str(fps),width=width,height=height,decoded_samples=acnt,lufs=l,peak_dbtp=tp,speaker_frames=live,speaker_ratio=round(live/n,6),checkpoints=checks,warnings=warnings)
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('video',type=Path);p.add_argument('--plan',type=Path,required=True);p.add_argument('--report',type=Path,required=True);p.add_argument('--sheet',type=Path)
    a=p.parse_args()
    rep=inspect(a.video,a.plan,a.sheet)
    a.report.parent.mkdir(parents=True,exist_ok=True)
    a.report.write_text(json.dumps(rep,indent=2,ensure_ascii=False),encoding='utf8')
    print(rep['frames'],round(rep['seconds'],3),rep['speaker_ratio'],rep['lufs'],rep['peak_dbtp'],'warnings',rep['warnings'])
if __name__=='__main__':main()

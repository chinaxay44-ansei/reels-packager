"""Shared cut clock and streaming encoder. Each reel supplies its own soundtrack and drawing function."""
from pathlib import Path
import os,sys,subprocess,math,bisect,uuid
from fractions import Fraction
from runtime import load,save,thread_budget
thread_budget()
from batch import require
import av,cv2 as cv,numpy as np,soundfile as sf
cv.setNumThreads(1)
SR=48000
def complement(n,out_ranges):
    prev=0;keep=[]
    for a,b in sorted(out_ranges,key=lambda span:(span[0],span[1])):
        require(0<=a<b<=n,('Bad range',a,b,n))
        if prev<a:keep.append([prev,a])
        prev=max(b,prev)
    if prev<n:keep.append([prev,n])
    return keep
def spancheck(seq,n):
    for a,b in seq:
        require(type(a) is int and type(b) is int and 0<=a<b<=n,('Expected [first,after_last) frame range',a,b))
class Edit:
    def __init__(self,wd='.',*,take=None,drop=None,hold=0):
        self.wd=Path(wd).resolve()
        self.meta=m=load(self.wd/'meta.json')
        self.src=Path(m['input']);self.rate=Fraction(m['fps']);self.fps=float(self.rate)
        require(m['clock'] in ('cfr','last_pts_only','trim_last_frame'),'Normalize VFR into a work copy and remap cues before editing')
        require(m.get('transfer') not in ('smpte2084','arib-std-b67'),'Tone-map HDR in a work copy before SDR export')
        n=m['frames']
        require(not (take is not None and drop is not None),'Use either take or drop')
        require(type(hold) is int and hold>=0,'Invalid hold')
        self.take=[list(span) for span in take] if take is not None else complement(n,drop or [])
        spancheck(self.take,n);require(len(self.take),'No frames after cuts')
        if m['clock']=='trim_last_frame':
            require(all(b<n for a,b in self.take),'Displaced final timestamp. Listen to the tail and explicitly exclude the last frame, or normalize first.')
        self.src_idx=[];self.starts=[]
        for a,b in self.take:
            self.starts.append(len(self.src_idx))
            self.src_idx.extend(range(a,b))
        self.moving=len(self.src_idx);self.src_idx.extend([self.src_idx[-1]]*hold)
        self.n=len(self.src_idx);self.seconds=float(self.n/self.rate)
        self.samples=self.sample(self.n)
    def sample(self,f):
        return round(int(f)*SR/self.rate)
    def source_time(self,k):
        return float(self.src_idx[k]/self.rate)
    def locate(self,src_frame):
        """All output positions, including repeats. Removed frames have no position."""
        return [off+src_frame-a for off,(a,b) in zip(self.starts,self.take) if a<=src_frame<b]
    def map_range(self,a,b):
        out=[]
        for j,(l,r) in zip(self.starts,self.take):
            x=max(a,l);y=min(b,r)
            if x<y:out.append((j+x-l,j+y-l))
        return out
    def voice(self,fade_ms=10,wav='voice.wav'):
        """Exact source-to-program correspondence with symmetric short crossfades."""
        x,sr=sf.read(str(self.wd/wav),dtype='float32')
        require(x.ndim==1 and sr==SR and 0<=fade_ms<=60,'Expect mono 48 kHz WAV / 0–60 ms')
        delta=len(x)-self.sample(self.meta['frames'])
        if abs(delta)>SR*.10:print(f'Listen to the source tail. Audio/video difference {delta/SR:+.3f}s.',file=sys.stderr)
        def region(i,j):
            y=np.zeros(j-i,'float32')
            a=max(0,i);b=min(len(x),j)
            if a<b:y[a-i:b-i]=x[a:b]
            return y
        y=np.zeros(self.samples,dtype='float32')
        marks=self.starts+[self.moving]
        for j,(a,b) in enumerate(self.take):
            left,right=self.sample(marks[j]),self.sample(marks[j+1])
            s=self.sample(a)
            y[left:right]=region(s,s+right-left)
            if j and a!=self.take[j-1][1] and fade_ms:
                prev=self.sample(marks[j-1])
                edge=self.sample(self.take[j-1][0])+left-prev
                m=min(round(fade_ms*SR/2000),(right-left)//3,(left-prev)//3)
                if m:
                    t=np.arange(2*m,dtype='float32')/max(2*m-1,1)
                    t=.5-.5*np.cos(t*np.pi)
                    y[left-m:left+m]=(1-t)*region(edge-m,edge+m)+t*region(s-m,s+m)
        return y
    def plan(self,hidden,*,mix='mix.wav',screens=None,size=(1080,1920),extra=()):
        """Hidden intervals are on the finished timeline. Automatically exclude the tail hold."""
        spans=list(hidden)+([[self.moving,self.n]] if self.moving<self.n else [])
        spancheck(spans,self.n)
        shown=complement(self.n,spans)
        minimum=sum(b-a for a,b in shown)/self.n
        require(minimum>=.60,('Too little identifiable live host',minimum))
        data=dict(frames=self.n,fps=str(self.rate),speaker=shown,checkpoints=sorted(set(self.starts+list(extra))),master=mix,
                  source_segments=self.take,hold=self.n-self.moving,width=size[0],height=size[1])
        if screens is not None:data['screens']=sorted(set([0,*screens,self.n-1]))
        save(self.wd/'plan.json',data)
        return data
    def video(self):
        """One pass for chronological edits. Seek a GOP on a reorder without caching the source."""
        turns=round(self.meta['rotation']/90)
        require(abs(turns*90-self.meta['rotation'])<.01,'Normalize unusual rotation before editing')
        use709=self.meta.get('space')=='bt709'
        with av.open(str(self.src)) as reader:
            st=reader.streams.video[0];st.thread_count=2
            tb=st.time_base;origin=st.start_time or 0
            gen=reader.decode(st)
            last=-1;im=None
            for k,ix in enumerate(self.src_idx):
                if ix<last or ix-last>max(240,self.fps*11):
                    reader.seek(origin+int(ix/self.rate/tb),stream=st,backward=True,any_frame=False)
                    gen=reader.decode(st);last=-1
                while last<ix:
                    fr=next(gen,None)
                    require(fr is not None,('Short video at source frame',ix))
                    pos=round((fr.pts-origin)*tb*self.rate)
                    if pos==self.meta['frames'] and self.meta['clock']=='last_pts_only':pos-=1
                    require(pos<=ix and pos>last,('Unexpected video PTS',pos,last,ix))
                    last=pos
                    if last==ix:
                        im=fr.reformat(format='bgr24',**({'src_colorspace':'ITU709'} if use709 else {})).to_ndarray()
                        if turns:im=np.ascontiguousarray(np.rot90(im,turns))
                yield k,ix,(im.copy() if k+1<self.n and self.src_idx[k+1]==ix else im)
def fit(im,anchor=(.5,.5),at=(.5,.5),zoom=1.,size=(1080,1920)):
    """Reframe around a normalized anchor, clamping the viewport to real image pixels."""
    w,h=size;ih,iw=im.shape[:2];z=max(w/iw,h/ih)*max(zoom,1)
    dx=min(0,max(w-iw*z,w*at[0]-iw*anchor[0]*z))
    dy=min(0,max(h-ih*z,h*at[1]-ih*anchor[1]*z))
    return cv.warpAffine(im,np.float64([[z,0,dx],[0,z,dy]]),(w,h),flags=cv.INTER_CUBIC,borderMode=cv.BORDER_REPLICATE)
def encode(edit,paint,*,language=None,crf=16,preset='fast'):
    """Call through runtime.py heavy. paint(k,source_frame,bgr) returns an H×W×3 BGR uint8 frame."""
    plan=load(edit.wd/'plan.json');size=(plan['width'],plan['height'])
    require(plan['frames']==edit.n and Fraction(plan['fps'])==edit.rate and plan.get('source_segments')==edit.take,'Refresh the edit plan first')
    require(size[0]*16==size[1]*9 and not (size[0]%2 or size[1]%2),'Expected even 9:16 dimensions')
    wav=edit.wd/plan['master']
    with sf.SoundFile(wav) as f:
        require(f.channels==2 and f.samplerate==SR and f.frames==edit.samples,'Expected a stereo 48 kHz final mix with exactly edit.samples frames')
    part=edit.wd/('encode-'+uuid.uuid4().hex+'.mp4')
    flags=['-metadata:s:a:0','language='+language] if language else []
    cmd=['ffmpeg','-v','error','-xerror','-nostdin','-threads','1','-filter_threads','1','-f','rawvideo','-pix_fmt','bgr24',
         '-s',f'{size[0]}x{size[1]}','-framerate',str(edit.rate),'-i','pipe:0','-i',str(wav),'-map','0:v:0','-map','1:a:0',
         '-vf','scale=in_range=full:out_range=limited:out_color_matrix=bt709:flags=lanczos+accurate_rnd,format=yuv420p,setsar=1',
         '-c:v','libx264','-profile:v','high','-preset',preset,'-crf',str(crf),'-threads:v','3','-g',str(round(edit.fps*2)),
         '-maxrate','24M','-bufsize','42M','-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709','-color_range','tv',
         '-fps_mode','cfr','-c:a','aac','-ac','2','-ar',str(SR),'-b:a','256k',*flags,'-movflags','+faststart',str(part)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as p:
        try:
            for k,ix,img in edit.video():
                frame=paint(k,ix,img)
                require(frame.shape==(size[1],size[0],3) and frame.dtype==np.uint8,('Frame dimensions/dtype',k))
                p.stdin.write(memoryview(np.ascontiguousarray(frame)))
                if k%200==0:print(k,'/',edit.n,flush=True)
        finally:p.stdin.close()
        require(p.wait()==0,'FFmpeg encoding failed')
    os.replace(part,edit.wd/'master.mp4')

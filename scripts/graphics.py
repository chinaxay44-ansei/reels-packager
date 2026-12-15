"""Style-free primitives. Composite into BGR uint8 frames. Sprites use associated (premultiplied) BGRA."""
from pathlib import Path
from functools import lru_cache
from PIL import Image,ImageFont,ImageDraw,features
import numpy as np,cv2 as cv,math
FONTS=Path(__file__).resolve().parent.parent/'assets'
cv.setNumThreads(1)
def premul(im):
    if im.mode!='RGBA':im=im.convert('RGBA')
    return cv.cvtColor(np.asarray(im.convert('RGBa')),cv.COLOR_RGBA2BGRA)
def sprite(file,box=None,threshold=0):
    """Use only for an alpha prop or one member of an already generated atlas."""
    with Image.open(file) as src:
        im=(src if box is None else src.crop(box)).convert('RGBA')
    bounds=im.getchannel('A').point(lambda x:255 if x>threshold else 0).getbbox()
    if bounds is None:raise ValueError('Empty sprite')
    return premul(im.crop(bounds))
@lru_cache(48)
def font(file,px,weight):
    p=Path(file);p=p if p.is_absolute() else FONTS/file
    f=ImageFont.truetype(str(p),px,layout_engine=ImageFont.Layout.RAQM)
    if weight is not None:
        try:axes=f.get_variation_axes()
        except OSError:axes=[]
        if axes:
            values=[a['default'] for a in axes]
            for i,a in enumerate(axes):
                if b'weight' in a['name'].lower():values[i]=max(a['minimum'],min(weight,a['maximum']))
            f.set_variation_by_axes(values)
    return f
@lru_cache(72)
def line(text,px,fill,*,file='Alexandria.ttf',weight=800,direction='rtl',language='ar',width=870,edge=None,stroke=0):
    """Shape an entire line. Use a separate LTR run for percentages, ticker codes and model names."""
    if not features.check('raqm'):raise RuntimeError('Pillow with RAQM is required')
    if '\n' in text or not text.strip() or width<2 or px<2:raise ValueError('Expected one nonempty line with positive dimensions')
    q=3
    opts=dict(direction=direction,language=language,stroke_width=round(stroke*q),font=font(file,round(px*q),weight))
    a,b,c,d=ImageDraw.Draw(Image.new('L',(1,1))).textbbox((0,0),text,**opts)
    if c<=a or d<=b:raise ValueError('Empty text bounds')
    im=Image.new('RGBA',(c-a+20,d-b+20))
    ImageDraw.Draw(im).text((10-a,10-b),text,fill=fill,stroke_fill=edge or fill,**opts)
    im=im.crop(im.getbbox())
    z=min(width/im.width,1/q)
    return premul(im.resize((max(1,round(im.width*z)),max(1,round(im.height*z))),Image.Resampling.LANCZOS))
def stamp(frame,src,x,y,*,scale=1,angle=0,opacity=1):
    """Center a shaped sprite with fractional motion. Return the clipped bounds for layout QA."""
    if opacity<=0 or scale<=0:return None
    h,w=src.shape[:2]
    if scale<.68:
        nw=max(1,round(w*scale));nh=max(1,round(h*scale))
        src=cv.resize(src,(nw,nh),interpolation=cv.INTER_AREA);h,w=nh,nw;scale=1
    mat=cv.getRotationMatrix2D((w/2,h/2),angle,scale)
    neww,newh=np.abs(mat[:,:2])@[w,h]
    x0=max(0,math.floor(x-neww*.5)-2);y0=max(0,math.floor(y-newh*.5)-2)
    x1=min(frame.shape[1],math.ceil(x+neww*.5)+2);y1=min(frame.shape[0],math.ceil(y+newh*.5)+2)
    if x0>=x1 or y0>=y1:return None
    mat[:,2]+=[x-x0-w*.5,y-y0-h*.5]
    a=cv.warpAffine(src,mat,(x1-x0,y1-y0),flags=cv.INTER_LINEAR)
    if opacity<1:a=cv.convertScaleAbs(a,alpha=opacity)
    inv=255-a[:,:,3];roi=frame[y0:y1,x0:x1]
    cv.multiply(roi,cv.merge([inv]*3),dst=roi,scale=1/255)
    cv.add(roi,cv.cvtColor(a,cv.COLOR_BGRA2BGR),dst=roi)
    return x0,y0,x1,y1

@lru_cache(12)
def _rounded_alpha(w,h,r):
    """One-pixel antialiasing using distance to the inset rectangle."""
    if not r:return np.full((h,w),255,np.uint8)
    x=np.abs(np.arange(w,dtype=np.float32)-(w-1)/2)-(w/2-r)
    y=np.abs(np.arange(h,dtype=np.float32)-(h-1)/2)-(h/2-r)
    d=np.hypot(np.maximum(x,0),np.maximum(y[:,None],0))
    return np.rint(255*np.clip(r+.5-d,0,1)).astype(np.uint8)

def inset(frame,live,box,*,focus,span,eye_y=.44,radius=0,rim=0,rgb=(255,255,255),opacity=1):
    """Composite a live BGR crop, without stretching. Call once per output frame.
    All units in pixels. Destination XYWH. focus = source eye midpoint.
    span = source width to show. radius & rim are inside box. eye_y is fractional.
    A square with radius=side/2 is circular. Leave a clean source for every call.
    """
    x,y,w,h=map(round,box)
    if opacity<=0:return
    if w<2 or h<2 or span<=0 or not 0<=eye_y<=1 or not 0<=rim<min(w,h)/2:
        raise ValueError('Invalid size, crop or keyline')
    if live.dtype!=np.uint8 or live.ndim!=3 or live.shape[2]!=3:
        raise ValueError('Supply BGR uint8 source frames')
    fh,fw=frame.shape[:2]
    if x>=fw or y>=fh or x+w<=0 or y+h<=0:return
    ih,iw=live.shape[:2]
    # Isotropic sampling, clamped to actual sensor pixels even at a frame edge.
    z=min(float(span)/w,iw/w,ih/h)
    l=max(0,min(iw-z*w,focus[0]-z*w*.5))
    t=max(0,min(ih-z*h,focus[1]-z*h*eye_y))
    M=np.array([[z,0,l+(z-1)/2],[0,z,t+(z-1)/2]],np.float64)
    if z>=1.6:
        ax=max(0,math.floor(l));ay=max(0,math.floor(t))
        bx=math.ceil(l+z*w);by=math.ceil(t+z*h)
        crop=cv.resize(live[ay:by,ax:bx],(w,h),interpolation=cv.INTER_AREA)
    else:
        crop=cv.warpAffine(live,M,(w,h),flags=cv.WARP_INVERSE_MAP|cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
    r=float(np.clip(radius,0,min(w,h)/2))
    sw=int(round(rim))
    if sw:
        if min(w,h)<=sw*2:raise ValueError('Rim consumes crop')
        keep=_rounded_alpha(w-2*sw,h-2*sw,max(0,r-sw))
        badge=np.empty_like(crop);badge[:]=tuple(reversed(rgb))
        inner=badge[sw:-sw,sw:-sw]
        a=cv.cvtColor(keep,cv.COLOR_GRAY2BGR)
        cv.multiply(inner,255-a,dst=inner,scale=1/255)
        cv.add(inner,cv.multiply(crop[sw:-sw,sw:-sw],a,scale=1/255),dst=inner)
        crop=badge
    cut=np.s_[max(-y,0):min(fh-y,h),max(-x,0):min(fw-x,w)]
    dest=frame[max(y,0):min(y+h,fh),max(x,0):min(x+w,fw)]
    alpha=_rounded_alpha(w,h,r)[cut]
    if opacity<1:alpha=cv.convertScaleAbs(alpha,alpha=opacity)
    a=cv.cvtColor(alpha,cv.COLOR_GRAY2BGR)
    cv.multiply(dest,255-a,dst=dest,scale=1/255)
    cv.add(dest,cv.multiply(crop[cut],a,scale=1/255),dst=dest)
    return (max(x,0),max(y,0),min(x+w,fw),min(y+h,fh))

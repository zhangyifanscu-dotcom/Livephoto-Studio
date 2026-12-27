r"""LivePhoto Studio 2.2.0 | Run with .venv\Scripts\python.exe -B promo\render.py"""
from __future__ import annotations
import sys, os, math, random, wave, subprocess, time, json, re, array
from pathlib import Path
from functools import lru_cache as cache
from math import pi, sin, cos, exp, sqrt, tau
sys.dont_write_bytecode = True
OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(OUT.parent))
os.chdir(OUT)
from PIL import Image as I, ImageDraw as D, ImageFilter as F, ImageFont, ImageColor, ImageOps
from backend import ffmpeg_utils as ff, cover_effects as covers

FF=(getattr(ff,'get_ffmpeg_exe',None) or ff.get_ffmpeg_path)()
MOV=OUT/'LivePhotoStudio-Promo.mp4'
WAV=OUT/'LivePhotoStudio-Soundtrack.wav'
W,H=1920,1080
FPS=30
TIMES=[2.5,8,14.5,21,27,32.5,37.5]
CUTS=[0,5,11,18,24,30,35,40]
BG='#F7F6FD'; WHITE='#FFFFFF'; INK='#211C3B'; GRAY='#68647E'; V='#6042CF'
LIL='#EFEAFF'; ARC='#CABDFF'; MINT='#9DFFDC'; GREEN='#157A62'; PALE='#F5F4FC'
A='#6051DD'; B='#A16BF6'; EDGE='#E7E3F5'
LZ=I.Resampling.LANCZOS
def cl(x): return min(1.,max(0.,x))
def ease(x):
    x=cl(x)
    return x*x*(3-2*x)
def e(t,a,b): return ease((t-a)/(b-a))
def spring(t,a,b):
    u=cl((t-a)/(b-a))
    return 1-(1-u)**3*cos(2*pi*u)
def lerp(a,b,p): return a+(b-a)*p
@cache(128)
def rgb(c): return ImageColor.getrgb(c)
def mix(a,b,p):
    return tuple(round(lerp(x,y,p)) for x,y in zip(rgb(a) if type(a)==str else a,rgb(b) if type(b)==str else b))
def xy(x,y): return round(x),round(y)
def box(x,y,w,h): return (*xy(x,y),*xy(x+w-1,y+h-1))
def rr(im,x,y,w,h,r,col,edge=None,sw=1):
    if w>=1 and h>=1: D.Draw(im).rounded_rectangle(box(x,y,w,h),round(min(r,w/2,h/2)),col,edge,sw)
def circ(im,x,y,r,col,edge=None,sw=1):
    if r>.45: D.Draw(im).ellipse(box(x-r,y-r,2*r,2*r),col,edge,sw)
def stroke(im,pts,col,w=3):
    d=D.Draw(im)
    d.line([xy(*p) for p in pts],col,w,joint='curve')
    if w>=3:
        for p in [pts[0],pts[-1]]: circ(im,*p,w/2,col)
def tick(im,x,y,r,c=V,w=4): stroke(im,[(x-r,y),(x-r*.25,y+r*.69),(x+r,y-r*.64)],c,w)
def place(im,src,x,y,k=1):
    if k<=0:return
    p=xy(x,y)
    if src.mode=='RGBA':
        mask=src.getchannel(3)
        if k<1: mask=mask.point(lambda v:round(v*k))
        im.paste(src,p,mask)
    elif k>=1: im.paste(src,p)
    else: im.paste(src,p,I.new('L',src.size,round(255*k)))
@cache(80)
def rounded(w,h,r):
    mask=I.new('L',(w*2,h*2))
    rr(mask,0,0,w*2,h*2,r*2,255)
    return mask.resize((w,h),LZ)
def photo(im,p,x,y,r):
    im.paste(p,xy(x,y),rounded(*p.size,r))
@cache(40)
def shadow(w,h,r):
    a=I.new('L',(w+160,h+160))
    rr(a,80,80,w,h,r,42)
    b=a.filter(F.GaussianBlur(27))
    from PIL import ImageChops
    return ImageChops.add(b.point(lambda z:z*.67),a.filter(F.GaussianBlur(6)).point(lambda z:z*.3))
def shade(im,x,y,w,h,r=30):
    mask=shadow(w,h,r)
    im.paste('#4C308D',(round(x-80),round(y-66),round(x-80)+mask.width,round(y-66)+mask.height),mask)
def card(im,x,y,w,h,r=30,col=WHITE):
    shade(im,x,y,w,h,r)
    rr(im,x,y,w,h,r,col,EDGE)
@cache(50)
def grad(w,h,a=A,b=B,vertical=False):
    s=h if vertical else w
    i=I.new('RGB',(1,s) if vertical else (s,1))
    i.putdata([mix(a,b,j/max(1,s-1)) for j in range(s)])
    return i.resize((w,h))
def bar(im,x,y,w,h,r=20):
    w,h=xy(w,h)
    if w>0: photo(im,grad(w,h),x,y,min(r,w//2,h//2))
def fontfile(b):
    for name in (['msyhbd.ttc','msyhbd.ttf','simhei.ttf'] if b else ['msyh.ttc','msyh.ttf','simhei.ttf']):
        p=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/name
        if p.is_file(): return str(p)
    raise FileNotFoundError('Microsoft YaHei is required')
FACES=fontfile(0),fontfile(1)
@cache(96)
def face(sz,b):return ImageFont.truetype(FACES[b],sz)
@cache(800)
def label(s,sz,b):
    f=face(sz,b)
    l,t,r,bt=f.getbbox(s)
    m=I.new('L',(r-l+4,bt-t+4))
    D.Draw(m).text((2-l,2-t),s,font=f,fill=255)
    return m
def txt(im,x,y,s,sz,col=INK,b=0,align='l',k=1,limit=None):
    if k<=0:return
    mask=label(str(s),sz,b)
    if limit: assert mask.width<=limit+4,(s,mask.width,limit)
    x,y=xy(x-mask.width*{'c':.5,'l':0,'r':1}[align],y-mask.height/2)
    if k<1:mask=mask.point(lambda v:v*k)
    assert x>=-2 and y>=-2 and x+mask.width<=im.width+2 and y+mask.height<=im.height+2,(s,x,y)
    im.paste(col,(x,y,x+mask.width,y+mask.height),mask)
def ct(im,x,y,s,sz,col=INK,b=0,k=1,limit=None):txt(im,x,y,s,sz,col,b,'c',k,limit)
def pill(im,x,y,s,sz=24,bg=LIL,fg=V,w=None,h=54):
    w=w or label(s,sz,1).width+52
    rr(im,x-w/2,y-h/2,w,h,h/2,bg)
    ct(im,x,y,s,sz,fg,1,limit=w-14)
def glow(w,h,x,y,r,c,amount):
    m=I.radial_gradient('L').point(lambda z:round(255*amount*exp(-((z/104)**2))*cl((180-z)/45))).resize((2*r,2*r))
    a=I.new('RGBA',(w,h),c)
    base=I.new('L',(w,h))
    base.paste(m,xy(x-r,y-r));a.putalpha(base)
    return a
@cache(4)
def haze(c,r,k):
    return glow(2*r,2*r,r,r,r,c,k)
def background(t):
    im=I.new('RGB',(480,270),BG)
    for x,y,r,c,a in [(43+45*sin(t*.45),40+35*cos(t*.39),205,'#CABBFF',.53),
                       (430+45*cos(.34*t),226+43*sin(t*.5),210,'#D5BEFF',.61),
                       (290+116*sin(t*.31),-5,170,'#E4DEFF',.48)]:
        place(im,haze(c,r,a),x-r,y-r)
    return im.resize((W,H),I.Resampling.BILINEAR)
@cache(12)
def appicon(size,core=1.,ring=1.,arc=1.,dot=1.,pulse=0.):
    n=max(216,size*3)
    im=grad(n,n,'#8568FB','#5134C6',True).convert('RGBA')
    im.putalpha(rounded(n,n,round(n*.29)))
    f=n/108
    def spot(x,y,r,c):circ(im,x*f,y*f,r*f,c)
    spot(54,54,11*core,WHITE)
    if ring>0:
        circ(im,54*f,54*f,22*f*ring,None,WHITE,max(1,round(4*f*ring)))
    # Android drawable's long arc, traced clockwise from its right-hand end.
    if arc>0:
        pts=[((54+29*cos(math.radians(-20+312*arc*i/230)))*f,
              (54+29*sin(math.radians(-20+312*arc*i/230)))*f) for i in range(231)]
        stroke(im,pts,ARC,round(3.5*f))
    if dot>0:spot(75+16*(1-dot),33.5-16*(1-dot),4.5*dot*(1+pulse*.28),MINT)
    return im.resize((size,size),LZ)
def symbol(im,x,y,size,*args,k=1):
    size=round(size)
    if size>3:place(im,appicon(size,*args),x-size/2,y-size/2,k)
def header(im,n,t):
    symbol(im,124,86,58)
    txt(im,170,85,'LivePhoto Studio',30,INK,1)
    txt(im,1555,85,f'0{n}  /  07',23,GRAY,1,'r')
    for i in range(7):
        x=1584+i*36
        rr(im,x,81,26,9,5,ARC if i<n-1 else '#DED9F2')
        if i==n-1: rr(im,x,81,6+20*e(t,0,CUTS[n]-CUTS[n-1]),9,5,V)
def headline(im,t,s):
    p=e(t,-.15,.52)
    ct(im,960,217+28*(1-p),s,66,INK,1,p)
def sparkle(im,x,y,r,c):
    D.Draw(im).polygon([xy(x+r*cos(i*pi/16)**3,y+r*sin(i*pi/16)**3) for i in range(32)],c)
def orbits(im,t,y):
    for i in range(3):
        q=(t*.285+i/3)%1
        r=115+435*ease(q)
        circ(im,960,y,r,None,mix(BG,ARC,.62*sin(pi*q)**2),3)
    for i,(x,dy,s) in enumerate([(637,-90,21),(1288,76,22),(1220,-149,12),(690,93,11)]):
        sparkle(im,x,y+dy+9*sin(t*2+i),s*(.84+.16*sin(t*4+i))*e(t,.2,1.6),'#AF96FB' if i<2 else '#7FDBC4')
def launch(im,t):
    rings=im.copy()
    orbits(rings,t,346)
    im.paste(rings,(0,0),I.linear_gradient('L').point(lambda z: round(255*(1-e(z,106,131)))).resize(im.size))
    z=spring(t,.18,1.3)
    if z>0:
        r=round(292*z)
        if r>=260:place(im,haze('#7541EF',251,.28),709,130,e(t,.45,1))
        symbol(im,960,346,r,spring(t,.55,1.18),spring(t,.7,1.55),e(t,.81,1.83),e(t,1.45,2.06),
               (.5+.5*cos(5.8*(t-2.06)))*e(t,1.7,2.06))
    for s,y,sz,b,c,start in [('LivePhoto Studio',612,110,1,INK,1.05),
            ('把片刻留成实况 · 桌面端 & 安卓原生双端统一',746,42,0,GRAY,1.45)]:
        p=e(t,start,start+.79)
        ct(im,960,y+45*(1-p),s,sz,c,b,p)
    p=e(t,1.9,2.45)
    if p:
        badge=I.new('RGBA',(174,64))
        pill(badge,87,32,'v2.2.0',30,LIL,V,174,64)
        place(im,badge,873,833+22*(1-p),p)


# A small procedural landscape. Static layers are built once. Water, birds,
# cloud banks, wind on the sails and highlights have independent clocks.
LW,LH=900,570
def ramp(w,h,stops):
    a=I.new('RGB',(1,h))
    for (j,c),(k,d) in zip(stops,stops[1:]):
        a.paste(grad(1,k-j,c,d,True),(0,j))
    return a.resize((w,h))
@cache(1)
def scenery():
    rng=random.Random(712)
    sky=ramp(LW,LH,[(0,'#38477E'),(75,'#9B84C3'),(170,'#FA979D'),(244,'#FFC781'),(350,'#FFF5BA'),(570,'#8B86BD')])
    place(sky,glow(LW,LH,573,234,313,'#FFDA66',.69),0,0)
    for i in range(82):
        x=rng.uniform(0,LW); y=rng.uniform(0,125)
        circ(sky,x,y,rng.uniform(.5,1.15),mix(sky.getpixel(xy(x,y)),WHITE,.4))
    clouds=I.new('RGBA',(1200,255))
    d=D.Draw(clouds)
    for j in range(39):
        x=rng.randrange(0,1200); y=rng.randrange(25,225); r=rng.randrange(28,152)
        for k in range(22):
            dx=rng.uniform(-1,1); a=x+dx*r; b=y+dx*7+rng.uniform(-3,3)
            w=r*rng.uniform(.15,.53); h=(1-dx*dx)*rng.uniform(1,10)
            d.ellipse((a-w,b-h,a+w,b+h),rng.choice([(255,201,163,105),(255,189,173,85),(255,232,183,87)]))
    clouds=clouds.convert('RGBa').filter(F.GaussianBlur(2.3)).convert('RGBA')
    land=I.new('RGBA',(LW,LH))
    d=D.Draw(land)
    def ridges(anchors,base,col,rough,trees=0):
        pts=[]
        phases=[rng.random()*tau for i in range(9)]
        for x in range(LW):
            q=x*(len(anchors)-1)/LW; n=int(q)
            y=lerp(anchors[n],anchors[n+1],q-n)+rough*sum(sin(x/54*2**i+p)*.56**i for i,p in enumerate(phases))
            pts.append((x,min(base,round(y))))
            if trees and y<base and rng.random()<.6:
                h=rng.random()**2*trees*cl((base-y)/56)+1
                d.polygon([(x-h*.14,y+2),(x,y-h),(x+h*.14,y+2)],col)
        if base>333:
            for x,y in pts:
                if y<base:d.line((x,y,x,base),col)
        else:d.polygon(pts+[(LW,base),(0,base)],col)
    ridges([171,194,256,220,280,237,280,310,265,242,200,227,213],333,'#D28092',10)
    ridges([235,248,294,267,286,324,316,286,219,251],333,'#A2688A',8)
    ridges([225,258,282,315,312,331,365,350,308,286,267],332,'#665483',7,8)
    water=ramp(LW,241,[(0,'#FFAE96'),(48,'#E38196'),(134,'#94679C'),(241,'#303A70')])
    place(water,glow(LW,241,570,12,190,'#FFD67B',.85),0,0)
    ref=land.crop((0,132,900,329)).transpose(I.Transpose.FLIP_TOP_BOTTOM).resize((900,241))
    place(water,ref.convert('RGBa').filter(F.GaussianBlur(5)).convert('RGBA'),0,0,.66)
    for i in range(4400):
        y=rng.randrange(241);x=rng.randrange(900);r=rng.random()*(5+y/10)
        col=mix(water.getpixel((x,y)),rng.choice(['#FFC29E','#263568']),rng.uniform(.02,.26))
        D.Draw(water).line((x,y,x+r,y),col,1)
    land.paste(water,(0,329))
    ridges([228,267,312,338,380,410,426,410,410,370,343,320,266],345,'#423D70',5,17)
    ridges([287,335,400,475,490,497,470,445,392,339,326],378,'#262C57',5,40)
    # dark firs on near shoreline
    for i in range(41):
        x=rng.choice([rng.randrange(102),rng.randrange(842,900)])
        h=rng.randrange(25,155)*max(.22,1-min(x,900-x)/120)
        for k in range(23):
            y=378-h*(1-k/26);rad=(k+1)*h/143*rng.uniform(.61,1.2)
            d.polygon([(x,y),(x-rad,y+h*.22),(x+rad,y+h*.22)],'#25284E')
    glints=[]
    for i in range(390):
        z=rng.random()**1.6
        glints.append((rng.gauss(574,12+z*84),331+z*235,rng.random()*tau,rng.random()*13+3,rng.uniform(1.3,4.5)))
    return sky,clouds,land,glints
def lake(t):
    sky,clouds,land,glints=scenery()
    im=sky.copy()
    place(im,clouds,-225+9*t,0)
    place(im,haze('#FFF891',112,.74),462,113+2*t)
    circ(im,574,225+t*2,42,'#FFFECF')
    place(im,land,0,0)
    d=D.Draw(im,'RGBA')
    for i,(x,y,a,w,v) in enumerate(glints):
        u=(1+sin(t*v+a))/2
        x+=sin(t*1.5+a)*9; y+=sin(t*1.2+i)*1.7
        d.line((x-w*u,y,x+w*u,y),(255,241,169,round(212*u**2)),1+int(y>389))
        if u>.95 and i%9==0: sparkle(im,x,y,104*(u-.95),'#FFFEDB')
    for i in range(6):
        x=118+i*42+32*t; y=135-13*i+sin(i*5.2+t*1.2)*10
        v=sin(t*5+i)*5
        d.line([(x-10,y-v),(x-4,y-v/2-1),(x,y+2),(x+4,y-v/2-1),(x+10,y-v)],'#38294F',2)
    # Reflection under the boat, broken up by small waves
    x=224+22*t; y=438+2.3*sin(t*2.5)
    for i in range(49):
        z=i/49;px=x+6*sin(t*3+i*8)+z*12;w=37*(1-z)
        d.line((px-w,y+i*2,px+w,y+i*2),(35,29,67,round(165*(1-z))),2)
    for i in range(3):
        d.line((x-113+i*21,y-i*2,x+61-i*8,y-i*2),(255,218,198,130),1)
    d.polygon([(x-49,y-12),(x+50,y-14),(x+32,y),(x-33,y)],'#201B40')
    d.line((x,y-11,x,y-126),'#362843',3)
    d.polygon([(x+3,y-119),(x+45,y-22),(x+3,y-19)],'#FFE2AC')
    d.polygon([(x-4,y-114),(x-30,y-74),(x-43,y-25),(x-4,y-20)],'#FFB487')
    d.polygon([(x,y-126),(x-19,y-123+3*sin(t*5)),(x,y-117)],'#D64454')
    return im
FILTERS=list(covers.COVER_FILTERS)
@cache(8)
def sample(i):
    return covers._filter(ImageOps.fit(lake(6),(164,100),method=LZ),FILTERS[i])
def chips(im,x,y,ws,h,names,index,sz,gap=12):
    for i,(s,w) in enumerate(zip(names,ws)):
        a=1-ease(abs(index-i)); c=mix(GRAY,V,a)
        rr(im,x,y,w,h,18,mix(PALE,LIL,a),mix(PALE,ARC,a),2)
        tx=x+w/2+16*a
        if a>.23:tick(im,tx-label(s,sz,1).width/2-20,y+h/2,10*a,c,4)
        ct(im,tx,y+h/2,s,sz,c,1,limit=w-36)
        x+=w+gap
def track(im,x,y,w,h,l,r,active=-1):
    rr(im,x,y,w,h,16,'#ECEAF7')
    a=x+w*l/4; b=x+w*r/4
    bar(im,a,y,b-a,h,13)
    for j in range(1,80):
        xx=x+j*w/80
        z=h*(.52 if j%5==0 else .27)
        rr(im,xx,y+(h-z)/2,2,z,1,'#C6B3FF' if a<xx<b else '#C8C2DF')
    for i,xx in enumerate((a,b)):
        rr(im,xx-h*.27,y-h*.14,h*.54,h*1.28,30,'#5034C3')
        rr(im,xx-h*.035,y+.28*h,h*.07,h*.44,6,WHITE)
        if i==active: circ(im,xx,y+h/2,h*.81,None,ARC,4)
def switch(im,x,y,s=1):
    rr(im,x-39*s,y-22*s,78*s,44*s,30,V)
    circ(im,x+17*s,y,16*s,WHITE)
def play(im,x,y,r=25):
    circ(im,x,y,r,V)
    D.Draw(im).polygon([(x-.26*r,y-.46*r),(x+.45*r,y),(x-.26*r,y+.46*r)],WHITE)
def devices(im,t):

    pic=lake(t+1)
    x=210; y=round(297+60*(1-spring(t,-.12,.76)))
    card(im,x,y,1070,681,30,PALE)
    symbol(im,x+50,y+42,45)
    txt(im,x+88,y+42,'LivePhoto Studio',24,INK,1)
    for i in range(3):circ(im,x+945+36*i,y+42,7,[ARC,'#AB98F7',V][i])
    photo(im,ImageOps.fit(pic,(1010,303),centering=(.5,.54)),x+30,y+85,18)
    play(im,x+55,y+427,21)
    txt(im,x+90,y+427,f'{max(0,t):.1f}s',21,V)
    txt(im,x+944,y+427,'循环预览片段',20,INK,0,'r')
    switch(im,x+1006,y+427,.78)
    rr(im,x+30,y+467,1010,184,23,WHITE,EDGE)
    txt(im,x+60,y+510,'剪辑范围',26,INK,1)
    txt(im,x+1005,y+510,'0.0s – 3.0s',24,V,1,'r')
    track(im,x+77,y+564,916,44,0,3)
    x=1355; y=round(284+65*(1-spring(t,.07,.85)))
    shade(im,x,y,354,708,58)
    rr(im,x,y,354,708,58,INK)
    rr(im,x+11,y+11,332,686,48,PALE)
    circ(im,x+177,y+33,9,INK)
    txt(im,x+35,y+34,'9:41',14,INK,1)
    rr(im,x+283,y+28,27,12,4,INK)
    symbol(im,x+52,y+82,39)
    txt(im,x+80,y+82,'LivePhoto Studio',21,INK,1)
    photo(im,ImageOps.fit(pic,(300,235)),x+27,y+124,16)
    play(im,x+46,y+392,16)
    txt(im,x+256,y+392,'循环预览',16,GRAY,0,'r')
    switch(im,x+298,y+392,.57)
    rr(im,x+27,y+427,300,139,18,WHITE,EDGE)
    txt(im,x+44,y+460,'剪辑范围',19,INK,1)
    txt(im,x+308,y+460,'0.0s – 3.0s',17,V,1,'r')
    track(im,x+54,y+501,246,29,0,3)
    pill(im,x+177,y+620,'生成实况图',21,V,WHITE,294,58)
    rr(im,x+120,y+673,114,5,3,INK)
def editor(im,t):

    y=round(319+45*(1-e(t,1.85,2.61)))
    l=.6*e(t,2.88,3.57)+.4*e(t,4.27,4.99)-e(t,5.12,5.88)
    r=3+.6*e(t,3.57,4.27)+.4*e(t,4.27,4.99)-e(t,5.12,5.88)
    card(im,211,y,1498,361)
    txt(im,278,y+74,'剪辑范围',42,INK,1)
    txt(im,278,y+151,f'{l:.1f}s – {r:.1f}s',39,INK,1)
    pill(im,620,y+151,f'{r-l:.1f} 秒',24,w=132)
    txt(im,1639,y+74,'重置为 3 秒',28,V,1,'r')
    track(im,300,y+210,1320,68,l,r,0 if 2.82<t<3.57 else 1 if 3.57<=t<4.27 else -1)
    if 4.27<t<5.88:
        grow=e(t,4.27,4.42)*(1-e(t,5.73,5.88))
        p=300+(l+r)*165
        circ(im,p,y+244,24*grow,WHITE);circ(im,p,y+244,14*grow,V)
    for xx,s in [(300,'0.0s'),(1620,'4.0s')]:ct(im,xx,y+320,s,24,GRAY)
    y+=402
    card(im,211,y,1498,237)
    txt(im,278,y+63,'画面比例',38,INK,1)
    idx=sum(e(t,a,a+.29) for a in [2.68,3.57,4.31,5.04])
    chips(im,276,y+116,[260]*5,78,['原比例','3:4','1:1','4:5','9:16'],idx,30,17)
def studio(im,t):
    p=e(t,1.88,2.54)
    if p<.5:
        old=im.copy()
        devices(old,t)
        if p>0:
            z=1-p*.26
            old=old.resize((W,H),I.Resampling.BICUBIC,box=(772*(1-z),815*(1-z),772+1148*z,815+265*z))
    if p<.5:
        place(im,old,0,0,1-e(p,0,.5))
        ct(im,960,217-86*p+25*(1-e(t,-.15,.52)),'桌面与安卓，同一套工作台',66,INK,1,e(t,-.15,.52)*(1-e(p,0,.5)))
    else:
        closeup=im.copy()
        editor(closeup,t)
        ct(closeup,960,217+16*(1-p),'拖动两端裁剪，拖动中间平移',66,INK,1)
        place(im,closeup,0,0,e(p,.5,1))



@cache(3)
def mat(i):
    return covers._frame_overlay(LW,LH,['polaroid','film','minimal'][i],['湖畔 · 2026','35 MM','湖畔 · 2026'][i])
def framed(im,i):
    a=mat(i)
    x,y=xy(602-a.width/2,259-(a.width-LW)/2)
    shade(im,x,y,a.width,a.height,1)
    place(im,a,x,y)
def checked(im,x,y,s):
    rr(im,x,y,319,60,30,WHITE,EDGE)
    circ(im,x+35,y+30,16,V)
    tick(im,x+35,y+30,8,WHITE,3)
    txt(im,x+63,y+30,s,26,V,1)
def film(im,t):
    p=e(t,-.17,.54)
    txt(im,1148,253+26*(1-p),'会动的拍立得',64,INK,1,k=p)
    checked(im,1150,335,'相框作用于动态画面')
    checked(im,1483,335,'滤镜作用于动态画面')
    f=sum(e(t,q,q+.32) for q in (.86,1.94,3.07,4.34,5.5))
    j=int(f); a=f-j
    pic=lake(t+3.4)
    graded=covers._filter(pic,FILTERS[j])
    if a:graded=I.blend(graded,covers._filter(pic,FILTERS[j+1]),a)
    idx=sum(e(t,q,q+.33) for q in (3.77,5.48))
    i=int(idx)
    if idx>i:
        after=im.copy();framed(after,i+1)
        framed(im,i);place(im,after,0,0,idx-i)
    else:framed(im,i)
    im.paste(graded,(152,259))
    for n,s in enumerate(covers.COVER_FILTERS.values()):
        x=1151+223*(n%3); y=444+n//3*191
        u=cl(1-abs(n-f))
        rr(im,x,y,205,168,22,WHITE,mix(WHITE,V,u),4)
        photo(im,sample(n).resize((179,100),LZ),x+13,y+12,14)
        ct(im,x+102,y+138,s,25,mix(GRAY,V,u),1)
        if u>.05:
            circ(im,x+165,y+40,19*u,V,WHITE,2)
            tick(im,x+165,y+40,9*u,WHITE,3)
    chips(im,1151,851,[185,242,198],74,['拍立得','35mm 胶片','极简画廊'],idx,25,13)

def motion(im,t):
    headline(im,t,'让节奏自然起落')
    y=round(313+(1-e(t,-.15,.55))*40)
    card(im,200,y,1520,309)
    txt(im,261,y+62,'动态特效',37,INK,1)
    # Continuous end positions between takes. Repeat restarts on the left.
    q=sum(e(t,a-.16,a+.16) for a in [1.36,3.23,4.55])
    chips(im,518,y+29,[225,407,192,267],66,['正常播放','往返循环 Boomerang','倒放','双倍循环'],q,27,16)
    def pos(t):
        if t<1.36:return e(t,.02,1.36)
        if t<3.23:return 1-e(t,1.36,2.295)+e(t,2.295,3.23)
        if t<4.55:return 1-e(t,3.23,4.55)
        return e(t,4.55,5.27) if t<5.27 else e(t,5.27,6.)
    def path(u): return (288+1344*u,y+212-40*sin(2*pi*u))
    stroke(im,[path(i/280) for i in range(281)],'#E9E5FA',6)
    for j in range(25):
        x,z=path(j/24)
        circ(im,x,z,6 if j%6 else 9,'#D5C9FF')
    for i in range(32):
        u=i/31; pt=pos(t-.29*(1-u))
        if abs(pt-pos(t))<.69: circ(im,*path(pt),4+13*u,mix(LIL,'#9771EF',u))
    x,z=path(pos(t))
    circ(im,x,z,41,LIL)
    circ(im,x,z,32,V)
    circ(im,x,z,14,MINT)
    y=round(659+40*(1-e(t,.02,.73)))
    card(im,200,y,1520,331)
    txt(im,261,y+61,'音频淡入淡出',37,INK,1)
    switch(im,1613,y+61)
    for i in range(121):
        u=i/120
        envelope=e(u,0,.246)*e(1-u,0,.246)
        v=(.51+.15*sin(i*.61+t*6)+.16*sin(i*1.39+t*4.5)+.11*sin(t*8+i*2.75))
        amp=3+92*envelope*v*e(t,.1,.79)
        rr(im,275+u*1362,y+199-amp,7,2*amp,4,mix(A,B,u))
    for side in [1,-1]:
        pathenv=[(960+side*(681-i*3.354),y+199-94*ease(i/100)) for i in range(101)]
        stroke(im,pathenv,'#AE91F6',4)
        circ(im,*pathenv[0],8,V);circ(im,*pathenv[-1],8,V)
        ct(im,960+side*587,y+273,'淡入' if side<0 else '淡出',24,V,1)
@cache(4)
def thumbnail(j):
    if j<2:
        p=lake(4+j*3)
        return ImageOps.fit(covers._filter(p,['fuji','warm'][j]),(102,71),method=LZ,centering=(.05 if not j else .98,.5))
    if j==2:
        p=ramp(204,142,[(0,'#885044'),(142,'#D4AA86')])
        circ(p,158,76,23,None,'#FFEDDE',11)
        circ(p,94,71,64,'#EDD4B6',WHITE,7);circ(p,94,71,53,'#AA5936','#E7A664',6)
        for i in range(5):
            r=36-i*6
            D.Draw(p).polygon([(94+r*sin(j*pi/50)**3,65-r*(.82*cos(j*pi/50)-.32*cos(j*pi/25)-.17*cos(3*j*pi/50))) for j in range(100)],'#FFEAD0' if i%2==0 else '#BD8057')
    else:
        p=ramp(204,142,[(0,'#252159'),(86,'#C759AE'),(142,'#391F60')])
        circ(p,144,37,18,'#FFD595')
        rng=random.Random(32)
        for i in range(11):
            x=i*20; y=rng.randrange(42,108)
            rr(p,x,y,19,150,0,'#201B45')
            for b in range(y+4,142,9):
                for l in range(3):
                    if rng.random()<.6:rr(p,x+2+l*6,b,3,5,0,rng.choice([B,'#FFB892',MINT]))
    return p.resize((102,71),LZ)
@cache(24)
def glyph(kind,color,size):
    # Uniform round-ended line work in a 64-unit box
    p=I.new('RGBA',(192,192))
    def line(*ps):stroke(p,[(x*3,y*3) for x,y in ps],color,12)
    def rect(x,y,w,h,r=5):rr(p,x*3,y*3,w*3,h*3,r*3,None,color,11)
    def circle(x,y,r):circ(p,x*3,y*3,r*3,None,color,11)
    if kind=='pc':
        rect(4,7,56,39);line((32,46),(32,56));line((18,56),(46,56))
        line((32,15),(32,35));line((23,26),(32,35),(41,26))
    if kind=='phone':
        rect(14,3,36,58,7);line((28,54),(36,54))
        circle(32,28,11);circ(p,132,45,9,color)
    if kind=='chip':
        rect(11,11,42,42);rect(22,22,20,20,3)
        for a in [21,32,43]:
            for x,y in [(3,10),(54,61)]:line((a,x),(a,y));line((x,a),(y,a))
    if kind=='safe':
        line((32,4),(55,13),(54,35),(49,46),(42,54),(32,60),(22,54),(15,46),(10,35),(9,13),(32,4))
        line((21,31),(29,39),(43,24))
    if kind=='lock':
        rect(10,25,44,34,6);D.Draw(p).arc((54,12,138,102),180,360,color,12)
        line((18,18),(18,25));line((46,18),(46,25));line((32,39),(32,46))
    if kind=='update':
        D.Draw(p).arc((21,21,171,171),-48,252,color,12)
        line((38,4),(51,15),(38,21));line((32,21),(32,43));line((23,34),(32,43),(41,34))
    if kind=='link':
        # branching source repository mark
        circle(15,12,7);circle(15,52,7);circle(49,12,7)
        line((15,19),(15,45));line((49,19),(49,24),(45,30),(38,33),(23,33),(15,42))
    return p.resize((size,size),LZ)
def ico(im,x,y,name,size,c=V):place(im,glyph(name,c,size),x-size/2,y-size/2)
def batch(im,t):
    headline(im,t,'批量生成，一次导出')
    y=round(313+45*(1-e(t,-.14,.52)))
    x=127
    card(im,x,y,973,662)
    txt(im,x+50,y+74,'批量队列',43,INK,1)
    ps=[e(t,.53+1.09*i,1.62+1.09*i) for i in range(4)]
    total=sum(ps)
    txt(im,x+916,y+74,f'{ps.count(1)} / 4',38,GREEN if total==4 else V,1,'r')
    rr(im,x+52,y+132,865,16,8,LIL)
    bar(im,x+52,y+132,865*total/4,16,8)
    for i,s in enumerate(['旅行片段.mp4','海边日落.mp4','咖啡拉花.mp4','城市夜景.mp4']):
        cy=y+230+i*116
        p=ps[i]
        if 0<p<1:rr(im,x+30,cy-54,912,108,21,LIL)
        photo(im,thumbnail(i),x+53,cy-35,12)
        txt(im,x+184,cy,s,30,INK,1)
        if 0<p<1:
            txt(im,x+700,cy,f'{int(p*100)}%',24,V,1,'r')
            pill(im,x+825,cy,'转换中',25,WHITE,V,178)
        elif p==1:
            rr(im,x+736,cy-27,178,54,27,'#E1F8F0')
            tick(im,x+774,cy,11,GREEN)
            txt(im,x+800,cy,'已完成',25,GREEN,1)
        else:pill(im,x+825,cy,'待转换',25,PALE,GRAY,178)
    for i,(name,osname,copy,fmt) in enumerate([('pc','桌面端','一键打包下载','.zip'),('phone','安卓端','直接保存到相册','DCIM/Camera/')]):
        y=round(313+350*i+60*(1-e(t,.08+i*.17,.7+i*.17)))
        x=1144
        card(im,x,y,649,312)
        rr(im,x+50,y+45,86,86,26,LIL)
        ico(im,x+93,y+88,name,56)
        txt(im,x+162,y+88,osname,36,INK,1)
        txt(im,x+50,y+183,copy,32,INK,1)
        txt(im,x+50,y+247,fmt,29,V,1)
        z=spring(t,4.87+i*.15,5.58+i*.15)
        if z>0:
            circ(im,x+561,y+88,29*z,GREEN)
            tick(im,x+561,y+88,14*z,WHITE,5)



def formats(im,t):
    headline(im,t,'原生实况，跨平台分享')
    for i,(title,sub,detail) in enumerate([
            ('华为 / 荣耀','HarmonyOS','原生 40 字节 LIVE_ 动态照片直出'),
            ('小米 / OPPO / vivo / 小红书','Motion Photo','标准 MVIMG_ + XMP 实况图'),
            ('iOS Live Photo','JPG + MOV','配对 .zip / .livp 归档')]):
        x=104+579*i
        s=spring(t,i*.14-.09,i*.14+.72)
        y=round(319+95*(1-s))
        card(im,x,y,554,481)
        cx=x+277;cy=y+151
        circ(im,cx,cy,116,PALE)
        circ(im,cx,cy,95,LIL)
        dy=round(5*sin(t*2.3+i))
        # Studio-format miniatures with live, playback and paired-file symbols.
        if i==2:
            rr(im,cx-61,cy-82+dy,177,142,22,ARC)
            rr(im,cx-47,cy-68+dy,150,116,15,A)
        px=cx-91-22*(i==2); py=cy-72+dy+13*(i==2)
        rr(im,px-6,py-6,194,156,26,WHITE)
        photo(im,ImageOps.fit(sample([2,3,0][i]),(182,144),method=LZ),px,py,20)
        if i==0:symbol(im,cx+74,cy+56+dy,79)
        if i==1:
            circ(im,cx+74,cy+56+dy,40,WHITE)
            play(im,cx+74,cy+56+dy,34)
        if i==2:
            circ(im,cx+60,cy+56+dy,40,WHITE)
            circ(im,cx+60,cy+56+dy,34,V)
            D.Draw(im).polygon([(cx+52,cy+41+dy),(cx+52,cy+71+dy),(cx+76,cy+56+dy)],WHITE)
        for j,(a,b) in enumerate([(-131,-63),(134,-34),(-110,87)]):
            sparkle(im,cx+a,cy+b,12+4*sin(t*4+j),ARC if j else '#7DDCC0')
        ct(im,cx,y+305,title,34 if i==1 else 40,INK,1,limit=515)
        ct(im,cx,y+363,sub,27,V,1)
        ct(im,cx,y+426,detail,26,GRAY,limit=515)
    y=round(913+40*(1-e(t,.36,1.1)))
    for i,(name,s) in enumerate([('safe','100% 本地离线'),('chip','芯片硬件加速'),('lock','零上传保护隐私')]):
        x=960+(i-1)*532
        ico(im,x-138,y,name,53)
        ct(im,x+39,y,s,33,INK,1)
        if i!=2:rr(im,x+266,y-19,2,38,1,ARC)
def close(im,t):
    u=e(t,1.08,2.13)
    yy=round(326-63*u)

    for i in range(3):
        q=(.14*t+i/3)%1
        if t<1.59:circ(im,960,yy,146+215*q,None,mix(BG,ARC,.65*sin(q*pi)**2*(1-e(t,1.02,1.59))),3)
    for i,(x,dy) in enumerate([(695,-61),(1205,83),(1190,-80),(764,93)]):
        sparkle(im,x,yy+dy,16+5*sin(t*3+i),ARC if i%2 else '#86DFC7')
    symbol(im,960,yy,(277-47*u)*spring(t,-.44,.55),1,1,1,1,(1+sin(5*t))*.38)
    if u<1:
        a=I.new('RGBA',(790,113))
        rr(a,0,0,790,113,56,WHITE,EDGE)
        ico(a,71,56,'update',58)
        ct(a,432,56,'GitHub Releases 自动检查更新',39,V,1)
        place(im,a,565,round(587+17*u),1-e(t,1.1,1.59))
    p=e(t,1.59,2.18)
    ct(im,960,516+47*(1-p),'LivePhoto Studio v2.2.0',87,INK,1,p)
    y=round(687+42*(1-e(t,1.76,2.34)))
    a=I.new('RGBA',(1306,114))
    rr(a,0,0,1306,114,57,WHITE,EDGE)
    url='github.com/zhangyifanscu-dotcom/Livephoto-Studio'
    w=label(url,40,1).width
    ico(a,653-w/2-32,57,'link',45)
    ct(a,687,57,url,40,V,1,limit=1180)
    place(im,a,307,y-57,e(t,1.76,2.34))
    p=e(t,1.78,2.46)
    ct(im,960,845+33*(1-p),'作者：Yifan Zhang  ·  vx: zhangyifan5045',36,GRAY,0,p)
SCENES=[launch,studio,film,motion,batch,formats,close]
def frame(f):
    t=f/FPS
    i=sum(t>=x for x in CUTS)-1
    bg=background(t)
    def draw(j):
        im=bg.copy()
        SCENES[j](im,t-CUTS[j])
        if 0<j<6:header(im,j+1,t-CUTS[j])
        return im
    at=i+int(t-CUTS[i]>.4)
    if 0<at<7 and abs(t-CUTS[at])<.26:
        p=e(t,CUTS[at]-.26,CUTS[at]+.26)
        # Fade through the ambient layer so outgoing and incoming text never overprint.
        mid=bg.copy()
        if 1<at<6:header(mid,at+1,0)
        if p<.5:return I.blend(draw(at-1),mid,e(p,0,.5))
        return I.blend(mid,draw(at),e(p,.5,1))
    return draw(i)

# 96 BPM, 16 bars, four variations on Fmaj7 / G6 / Em7 / Am7.
# Every voice is generated from oscillators and filtered noise.
def music():
    sr=44100
    length=40*sr
    left=array.array('f',[0])*length
    right=array.array('f',[0])*length
    rng=random.Random(220)
    def voice(start,note,dur,level,pan=0,style='keys'):
        off=round(start*sr)
        n=min(round(dur*sr),length-off)
        if n<1:return
        omega=tau*440*2**((note-69)/12)/sr
        l=level*sqrt(.5-pan*.48);r=level*sqrt(.5+pan*.48)
        state=0.
        attack={'keys':.012,'bass':.042,'chime':.009,'hat':.001,'pulse':.005}[style]
        release=min(dur*.25,.36)
        decay={'keys':1.52,'bass':.76,'chime':1.83,'hat':49,'pulse':22}[style]
        for j in range(n):
            s=j/sr; x=omega*j
            env=exp(-s*decay)
            if s<attack:env*=ease(s/attack)
            if dur-s<release:env*=ease((dur-s)/release)
            if style=='keys':
                # FM tine with a short bell transient, soft detuned body
                a=.66*sin(x+.47*exp(-4.1*s)*sin(2.003*x))+.31*sin(.9987*x)+.10*sin(2.001*x)+.065*exp(-6*s)*sin(x*6.97)
                a*=.94+.06*cos(tau*4.2*s)
            elif style=='bass':
                a=sin(x)+.23*sin(2*x)+.07*sin(3*x)
            elif style=='chime':
                a=.71*sin(x)+.24*sin(2.003*x)+.1*sin(3.992*x)+.14*sin(1.002*x)
            elif style=='hat':
                noise=rng.uniform(-1,1)
                a=noise-state;state=noise
            else:a=sin(x+4.4*(1-exp(-49*s)))
            a*=env
            left[off+j]+=l*a; right[off+j]+=r*a
    chords=[(41,[53,57,60,64,69,72]),(43,[55,59,62,64,71,74]),(40,[52,55,59,62,67,71]),(45,[57,60,64,67,72,76])]
    beat=.625
    patterns=[[0,2,3,1,4,3,2,None],[0,3,1,2,5,None,3,2],[0,1,3,4,None,2,4,3],[0,2,1,3,4,3,None,2]]
    for barno in range(16):
        start=barno*2.5
        root,keys=chords[barno%4]
        voice(start,root-12,2.53,.245,0,'bass')
        voice(start+beat*2.53,root,beat*1.22,.119,0,'bass')
        for j,k in enumerate(patterns[(barno+barno//4)%4]):
            t=start+j*beat/2+(j%2)*.012
            if k is not None:
                voice(t,keys[k],1.92 if j<4 else 1.35,[.179,.105,.139,.102,.154,.107,.117,.094][j],-.37+.151*k)
            if 0<barno<15:
                voice(t,89,.123,.018 if j%2 else .009,(-1)**j*.37,'hat')
                if j in (0,4):voice(t,34,.26,.115,0,'pulse')
        voice(start+.024,keys[3],2.22,.096,.35)
        voice(start+.037,keys[1],1.73,.081,-.32)
    for t,notes in [(1.55,[76,81]),(5,[79,83]),(11,[76,81]),(18,[76,79]),(24,[72,76]),(30,[76,81]),(35,[79,83]),(37.1,[76,72,69])]:
        for j,note in enumerate(notes):
            voice(t+.185*j,note,2.05,.075-j*.011,(-1)**j*.43,'chime')
    # Cross-channel early reflections and soft stereo tails
    peak=0
    for j in range(length):
        a=left[j];b=right[j]
        if j>=13781:
            a+=.145*right[j-13781]+.081*left[j-3487]
            b+=.145*left[j-13781]+.081*right[j-4189]
        left[j]=a;right[j]=b
        peak=max(peak,abs(a),abs(b))
    audio=array.array('h')
    for j in range(length):
        gain=25600/peak
        if j<sr:gain*=ease(j/sr)
        if j>length-sr*2:gain*=ease((length-1-j)/(sr*2))
        audio.append(round(left[j]*gain));audio.append(round(right[j]*gain))
    with wave.open(str(WAV),'wb') as file:
        file.setparams((2,2,sr,0,'NONE','NONE'))
        file.writeframes(audio.tobytes())



def render():
    from concurrent.futures import ThreadPoolExecutor
    from collections import deque
    start=time.perf_counter()
    cmd=[FF,'-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1920x1080',
         '-framerate','30','-i','pipe:0','-i',str(WAV),'-map','0:v','-map','1:a',
         '-vf','scale=out_color_matrix=bt709,format=yuv420p','-colorspace','bt709',
         '-color_primaries','bt709','-color_trc','bt709','-c:v','libx264','-pix_fmt','yuv420p',
         '-crf','18','-preset','medium','-c:a','aac','-ar','44100','-ac','2','-b:a','192k','-aac_coder','fast','-cutoff','15600',
         '-movflags','+faststart','-metadata','title=LivePhoto Studio v2.2.0',str(MOV)]
    # Keep only a short ordered pipeline in RAM, with no frame files.
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                pending=deque()
                for i in range(1207):
                    if i<1200:pending.append(pool.submit(frame,i))
                    if i>=7:
                        proc.stdin.write(pending.popleft().result().tobytes())
                        if (i-6)%120==0:print(f'{i-6}/1200  {time.perf_counter()-start:.2f}s',flush=True)
        finally:
            proc.stdin.close()
    if proc.returncode:raise RuntimeError(proc.returncode)
    return time.perf_counter()-start

def verify():
    probe=ff.probe_video(MOV)
    print(probe,flush=True)
    assert all(probe[k]==v for k,v in dict(width=1920,height=1080,duration=40.,fps=30.,
                      has_audio=True,video_codec='h264',audio_codec='aac').items())
    # Full video/audio decode, frame accounting and audio peak measurement.
    check=subprocess.run([FF,'-hide_banner','-nostats','-xerror','-i',str(MOV),'-af','volumedetect',
                          '-progress','pipe:1','-f','null','-'],capture_output=True,check=True)
    info=check.stderr.decode('utf8','replace')
    frames=int(re.findall(rb'frame=(\d+)',check.stdout)[-1])
    assert frames==1200 and '44100 Hz, stereo' in info and 'yuv420p' in info
    print('\n'.join(s for s in info.splitlines() if 'Stream #0:' in s or 'volume:' in s))
    data=MOV.read_bytes()
    assert 0<data.find(b'moov')<data.find(b'mdat')
    previews=OUT/'preview_frames'
    previews.mkdir(exist_ok=True)
    for i,t in enumerate(TIMES,1):
        dest=previews/f'{i:02d}_{t:04.1f}s.png'
        ff.run_ffmpeg(['-y','-ss',str(t),'-i',str(MOV),'-frames:v','1','-update','1',str(dest)])
        with I.open(dest) as a:
            assert a.size==(W,H)
            a.verify()
    return {**probe,'frames':frames,'faststart':True,'audio_hz':44100,'channels':2,'pixel_format':'yuv420p'}
if __name__=='__main__':
    start=time.perf_counter()
    if '--verify' in sys.argv:
        print(verify())
    else:
        if '--reuse-wav' not in sys.argv or not WAV.exists():music()
        print('Encoding with',FF,flush=True)
        elapsed=render()
        probe=verify()
        probe.update(render_seconds=round(elapsed,2),wall_seconds=round(time.perf_counter()-start,2))
        print(probe)
        (OUT/'verification.json').write_text(json.dumps(probe,indent=2),encoding='utf8')





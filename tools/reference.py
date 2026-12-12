#!/usr/bin/env python3
"""Independent edge-function rasterizer and numerical perspective checks."""
import math
from pathlib import Path
import numpy as np
from PIL import Image

FACES = [(0,2,3,1),(4,5,7,6),(0,4,6,2),(1,3,7,5),(0,1,5,4),(2,6,7,3)]
TEXTURE = np.array([int(x,16) for x in Path('assets/texture.hex').read_text().split()], dtype=np.uint16)
RECIP = np.array([int(x,16) for x in Path('assets/reciprocal.hex').read_text().split()], dtype=np.int64)
Y,X = np.mgrid[:480,:720]
SX,SY = 16*X+8,16*Y+8

def truncdiv(a,b):
    return (abs(int(a))//abs(int(b))) * (-1 if (a<0)!=(b<0) else 1)

def vertices(frame, fixed=True):
    angles=[(frame%512)*2*math.pi/512, (frame*3%512)*2*math.pi/512]
    sx,cx,sy,cy=math.sin(angles[0]),math.cos(angles[0]),math.sin(angles[1]),math.cos(angles[1])
    if fixed: sx,cx,sy,cy=[round(v*16384) for v in (sx,cx,sy,cy)]
    result=[]
    for n in range(8):
        x,y,z=[(4096 if fixed else 1)*(1 if n>>k&1 else -1) for k in range(3)]
        if fixed:
            tx=(x*cy+z*sy)>>14; tz=(z*cy-x*sy)>>14
            ty=(y*cx-tz*sx)>>14; zz=((y*sx+tz*cx)>>14)+20480
            result.append((5760+truncdiv(tx*5400,zz),3840+truncdiv(-ty*6400,zz),truncdiv(1<<30,zz)))
        else:
            tx=x*cy+z*sy; tz=z*cy-x*sy
            ty=y*cx-tz*sx; zz=y*sx+tz*cx+5
            result.append((16*(360+337.5*tx/zz),16*(240-400*ty/zz),2**18/zz))
    return np.array(result)

def tint(c,face):
    r=(c>>11)&31; g=(c>>5)&63; b=c&31
    if face==1: return (b<<11)|(g<<5)|r
    if face==2: return ((g>>1)<<11)|(((b<<1)|(g&1))<<5)|r
    if face==3: return (r<<11)|((g>>1)<<5)|b
    if face==4: return ((r>>1)<<11)|(g<<5)|b
    if face==5: return (r<<11)|(g<<5)|(b>>1)
    return c

def render(frame, fixed=True):
    verts=vertices(frame,fixed)
    image=np.zeros((480,720),np.uint16)
    depth=np.zeros((480,720),np.int64 if fixed else np.float64)
    max_uv_error=0.
    covered=np.zeros((480,720),np.int8)
    for face,quad in enumerate(FACES):
        for corners in ((0,1,2),(0,2,3)):
            p=verts[[quad[c] for c in corners]]
            x,y,q=p.T
            area=(x[1]-x[0])*(y[2]-y[0])-(x[2]-x[0])*(y[1]-y[0])
            if area<(16 if fixed else 1e-8): continue
            mask=np.ones((480,720),bool)
            for a,b in ((0,1),(1,2),(2,0)):
                inclusive=y[b]<y[a] or (y[b]==y[a] and x[b]>x[a])
                e=(y[a]-y[b])*SX+(x[b]-x[a])*SY+x[a]*y[b]-x[b]*y[a]
                mask &= e>= (0 if inclusive else (1 if fixed else 1e-8))
            attributes=[q, q*np.array([0,1,1] if corners[1]==1 else [0,1,0]), q*np.array([0,0,1] if corners[1]==1 else [0,1,1])]
            samples=[]
            exact_samples=[]
            invalid=False
            for a in attributes:
                nx=(a[1]-a[0])*(y[2]-y[0])-(a[2]-a[0])*(y[1]-y[0])
                ny=(x[1]-x[0])*(a[2]-a[0])-(x[2]-x[0])*(a[1]-a[0])
                exact_samples.append(a[0]+(nx*(SX-x[0])+ny*(SY-y[0]))/float(area))
                if fixed:
                    gx=truncdiv(int(nx)<<16,area); gy=truncdiv(int(ny)<<16,area)
                    if not (-2**31<=gx<2**31 and -2**31<=gy<2**31): invalid=True
                    # RTL computes each line origin, then adds a gradient per pixel.
                    value=(int(a[0])<<12)+((gx*(SX-x[0])+gy*(SY-y[0]))>>4)
                    samples.append(value>>12)
                else: samples.append(a[0]+(nx*(SX-x[0])+ny*(SY-y[0]))/area)
            if invalid: continue
            qq,uu,vv=samples
            if fixed:
                qq=np.maximum(qq,1); uu=np.clip(uu,0,qq); vv=np.clip(vv,0,qq)
                shift=np.maximum(0,17-np.floor(np.log2(qq)).astype(np.int64))
                norm=qq<<shift
                reciprocal=RECIP[(norm>>7)&1023]
                tu=(uu*reciprocal)>>(28-shift); tv=(vv*reciprocal)>>(28-shift)
                for a,exact in ((uu,exact_samples[1]),(vv,exact_samples[2])):
                    # Measure gradient, attribute and reciprocal quantization together,
                    # before nearest-neighbor sampling, against exact barycentrics.
                    estimate=a*reciprocal/np.exp2(28-shift)
                    if np.any(mask): max_uv_error=max(max_uv_error,float(np.max(np.abs(estimate[mask]-64*exact[mask]/exact_samples[0][mask]))))
            else: tu=np.floor(64*uu/qq).astype(int); tv=np.floor(64*vv/qq).astype(int)
            win=mask & (qq>depth)
            covered+=mask
            address=np.clip(tv,0,63)*64+np.clip(tu,0,63)
            image[win]=tint(TEXTURE[address[win]].astype(np.int64),face)
            depth[win]=qq[win]
    assert np.max(covered)<=1, 'overlapping visible cube triangles / shared edge rule'
    assert max_uv_error<.25, f'perspective error {max_uv_error} texels'
    return image, max_uv_error

def rgb(image):
    r=(image>>11)&31; g=(image>>5)&63; b=image&31
    return np.stack(((r<<3)|(r>>2),(g<<2)|(g>>4),(b<<3)|(b>>2)),axis=-1).astype(np.uint8)

def main():
    def binary_dilation(mask):
        padded=np.pad(mask,1)
        return (padded[1:-1,1:-1] | padded[:-2,1:-1] | padded[2:,1:-1] |
                padded[1:-1,:-2] | padded[1:-1,2:])
    files=list(Path('build').glob('frame_*.rgb565'))
    assert files, 'run the renderer simulation first'
    worst=0.
    for path in sorted(files):
        frame=int(path.stem.split('_')[1])
        actual=np.fromfile(path,dtype='<u2').reshape(480,720)
        expected,error=render(frame)
        bad=np.count_nonzero(actual!=expected)
        assert bad==0, f'frame {frame}: {bad} pixels differ from fixed-point reference'
        if frame==0:
            rows,cols=np.nonzero(actual)
            physical_width=(cols.max()-cols.min()+1)*32/27
            physical_height=rows.max()-rows.min()+1
            assert abs(physical_width-physical_height)<2, 'front face is not square after 32:27 pixel-aspect correction'
        floating,_=render(frame,False)
        # The silhouette may move by one pixel after subpixel quantization.
        a=actual!=0; f=floating!=0
        assert np.all(~a | binary_dilation(f)) and np.all(~f | binary_dilation(a)), 'silhouette differs by >1 pixel'
        preview=Image.fromarray(rgb(actual))
        preview.save(path.with_suffix('.png'))
        preview.resize((1280,720),Image.Resampling.NEAREST).save(path.with_suffix('.display.png'))
        worst=max(worst,error)
        print(f'PASS frame {frame}: exact pixels, floating silhouette within 1 pixel, perspective error {error:.5f} texels')
    print(f'PASS perspective error bound: {worst:.5f} < 0.25 texels')

if __name__=='__main__': main()

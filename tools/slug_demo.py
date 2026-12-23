#!/usr/bin/env python3
"""Animated PS1Slug showcase over UART, or an offline --preview image."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import math
from pathlib import Path
import struct
import time
import numpy as np
from PIL import Image
from vibe3d import RENDER_WIDTH, Client, DeviceError, FEATURE_COLOR_KEY, FEATURE_RECTANGLE, FEATURE_PREPARED, Triangle, Vertex, image_texture, PreparedScene, prepare_scene
from serial_demo import clip_polygon

ASSETS=Path(__file__).resolve().parents[1]/'assets/slug'
BACKGROUND=0x1083
# Sample well inside the grayscale region, away from grass at rows 32..47.
GRAYSCALE_V=56.5/64


def rotation(axis,angle):
    c,s=math.cos(angle),math.sin(angle); r=np.eye(4)
    a,b=((1,2),(2,0),(0,1))[axis]
    r[a,a]=r[b,b]=c; r[a,b]=-s; r[b,a]=s
    return r


def blink(seconds):
    # The PS1 animation squashes the 3D pupils, leaving the eye billboards round.
    t=seconds%6
    if t<4: return 1.
    index=int((t-4)*15)
    return 2.**-(0,1,2,3,3,3,2,1,0)[index] if index<9 else 1.


class Slug:
    def __init__(self,assets=ASSETS):
        self.azimuth=1.2; self.elevation=.5; self.roll=0.
        self.appendage_lod=20
        self.assets=Path(assets)
        self.model=json.loads((self.assets/'model.json').read_text())
        self.local=np.array(self.model['local'])
        self.inverse_bind=np.array(self.model['inverse_bind'])
        self.meshes={key:(np.c_[mesh['positions'],np.ones(len(mesh['positions']))],
                          np.array(mesh['weights']),np.array(mesh['faces']),np.array(mesh['uv']))
                     for key,mesh in self.model['body'].items()}

    def body_positions(self,seconds,lod):
        points,weights,_,_=self.meshes[str(lod)]
        worlds=[]
        for i,matrix in enumerate(self.local):
            if i: matrix=matrix@rotation(0,.10*math.sin(seconds*1.1))
            worlds.append(matrix if not i else worlds[-1]@matrix)
        matrices=np.array(worlds)@self.inverse_bind
        transformed=np.einsum('jab,vb->vja',matrices,points)
        return np.einsum('vj,vja->va',weights,transformed)[:,:3]

    def triangles(self,seconds,lod=44,scale=.65):
        # Natural model coordinates: +X is the head, +Z is up. Correct for
        # the 2.5:1 aspect of each render sample in 640x480 output.
        azimuth=self.azimuth+seconds*2*math.pi/30; elevation=self.elevation
        toward=np.array([math.cos(azimuth)*math.cos(elevation),math.sin(azimuth)*math.cos(elevation),math.sin(elevation)])
        right=np.cross([0,0,1],toward); right/=np.linalg.norm(right)
        up=np.cross(toward,right)
        right,up=right*math.cos(self.roll)+up*math.sin(self.roll),up*math.cos(self.roll)-right*math.sin(self.roll)
        center=np.array([-5.3,0,1.25]); distance=24.
        focal=1000.*scale
        stretch=math.sin(seconds*2*math.pi/(256/59.94006))
        deform=np.array([1.,1+.125*stretch,1-.125*stretch])
        triangles=[]
        def camera(points):
            relative=np.array(points)*deform-center
            return np.column_stack((relative@right,relative@up,distance-relative@toward))
        def emit(points,uv,texture=0,key=False,cull=True):
            p=camera(points)
            if cull:
                a,b=p[1]-p[0],p[2]-p[0]
                determinant=(a[1]*b[2]-a[2]*b[1])*p[0,0]+(a[2]*b[0]-a[0]*b[2])*p[0,1]+(a[0]*b[1]-a[1]*b[0])*p[0,2]
                if determinant<=0: return
            polygon=clip_polygon([(*point,*tex) for point,tex in zip(p,uv)],lambda a:a[2]-.1)
            polygon=[(RENDER_WIDTH/2+focal*(RENDER_WIDTH/640)*x/z,240-focal*y/z,1/z,u/z,v/z) for x,y,z,u,v in polygon]
            for d in (lambda a:a[0],lambda a:RENDER_WIDTH-a[0],lambda a:a[1],lambda a:480-a[1]):
                if polygon: polygon=clip_polygon(polygon,d)
            for i in range(1,len(polygon)-1):
                vertices=tuple(Vertex(x,y,q,uq/q,vq/q) for x,y,q,uq,vq in (polygon[0],polygon[i],polygon[i+1]))
                triangles.append(Triangle(vertices,texture,key))
        ground=np.array([[-14,-9,0],[4,-9,0],[4,9,0],[-14,9,0]],dtype=float)/deform
        ground_uv=((.01,.51),(.99,.51),(.99,.74),(.01,.74))
        for face in ((0,1,2),(0,2,3)):
            emit(ground[list(face)],[ground_uv[i] for i in face],2,False,False)
        _,_,faces,uvs=self.meshes[str(lod)]
        positions=self.body_positions(seconds,lod)
        body_camera=camera(positions)
        if np.all(body_camera[:,2]>=.1):
            sx=RENDER_WIDTH/2+focal*(RENDER_WIDTH/640)*body_camera[:,0]/body_camera[:,2]
            sy=240-focal*body_camera[:,1]/body_camera[:,2]
            inside=np.all((sx>=0)&(sx<=RENDER_WIDTH)&(sy>=0)&(sy<=480))
        else: inside=False
        if inside:
            # Project shared vertices once. Most showcase poses need no clipping;
            # avoid 44 camera transforms and five polygon-clip passes per face.
            q=1/body_camera[:,2]
            fx,fy=sx[faces],sy[faces]
            area=(fx[:,1]-fx[:,0])*(fy[:,2]-fy[:,0])-(fx[:,2]-fx[:,0])*(fy[:,1]-fy[:,0])
            for i in np.flatnonzero(area<0):
                vertices=tuple(Vertex(float(sx[v]),float(sy[v]),float(q[v]),float(u*q[v]/q[v]),float(w*q[v]/q[v]))
                               for v,(u,w) in zip(faces[i],uvs[i]))
                triangles.append(Triangle(vertices))
        else:
            for face,uv in zip(faces,uvs): emit(positions[face],uv)
        appendage_lod=self.appendage_lod
        for side in (-1,1):
            upper=(rotation(0,-side*.460194)@rotation(1,.306796))[:3,:3]
            anchor=np.array([0,side*.5,1.])
            # Original octagonal stalk, reduced to four sides for the low LODs.
            if appendage_lod==44:
                stalk=self.model['stalk']; sp=np.array(stalk['positions'])*1.25; sf=stalk['faces']
            else:
                original=np.array(self.model['stalk']['positions'])*1.25
                radius=np.max(original[:,0]); low,high=original[:,2].min(),original[:,2].max()
                sp=np.array([(radius*math.cos(a),radius*math.sin(a),z) for z in (low,high) for a in np.arange(4)*math.pi/2])
                sf=[f for j in range(4) for f in ((j,(j+1)%4,j+4),((j+1)%4,(j+1)%4+4,j+4))]
            if appendage_lod<=20:
                # Coarse stalk: a camera-facing ribbon at the original endpoints.
                low,high=sp[:,2].min(),sp[:,2].max()
                axis=upper[:,2]; across=np.cross(axis,toward); across/=np.linalg.norm(across)
                radius=np.max(np.linalg.norm(sp[:,:2],axis=1))
                ends=[anchor+axis*z for z in (low,high)]
                sp=np.array([ends[0]-across*radius,ends[0]+across*radius,ends[1]+across*radius,ends[1]-across*radius])
                sf=[(0,1,2),(0,2,3)]
            else: sp=sp@upper.T+anchor
            for face in sf:
                points=sp[list(face)]; normal=np.cross(points[1]-points[0],points[2]-points[0]); normal/=np.linalg.norm(normal)
                gray=round(7+7*max(0,normal@np.array([.2,-.4,.8944])))
                u=(gray*4+1.5)/64
                emit(points,[(u,GRAYSCALE_V)]*3,2,cull=appendage_lod>20)
            eye_center=upper@np.array([0,0,2.15])+anchor
            # Deform the center with the body but keep the billboard circular
            # in camera space. Undo deform on offsets before the common camera.
            corners=[eye_center+(right*x+up*y)/deform for x,y in ((-.9,.9),(.9,.9),(.9,-.9),(-.9,-.9))]
            p=camera(corners)
            # A single axis-aligned sprite avoids six per-line edge divisions.
            q=1/p[0,2]
            x0,x1=RENDER_WIDTH/2+focal*(RENDER_WIDTH/640)*p[[0,1],0]*q
            y0,y1=240-focal*p[[0,3],1]*q
            # Clip the rectangle by interpolating its UV endpoints.
            left,rect_right=max(0.,x0),min(float(RENDER_WIDTH),x1); top,bottom=max(0.,y0),min(480.,y1)
            if left<rect_right and top<bottom:
                u0,u1=(left-x0)/(x1-x0),(rect_right-x0)/(x1-x0)
                v0,v1=(top-y0)/(y1-y0),(bottom-y0)/(y1-y0)
                triangles.append(Triangle((Vertex(left,top,q,u0,v0),Vertex(rect_right,top,q,u1,v0),Vertex(left,bottom,q,u0,v1)),1,True,True))
            pupil=self.model['pupil']; pp=np.array(pupil['positions'])
            if appendage_lod<=20:
                # Two noncoplanar faces form a raised ridge. This preserves a
                # bulging, depth-tested pupil rather than baking black into eyes.
                low,high=pp[:,0].min(),pp[:,0].max()
                cy,cz=(pp[:,1].min()+pp[:,1].max())/2,(pp[:,2].min()+pp[:,2].max())/2
                ry,rz=np.ptp(pp[:,1])/math.sqrt(2),np.ptp(pp[:,2])/math.sqrt(2)
                pp=np.array([(high,cy-ry,cz),(high,cy+ry,cz),(low,cy,cz+rz),(low,cy,cz-rz)])
                pf=[(0,1,2),(1,0,3)]
            elif appendage_lod!=44:
                unique=np.unique(pp,axis=0); apex=unique[np.argmax(unique[:,0])]
                ring=unique[unique[:,0]<apex[0]-.01]
                ring=ring[np.argsort(np.arctan2(ring[:,2]-apex[2],ring[:,1]-apex[1]))][::2]
                pp=np.vstack((apex,ring)); pf=[(0,1+i,1+(i+1)%len(ring)) for i in range(len(ring))]
            else: pf=pupil['faces']
            pp=pp*np.array([6000/4096,6000/4096-.25*stretch,(6000/4096+.25*stretch)*blink(seconds)])
            # Pupil meshes face the model's +X (head) direction. Their
            # orientation must remain fixed as the camera orbits; only the
            # white eye sprites are camera-facing. Preserve pupil dimensions
            # during the body's breathing deformation.
            pp=pp/deform+eye_center
            # Keep the keyed disk inside atlas rows 0..31, including the
            # reciprocal lookup's small perspective reconstruction error.
            pupil_uv=((.5/64,.25),(63.5/64,.25),(.5,.5/64),(.5,31.5/64))
            for face in pf:
                uv=[pupil_uv[i] for i in face] if appendage_lod<=20 else [(.02,GRAYSCALE_V)]*3
                emit(pp[list(face)],uv,2,appendage_lod<=20)
        if len(triangles)>64: raise ValueError(f'{len(triangles)} visible triangles exceeds hardware capacity; choose a lower --lod or --appendage-lod')
        return triangles

    def textures(self):
        result=[]
        for name in ('body','eye','palette'):
            if name=='eye':
                rgba=np.array(Image.open(self.assets/'eye.png').convert('RGBA'),dtype=np.uint16)
                color=((rgba[:,:,0]>>3)<<11)|((rgba[:,:,1]>>2)<<5)|(rgba[:,:,2]>>3)
                color[rgba[:,:,3]==0]=0
                result.append(color.astype('<u2').tobytes())
            elif name=='palette':
                pixels=np.array(Image.open(self.assets/'palette.png').convert('RGB'))
                noise=np.random.default_rng(9182).integers(-18,19,size=(16,64,1))
                pixels[32:48]=np.uint8(np.clip(np.array([51,111,35])[None,None,:]+noise,0,255))
                result.append(b''.join(struct.pack('<H',((int(r)>>3)<<11)|((int(g)>>2)<<5)|(int(b)>>3)) for r,g,b in pixels.reshape(-1,3)))
            else: result.append(image_texture(self.assets/f'{name}.png'))
        return result

    def preview(self,path,seconds=0,lod=44,scale=.65):
        import serial_fixtures as reference
        from vibe3d import pack_triangles
        reference.TEXTURES=np.array([np.frombuffer(t,dtype='<u2') for t in self.textures()])
        pixels=reference.raster(pack_triangles(self.triangles(seconds,lod,scale)),BACKGROUND)
        rgb=np.stack((((pixels>>11)&31)*255//31,((pixels>>5)&63)*255//63,(pixels&31)*255//31),axis=2).astype('uint8')
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        Image.fromarray(rgb).resize((640,480),Image.Resampling.NEAREST).save(path)


@dataclass(frozen=True)
class PreparedFrame:
    scene: PreparedScene
    prepare_ms: float
    seconds: float


def prepare_frame(slug, seconds, lod, scale):
    started=time.perf_counter()
    scene=prepare_scene(slug.triangles(seconds,lod,scale),BACKGROUND)
    return PreparedFrame(scene,(time.perf_counter()-started)*1000,seconds)


def print_profile(samples):
    def average(key): return sum(p.get(key,0) for p in samples)/len(samples)
    print('Timing averages (ms): '
          f'prepare {average("prepare_ms"):.2f} (pack {average("pack_ms"):.2f}, '
          f'exposed wait {average("prepare_wait_ms"):.2f}); '
          f'BEGIN {average("begin_ms"):.2f}; DRAW {average("draw_ms"):.2f}; '
          f'PRESENT {average("present_ms"):.2f}; submit {average("submit_ms"):.2f}; '
          f'request wire estimate {average("wire_min_ms"):.2f}')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port'); parser.add_argument('--baud',type=int,default=3_000_000)
    parser.add_argument('--fps',type=float,default=60); parser.add_argument('--duration',type=float,default=0)
    parser.add_argument('--lod',type=int,choices=(12,16,20,24,32,44),default=44,help='body triangle count; default preserves the original mesh')
    parser.add_argument('--appendage-lod',type=int,choices=(20,32,44),default=20,help='20: ribbons/folded pupils; 32: four-sided stalks/pupils; 44: source meshes')
    parser.add_argument('--adaptive',action='store_true',help='allow lowering body detail after a budget rejection')
    parser.add_argument('--scale',type=float,default=.65,help='scene size; default .65 preserves the full-size orbit'); parser.add_argument('--preview',type=Path)
    parser.add_argument('--time',type=float,default=0,help='animation time for offline preview')
    parser.add_argument('--profile',action='store_true',help='report CPU, command and presentation timings')
    parser.add_argument('--no-prefetch',action='store_true',help='prepare each frame synchronously for comparison')
    args=parser.parse_args(argv)
    if args.fps<=0 or not 0<args.scale<=1.5 or args.duration<0: parser.error('require positive fps, scale in (0,1.5], duration >=0')
    slug=Slug(); slug.appendage_lod=args.appendage_lod
    if args.preview:
        slug.preview(args.preview,args.time,args.lod,args.scale); print(f'Wrote {args.preview}'); return
    with Client(args.port,args.baud) as client:
        if client.get_features()&(FEATURE_COLOR_KEY|FEATURE_RECTANGLE|FEATURE_PREPARED)!=(FEATURE_COLOR_KEY|FEATURE_RECTANGLE|FEATURE_PREPARED):
            raise RuntimeError('Slug eyes require the new bitstream: run make gowin and program the board')
        print('Connected:',client.capabilities)
        for slot,data in enumerate(slug.textures()): client.upload_texture(slot,data)
        start=last=time.monotonic(); frames=0; lod=args.lod; scale=args.scale
        samples=[]; period=1/args.fps; pending=None
        # Only the main thread touches Client/serial. The single CPU worker
        # prepares an immutable next scene while serial reads release the GIL.
        with ThreadPoolExecutor(max_workers=1,thread_name_prefix='slug-prepare') as worker:
            try:
                while not args.duration or time.monotonic()-start<args.duration:
                    tick=time.monotonic(); prep_started=time.perf_counter()
                    if args.no_prefetch:
                        frame=prepare_frame(slug,tick-start,lod,scale)
                    else:
                        if pending is None: pending=worker.submit(prepare_frame,slug,tick-start,lod,scale)
                        frame=pending.result()
                        # One frame ahead, sampled from wall time: a slow serial
                        # link never turns elapsed-time animation into slow motion.
                        pending=worker.submit(prepare_frame,slug,time.monotonic()-start+period,lod,scale)
                    prepare_wait_ms=(time.perf_counter()-prep_started)*1000
                    try: result=client.present_prepared(frame.scene)
                    except DeviceError as error:
                        if error.status!=6: raise
                        if not args.adaptive:
                            raise RuntimeError(f'{error}. Body detail was kept at {lod} triangles. '
                                               'Program the updated bitstream; --adaptive permits lower detail.') from error
                        if pending is not None: pending.cancel(); pending=None
                        lower=[n for n in (32,24,20,16,12) if n<lod]
                        if lower: lod=lower[0]
                        elif scale>.45: scale*=.85
                        else: raise
                        print(f'{error}; retrying with body LOD {lod}, scale {scale:.2f}')
                        continue
                    if args.profile:
                        samples.append(dict(client.last_profile,prepare_ms=frame.prepare_ms,prepare_wait_ms=prepare_wait_ms))
                    frames+=1
                    if time.monotonic()-last>=2:
                        now=time.monotonic(); print(f'{frames/(now-last):.1f} scene updates/s; {result["cycles"]}/2000 clocks; body LOD {lod}; HDMI 60 Hz')
                        if samples: print_profile(samples); samples.clear()
                        frames=0; last=now
                    time.sleep(max(0,period-(time.monotonic()-tick)))
            except KeyboardInterrupt: pass
        if samples: print_profile(samples)
        print('Final status:',client.status())

if __name__=='__main__': main()

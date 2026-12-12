#!/usr/bin/env python3
"""Independent edge-function rasterizer and serial integration fixtures."""
from pathlib import Path
import random
import struct
import numpy as np
from vibe3d import *
from serial_demo import cube

SX,SY=np.meshgrid(np.arange(720,dtype=np.int64)*16+8,np.arange(480,dtype=np.int64)*16+8)
RECIP=np.array([int(s,16) for s in Path('assets/reciprocal.hex').read_text().split()],dtype=np.int64)
TEXTURES=np.array([int(s,16) for s in Path('assets/textures.hex').read_text().split()],dtype=np.int64).reshape(3,4096)

def div(n,d): return (abs(n)//abs(d))*(-1 if (n<0)!=(d<0) else 1)

def raster(records,background=0):
    image=np.full((480,720),background,np.uint16)
    depth=np.zeros((480,720),np.int64)
    for record in records:
        texture=record[0]
        points=np.array([struct.unpack_from('<hhIII',record,2+16*i) for i in range(3)],dtype=np.int64)
        x,y,q,u,v=points.T
        area=int((x[1]-x[0])*(y[2]-y[0])-(x[2]-x[0])*(y[1]-y[0]))
        if area<16: continue
        mask=np.ones((480,720),bool)
        for a,b in ((0,1),(1,2),(2,0)):
            inclusive=y[b]<y[a] or (y[b]==y[a] and x[b]>x[a])
            mask &= (y[a]-y[b])*SX+(x[b]-x[a])*SY+x[a]*y[b]-x[b]*y[a] >= (0 if inclusive else 1)
        attributes=[]
        for values in (q,u,v):
            nx=int((values[1]-values[0])*(y[2]-y[0])-(values[2]-values[0])*(y[1]-y[0]))
            ny=int((x[1]-x[0])*(values[2]-values[0])-(x[2]-x[0])*(values[1]-values[0]))
            gx,gy=div(nx<<16,area),div(ny<<16,area)
            if not(-2**31<=gx<2**31 and -2**31<=gy<2**31): raise ValueError('gradient overflow')
            # Hardware initializes once at the first covered pixel of each line,
            # then adds the truncated Q30 gradient for each following pixel.
            starts=np.argmax(mask,axis=1)*16+8
            origin=(int(values[0])<<12)+((gx*(starts-x[0])+gy*(SY[:,0]-y[0]))>>4)
            sample=(origin[:,None]+gx*((SX-starts[:,None])//16))>>12
            attributes.append(sample)
        qq,uu,vv=attributes
        validq=np.clip(qq,1,262143)
        uu=np.clip(uu,0,validq); vv=np.clip(vv,0,validq)
        shift=np.maximum(0,17-np.floor(np.log2(validq)).astype(np.int64))
        reciprocal=RECIP[((validq<<shift)>>7)&1023]
        tx=np.clip((uu*reciprocal)>>(28-shift),0,63)
        ty=np.clip((vv*reciprocal)>>(28-shift),0,63)
        win=mask & (qq>depth)
        image[win]=TEXTURES[texture,(ty*64+tx)[win]]
        depth[win]=qq[win]
    return image


# Captured before host-side gradient rescaling: legal vertices, overflowing uq/vq plane.
OVERFLOW_RECORD=bytes.fromhex('0000e01a1d15b51001000000000000000000c31af50a35af000035af000035af0000dc1a991357b300000000000057b30000')
PRECISION_POSES=(.0915914999084085,.27427399972572597,.2744408330588925,.6101094993898905)

def precision_fixtures():
    sequence=4000
    commands=[]
    def command(op,payload=b'',status=0,capture='-'):
        nonlocal sequence
        commands.append(f'{status} {encode_packet(op,sequence,payload).hex()} {capture}')
        sequence+=1
    command(BEGIN_SCENE,b'\0\0')
    command(DRAW_TRIANGLES,OVERFLOW_RECORD,status=5)
    command(PRESENT,status=3)
    for i,seconds in enumerate(PRECISION_POSES):
        records=pack_triangles(cube(seconds))
        command(BEGIN_SCENE,b'\0\0')
        for start in range(0,len(records),5):
            command(DRAW_TRIANGLES,b''.join(records[start:start+5]))
        capture=f'build/serial_precision{i}.rgb565'
        raster(records).astype('<u2').tofile(capture)
        command(PRESENT,capture=capture)
    Path('build/serial-precision.commands').write_text('\n'.join(commands)+'\n')


def main():
    precision_fixtures()
    sequence=0; commands=[]
    def command(op,payload=b'',status=0,capture='-',count=-1):
        nonlocal sequence
        packet=encode_packet(op,sequence,payload); sequence=(sequence+1)&65535
        commands.append(f'{status} {packet.hex()} {capture} {count}')
        return packet
    def scene(triangles,bg=0,name=None,status=0):
        records=pack_triangles(triangles)
        command(BEGIN_SCENE,struct.pack('<H',bg))
        for i in range(0,len(records),5):
            packet=command(DRAW_TRIANGLES,b''.join(records[i:i+5]))
            if name=='cube0' and i==0:
                commands.append(f'0 {packet.hex()} -')
                command(GET_STATUS,count=min(5,len(records)))
        capture='-'
        if name:
            capture=f'build/serial_{name}.rgb565'
            raster(records,bg).astype('<u2').tofile(capture)
        packet=command(PRESENT,status=status,capture=capture)
        if name=='cube0': commands.append(f'0 {packet.hex()} -')
    command(HELLO); command(GET_STATUS)
    # Corrupted, truncated, malformed COBS, unsupported protocol and UART recovery.
    raw=bytearray(encode_packet(HELLO,sequence)); raw[2]^=0x40
    commands.append(f'-1 {raw.hex()} -')
    commands.append('-1 05010200 -')
    commands.append('-2 050102 -')
    command(HELLO)
    command(0x7f,status=1)
    command(PRESENT,status=3)
    command(BEGIN_SCENE,b'\0',status=2)
    for slot in range(3):
        data=TEXTURES[slot].astype('<u2').tobytes()
        for offset in range(0,4096,126):
            chunk=data[offset*2:min(offset+126,4096)*2]
            packet=command(WRITE_TEXTURE,struct.pack('<BHB',slot,offset,len(chunk)//2)+chunk)
            if offset==0: commands.append(f'0 {packet.hex()} -')
    command(WRITE_TEXTURE,struct.pack('<BHBH',3,0,1,123),status=2)
    command(WRITE_TEXTURE,struct.pack('<BHBH',0,4096,1,123),status=2)
    scene([],0x1234,'empty')
    for n,t in enumerate((0,.63,1.81)):
        scene(cube(t),0,f'cube{n}')
    command(BEGIN_SCENE,b'\0\0')
    command(DRAW_TRIANGLES,OVERFLOW_RECORD,status=5)
    command(PRESENT,status=3)
    for n,t in enumerate(PRECISION_POSES):
        scene(cube(t),0,f'precision_full{n}')
    # Two equal-depth overlapping triangles preserve submission order; farther loses.
    tri=lambda x,y,q,tex: Triangle((Vertex(x,y,q,0,0),Vertex(x+80,y,q*.8,1,0),Vertex(x,y+60,q*.9,0,1)),tex)
    scene([tri(80,100,.2,0),tri(80,100,.2,1),tri(80,100,.1,2),tri(115,120,.4,2)],0x0841,'overlap')
    # 64 primitives spread across the screen, using all three descriptor RAM banks.
    small=[]
    for i in range(64):
        x,y=20+(i%8)*87,4+i*7
        small.append(Triangle((Vertex(x,y,.2,0,0),Vertex(x+28,y,.198,1,0),Vertex(x,y+5,.199,0,1)),i%3))
    scene(small,0x0421,'64')
    # Rejection leaves the currently displayed scene intact.
    records=pack_triangles([tri(0,0,.2,0)]*64)
    command(BEGIN_SCENE,b'\0\0')
    for i in range(0,64,5): command(DRAW_TRIANGLES,b''.join(records[i:i+5]))
    command(DRAW_TRIANGLES,records[0],status=4)
    command(PRESENT,status=3)
    command(ABORT_SCENE)
    scene([tri(100,100,.2,0)]*20,status=6)
    command(GET_STATUS,capture='build/serial_64.rgb565')
    # Invalid attributes poison the staged scene, preventing partial presentation.
    command(BEGIN_SCENE,b'\0\0')
    record=bytearray(pack_triangles([tri(0,0,.2,0)])[0]); struct.pack_into('<I',record,6,0)
    command(DRAW_TRIANGLES,record,status=5); command(PRESENT,status=3)
    # Replacing an active texture is allowed, and a later frame sees new texels.
    replacement=0x5a5a
    command(WRITE_TEXTURE,struct.pack('<BHBH',0,0,1,replacement))
    TEXTURES[0,0]=replacement
    for n in range(8):
        rng=random.Random(831+n)
        triangles=[]
        for i in range(3):
            x,y=rng.uniform(0,600),rng.uniform(0,390)
            points=(Vertex(x,y,.2+rng.random()*.01,0,0),
                    Vertex(x+rng.uniform(15,100),y+2,.2+rng.random()*.01,1,0),
                    Vertex(x+3,y+rng.uniform(15,80),.2+rng.random()*.01,0,1))
            triangles.append(Triangle(points,i))
        scene(triangles,0x1042,f'random{n}')
    scene([Triangle((Vertex(100,50,1,0,0),Vertex(240,55,4/262143,1,0),Vertex(105,190,.5,0,1)),2)],0,'depthrange')
    # Viewport clipping bounds and a zero-area primitive.
    scene([Triangle((Vertex(0,0,.2,0,0),Vertex(55,0,.2,1,0),Vertex(0,45,.2,0,1)),0),
           Triangle((Vertex(665,435,.2,0,0),Vertex(720,435,.2,1,0),Vertex(720,480,.2,1,1)),2),
           Triangle((Vertex(10,10,.2,0,0),)*3,1)],0,'boundaries')
    scene([],0,'clear')
    # Short phase sweep keeps default textures and exercises commit and CDC.
    quick=[]
    qs=1000
    for op,payload in [(HELLO,b''),(BEGIN_SCENE,b'\0\0'),(DRAW_TRIANGLES,b''.join(pack_triangles(cube(.63)))),(PRESENT,b'')]:
        # The visible cube has at most six triangles; split into legal batches.
        chunks=[payload[i:i+250] for i in range(0,len(payload),250)] if op==DRAW_TRIANGLES else [payload]
        for chunk in chunks:
            quick.append(f'0 {encode_packet(op,qs,chunk).hex()} '+('build/serial_cube1.rgb565' if op==PRESENT else '-'))
            qs+=1
    Path('build/serial-quick.commands').write_text('\n'.join(quick)+'\n')
    Path('build/serial.commands').write_text('\n'.join(commands)+'\n')
    print(f'PASS generated {len(commands)} serial fixtures and independent reference images')

if __name__=='__main__': main()

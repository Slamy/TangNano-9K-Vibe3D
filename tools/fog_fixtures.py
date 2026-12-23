#!/usr/bin/env python3
"""Independent pixel references for host fog through the unchanged RTL."""
from pathlib import Path
from atlas import decode,uv
from slug_demo import Slug
from vibe3d import *
from frame_codec import prepare_transfer,transfer_payload
import serial_fixtures as reference


def main():
    out=Path('build/fog');out.mkdir(parents=True,exist_ok=True)
    lines=[];sequence=0;generation=0;base=None
    def command(op,body=b'',capture='-'):
        nonlocal sequence
        lines.append(f'0 {encode_packet(op,sequence,body).hex()} {capture} -1 {generation}')
        sequence+=1
    command(GET_FEATURES)
    slug=Slug(floor_scale=4,fog=Fog())
    for data in atlas_packets(*slug.atlas()): command(WRITE_TEXTURE,data)
    for i,seconds in enumerate((0,3.75,24,7.5)):
        slug.lighting=i!=3
        colors=slug.eye_palette(seconds)
        command(WRITE_TEXTURE,palette_payload(slug.eyes.palette_start,colors))
        reference.ATLAS=decode(*slug.atlas(seconds))
        triangles=slug.triangles(seconds)
        scene=prepare_scene(triangles,slug.background)
        body=transfer_payload(prepare_transfer(scene,base,generation));generation+=1
        capture=str(out/f'scene{i}.rgb565')
        reference.raster(pack_triangles(triangles),scene.background).astype('<u2').tofile(capture)
        command(FRAME_STREAM,body,capture);base=scene
    # Mix textured/solid triangles, Gouraud lighting and keyed rectangles.
    vertices=(Vertex(20,40,.5,0,0,.4),Vertex(300,40,.25,1,0,1),Vertex(20,330,.1,0,1,.6))
    eye_uv=[uv(u,v,0,128,32,32) for u,v in ((0,0),(1,0),(0,1))]
    rect=Triangle(tuple(Vertex(x,y,.2,u,v) for (x,y),(u,v) in zip(((340,40),(620,40),(340,330)),eye_uv)),color_key=True,rectangle=True)
    back=Triangle((Vertex(320,20,.05),Vertex(640,20,.05),Vertex(320,400,.05)),texture=None,color=0x07e0)
    solid=Triangle(tuple(Vertex(v.x+280,v.y+90,v.inv_z,v.u,v.v,v.light) for v in vertices),texture=None,color=0xf800,gouraud=True)
    triangles=[back,*Fog(2,10).apply([Triangle(vertices,gouraud=True),rect,solid])]
    scene=prepare_scene(triangles)
    body=transfer_payload(prepare_transfer(scene,base,generation));generation+=1
    capture=str(out/'materials.rgb565')
    reference.raster(pack_triangles(triangles)).astype('<u2').tofile(capture)
    command(FRAME_STREAM,body,capture)
    command(GET_STATUS)
    (out/'scene.commands').write_text('\n'.join(lines)+'\n')
    print(f'{len(lines)} commands; four slug fog views and mixed fogged materials')


if __name__=='__main__': main()

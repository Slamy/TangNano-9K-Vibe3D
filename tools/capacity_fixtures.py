#!/usr/bin/env python3
"""80 useful triangles, fourth descriptor banks, layout changes and recovery."""
import dataclasses
from pathlib import Path
import random
from terrain_demo import Terrain,BACKGROUND
from vibe3d import *
from frame_codec import *
import serial_fixtures as reference
from atlas import decode


def main():
    out=Path('build/primitive80');out.mkdir(parents=True,exist_ok=True)
    terrain=Terrain(columns=10,vertex_colors=True)
    reference.ATLAS=decode(*terrain.atlas())
    lines=[];generation=0;sequence=0;base=None
    def command(op,body=b'',capture='-',status=0,limit=0,tag='startup'):
        nonlocal sequence
        lines.append(f'{status} {encode_packet(op,sequence,body).hex()} {capture} -1 {generation} {limit} -1 {tag}')
        sequence+=1
    def commit(tris,name=None,limit=0,tag='comparison'):
        nonlocal generation,base
        scene=prepare_scene(tris,BACKGROUND)
        payload=transfer_payload(prepare_transfer(scene,base,generation));generation+=1
        capture='-'
        if name:
            capture=str(out/f'{name}.rgb565')
            reference.raster(pack_triangles(tris),BACKGROUND).astype('<u2').tofile(capture)
        command(FRAME_STREAM,payload,capture,limit=limit,tag=tag);base=scene
    command(HELLO);command(GET_FEATURES)
    for window,seconds in enumerate((0,3,4.4,9)):
        commit(terrain.triangles(seconds-1/60),tag=f'warmup:{window}:{seconds-1/60:.6f}')
        for i in range(3):
            t=seconds+i/60
            commit(terrain.triangles(t),f'window{window}' if i==2 else None,
                   17,f'sample:{window}:{t:.6f}')
    ts=terrain.triangles(0)
    commit(ts[::-1],'reordered')  # Baseline source 79 lies in descriptor bank four.
    for count in (64,65,79,80): commit(ts[:count],f'count{count}')
    valid=transfer_payload(prepare_transfer(base,base,generation))
    p=bytearray(valid);p[1]=81;command(FRAME_STREAM,bytes(p),status=4)
    p=bytearray(valid);p[8]=80;command(FRAME_STREAM,bytes(p),status=2)
    partial=prepare_scene(ts[:65],BACKGROUND)
    masks=bytearray(bins_image(partial));struct.pack_into('<H',masks,8,0x8000)
    packets=tuple(bytes((off//2,len(masks[off:off+254])//2))+masks[off:off+254]
                  for off in range(0,len(masks),254))
    bad=dataclasses.replace(partial,bins=packets)
    command(FRAME_STREAM,transfer_payload(prepare_transfer(bad,base,generation)),status=5)
    # A fully framed >8192-byte stream reaches descriptor validation; it must
    # fail arithmetic checks rather than the old packet-size limit or CRC.
    rng=random.Random(8227)
    bad=dataclasses.replace(base,records=tuple(rng.randbytes(96) for _ in range(80)))
    body=transfer_payload(prepare_transfer(bad,None,generation))
    assert 8192<len(body)<=MAX_FRAME_PAYLOAD
    command(FRAME_STREAM,body,status=5)
    # Recover after rejected streams and test all three legacy bin chunks.
    commit(ts,'recovered')
    scene=prepare_scene(ts,BACKGROUND)
    command(BEGIN_SCENE,struct.pack('<H',BACKGROUND))
    for i in range(0,80,2): command(DRAW_PREPARED,b''.join(scene.records[i:i+2]))
    command(DRAW_PREPARED,scene.records[0],status=4)
    command(ABORT_SCENE)
    command(BEGIN_SCENE,struct.pack('<H',BACKGROUND))
    for i in range(0,80,2): command(DRAW_PREPARED,b''.join(scene.records[i:i+2]))
    for payload in scene.bins: command(WRITE_BINS,payload)
    # Offset 255 still addresses the final 45 words through one legacy packet.
    command(WRITE_BINS,bytes((255,45))+bins_image(scene)[510:])
    generation+=1
    command(PRESENT,capture=str(out/'recovered.rgb565'))
    command(GET_STATUS)
    (out/'scene.commands').write_text('\n'.join(lines)+'\n')
    print(f'{len(lines)} commands; 80-slot terrain, transitions, source 79, long streams and legacy recovery')


if __name__=='__main__': main()

#!/usr/bin/env python3
"""Exercise red-background guard-band seams through UART and scanout."""
from pathlib import Path
from frame_codec import prepare_transfer,transfer_payload
from homogeneous_reference import render_tunnel
from tunnel_demo import Tunnel,prepare_frame
from vibe3d import FRAME_STREAM,GET_FEATURES,encode_packet,pack_triangles


def main():
    out=Path('build/tunnel-seams');out.mkdir(parents=True,exist_ok=True)
    lines=[];generation=0;base=None
    def command(op,body=b'',capture='-'):
        lines.append(f'0 {encode_packet(op,len(lines),body).hex()} {capture} -1 {generation}')
    command(GET_FEATURES)
    for i,(seconds,homogeneous) in enumerate(((1.5,False),(1.5,True),(2.5,False),(2.5,True))):
        model=Tunnel(solid=True,fog=False,homogeneous=homogeneous,background=0xf800)
        triangles=model.triangles(seconds)
        if not any(t.guard_band for t in triangles):raise RuntimeError('fixture needs guard-band triangles')
        scene=prepare_frame(model,seconds).scene
        capture=str(out/f'scene{i}.rgb565')
        render_tunnel(scene,triangles,pack_triangles(triangles),None).tofile(capture)
        payload=transfer_payload(prepare_transfer(scene,base,generation))
        generation+=1;command(FRAME_STREAM,payload,capture);base=scene
    (out/'scene.commands').write_text('\n'.join(lines)+'\n')
    print(f'{len(lines)-1} red-background seam scenes')


if __name__=='__main__':main()

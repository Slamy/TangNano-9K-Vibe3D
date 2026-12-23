#!/usr/bin/env python3
"""CPU and exact UART request sizes for an unchanged slug orbit; no board needed."""
import argparse
import statistics
from slug_demo import Slug, prepare_frame
from vibe3d import *
from frame_codec import transfer_payload

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--frames',type=int,default=1800);p.add_argument('--fps',type=float,default=60)
    args=p.parse_args()
    if args.frames<2 or args.fps<=0: p.error('need at least two frames and positive fps')
    slug=Slug();base=None;stream=[];legacy=[];prepare=[]
    for i in range(args.frames):
        frame=prepare_frame(slug,i/args.fps,44,.65,base,i&65535);s=frame.scene
        stream.append(1+len(encode_packet(FRAME_STREAM,i&65535,transfer_payload(frame.transfer))))
        requests=[(BEGIN_SCENE,struct.pack('<H',s.background))]
        requests.extend((DRAW_PREPARED,b''.join(s.records[j:j+2])) for j in range(0,len(s.records),2))
        requests.extend((WRITE_BINS,b) for b in s.bins);requests.append((PRESENT,b''))
        legacy.append(sum(1+len(encode_packet(op,0,b)) for op,b in requests))
        prepare.append(frame.prepare_ms);base=s
    def summary(xs):
        return f'mean {statistics.mean(xs):.2f}, p95 {sorted(xs)[int(.95*(len(xs)-1))]:.2f}, max {max(xs):.2f}'
    print(f'{args.frames} frames at {args.fps:g} FPS; full width {RENDER_WIDTH}, body LOD 44, Gouraud, wrapped grass')
    print('Stream request bytes:',summary(stream))
    print('Legacy request bytes:',summary(legacy))
    print('Stream request wire ms:',summary([b*10000/BAUD for b in stream]))
    print('Preparation + patch ms:',summary(prepare))
    print('Wire sizes include COBS, CRC and delimiters; timings exclude USB, ACK and FPGA validation/VBlank.')

if __name__=='__main__': main()

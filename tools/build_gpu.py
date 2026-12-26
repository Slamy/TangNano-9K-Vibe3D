#!/usr/bin/env python3
"""Build a selected GPU preset in its own Gowin project directory."""
import argparse
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--gpu-config',choices=('80','106'),required=True)
    p.add_argument('--render-width',choices=('256','640'),default='640')
    p.add_argument('--place-option',choices=('0','1','2','3'),default='1')
    p.add_argument('--route-option',choices=('0','1'),default='1')
    args=p.parse_args()
    project=ROOT/'build'/f'gpu-{args.gpu_config}'/f'width-{args.render_width}'/'project'
    project.mkdir(parents=True,exist_ok=True)
    for name in ('rtl','scripts','constraints','assets','tools'):
        shutil.copytree(ROOT/name,project/name,dirs_exist_ok=True)
    tcl=project/'scripts/build.tcl'
    tcl.write_text(tcl.read_text().replace('set_option -place_option 1',f'set_option -place_option {args.place_option}').replace('set_option -route_option 1',f'set_option -route_option {args.route_option}'))
    header=project/'rtl/render_config.svh'
    if args.gpu_config=='106':
        header.write_text('`define VIBE3D_GPU_106\n'+header.read_text())
    # The source contains absolute paths for ROM initialization. Point this
    # isolated build at its own copied assets instead of the workspace assets.
    for path in (project/'rtl').glob('*.sv'):
        text=path.read_text()
        new=re.sub(r'(?<=")/[^"]*/assets/',lambda _: str(project/'assets')+'/',text)
        if new!=text: path.write_text(new)
    env=os.environ.copy();env['RENDER_WIDTH']=args.render_width
    subprocess.run(['bash','tools/gowin.sh'],cwd=project,env=env,check=True)
    subprocess.run([sys.executable,str(ROOT/'tools/check_timing.py'),str(project/'impl/pnr/vibe3d.tr')],check=True)
    verified=project.parent/'validated'
    verified.mkdir(parents=True,exist_ok=True)
    for name in ('vibe3d.fs','vibe3d.tr','vibe3d.rpt.txt'):
        temporary=verified/(name+'.tmp')
        shutil.copyfile(project/'impl/pnr'/name,temporary)
        os.replace(temporary,verified/name)
    print(f'GPU {args.gpu_config}, width {args.render_width}: {verified / "vibe3d.fs"}',flush=True)

if __name__=='__main__': main()

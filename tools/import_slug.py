#!/usr/bin/env python3
"""Convert the user's PS1Slug art into portable showcase assets (source is read-only)."""
import argparse
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np
from PIL import Image


def simplify(mesh, target):
    """Quadric edge collapse, retaining corner UVs and blended skin weights."""
    p = np.array(mesh['positions']); w = np.array(mesh['weights'])
    faces = np.array(mesh['faces']); uv = np.array(mesh['uv'])
    # Accumulate original surface quadrics; boundary planes protect the open
    # underside. Lock extrema so coarse LODs keep the tail, width and height.
    fixed=set(int(np.argmin(p[:,i])) for i in range(3))|set(int(np.argmax(p[:,i])) for i in range(3))
    q = np.zeros((len(p),4,4)); edge_faces={}
    for face in faces:
        a,b,c=p[face]; normal=np.cross(b-a,c-a); normal/=np.linalg.norm(normal)
        plane=np.r_[normal,-normal@a]
        for i in face: q[i]+=np.outer(plane,plane)
        for i in range(3): edge_faces.setdefault(tuple(sorted((int(face[i]),int(face[(i+1)%3])))),[]).append(normal)
    for (a,b),normals in edge_faces.items():
        if len(normals)==1:
            normal=np.cross(p[b]-p[a],normals[0]); normal/=np.linalg.norm(normal)
            plane=np.r_[normal,-normal@p[a]]
            for i in (a,b): q[i]+=10*np.outer(plane,plane)
    while len(faces) > target:
        candidates=[]
        edges={tuple(sorted((int(f[i]),int(f[(i+1)%3])))) for f in faces for i in range(3)}
        for a,b in edges:
            if a in fixed and b in fixed: continue
            neighbors_a=set(faces[np.any(faces==a,axis=1)].flat)-{a,b}
            neighbors_b=set(faces[np.any(faces==b,axis=1)].flat)-{a,b}
            opposites=set(faces[np.any(faces==a,axis=1)&np.any(faces==b,axis=1)].flat)-{a,b}
            if neighbors_a&neighbors_b!=opposites: continue
            matrix=q[a]+q[b]
            positions=[p[a],p[b],(p[a]+p[b])/2]
            try: positions.append(np.linalg.solve(matrix[:3,:3],-matrix[:3,3]))
            except np.linalg.LinAlgError: pass
            if a in fixed: positions=[p[a]]
            if b in fixed: positions=[p[b]]
            for pos in positions:
                # Preserve the detailed head and avoid spurious long skinny faces.
                cost=float(np.r_[pos,1]@matrix@np.r_[pos,1])
                candidates.append((cost*(4 if max(p[a,0],p[b,0])>-1 else 1),a,b,pos))
        found=False
        for _,a,b,pos in sorted(candidates,key=lambda x:x[0]):
            newfaces=faces.copy(); newfaces[newfaces==b]=a
            keep=np.array([len(set(f))==3 for f in newfaces])
            if keep.sum()<target: continue
            newp=p.copy(); newp[a]=pos
            oldnorm=np.cross(p[faces[:,1]]-p[faces[:,0]],p[faces[:,2]]-p[faces[:,0]])
            newnorm=np.cross(newp[newfaces[:,1]]-newp[newfaces[:,0]],newp[newfaces[:,2]]-newp[newfaces[:,0]])
            if np.any((np.sum(oldnorm*newnorm,axis=1)<=1e-10)&keep): continue
            q[a]+=q[b]
            if b in fixed: fixed.remove(b); fixed.add(a)
            p=newp; w[a]=(w[a]+w[b])/2
            faces=newfaces[keep]; uv=uv[keep]; found=True; break
        if not found: raise ValueError(f'Cannot simplify to {target} faces')
    used=np.unique(faces); remap={int(old):new for new,old in enumerate(used)}
    return dict(positions=p[used].tolist(),weights=w[used].tolist(),
                faces=[[remap[int(i)] for i in f] for f in faces],uv=uv.tolist())


def ply(path):
    lines=path.read_text().splitlines(); end=lines.index('end_header')
    nv=int(next(x for x in lines if x.startswith('element vertex ')).split()[-1])
    nf=int(next(x for x in lines if x.startswith('element face ')).split()[-1])
    return dict(positions=[[float(v) for v in x.split()[:3]] for x in lines[end+1:end+1+nv]],
                faces=[[int(v) for v in x.split()[1:]] for x in lines[end+1+nv:end+1+nv+nf]])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path); parser.add_argument('--output',type=Path,default=Path('assets/slug'))
    args=parser.parse_args(); source=args.source; out=args.output; out.mkdir(parents=True,exist_ok=True)
    dae=source/'meshes/ps1slug_onlyModel.dae'; root=ET.parse(dae).getroot()
    ns={'c':root.tag.split('}')[0][1:]}
    def sources(element):
        result={}
        for s in element.findall('c:source',ns):
            array=s.find('c:float_array',ns)
            if array is not None:
                stride=int(s.find('c:technique_common/c:accessor',ns).get('stride'))
                result[s.get('id')]=np.array([float(v) for v in array.text.split()]).reshape(-1,stride)
        return result
    geo=root.find(".//c:geometry[@id='Icosphere_SlugBody-mesh']/c:mesh",ns); arrays=sources(geo)
    tris=geo.find('c:triangles',ns); stride=max(int(x.get('offset')) for x in tris.findall('c:input',ns))+1
    corners=np.array([int(v) for v in tris.find('c:p',ns).text.split()]).reshape(-1,3,stride)
    inputs={x.get('semantic'):(int(x.get('offset')),x.get('source')[1:]) for x in tris.findall('c:input',ns)}
    vertices=geo.find('c:vertices/c:input',ns).get('source')[1:]
    positions=arrays[vertices]; faces=corners[:,:,inputs['VERTEX'][0]]
    uv=arrays[inputs['TEXCOORD'][1]][corners[:,:,inputs['TEXCOORD'][0]]].copy(); uv[:,:,1]=1-uv[:,:,1]
    normals=arrays[inputs['NORMAL'][1]][corners[:,:,inputs['NORMAL'][0]]]
    skin=root.find(".//c:controller[@id='Armature_SlugBody-skin']/c:skin",ns); sa=sources(skin)
    vw=skin.find('c:vertex_weights',ns); values=np.array([int(v) for v in vw.find('c:v',ns).text.split()]).reshape(-1,2)
    counts=[int(v) for v in vw.find('c:vcount',ns).text.split()]; weights=np.zeros((len(positions),3)); cursor=0
    wa=sa['Armature_SlugBody-skin-weights'][:,0]
    for i,count in enumerate(counts):
        for joint,index in values[cursor:cursor+count]: weights[i,joint]=wa[index]
        cursor+=count
    names=skin.find('c:source/c:Name_array',ns).text.split()
    local=[]
    for name in names:
        node=root.find(f".//c:library_visual_scenes//c:node[@sid='{name}']",ns)
        if node is None: node=root.find(f".//c:library_visual_scenes//c:node[@name='{name}']",ns)
        local.append(np.array([float(v) for v in node.find('c:matrix',ns).text.split()]).reshape(4,4).tolist())
    body=dict(positions=positions.tolist(),faces=faces.tolist(),uv=uv.tolist(),weights=weights.tolist())
    result={'body':{str(n):simplify(body,n) if n<44 else body for n in (44,32,24,20,16,12)},
            'joints':names,'local':local,'inverse_bind':sa['Armature_SlugBody-skin-bind_poses'].reshape(3,4,4).tolist(),
            'stalk':ply(source/'meshes/slugUpTentacle.ply'),'pupil':ply(source/'meshes/slugPupil.ply')}
    (out/'model.json').write_text(json.dumps(result,separators=(',',':'))+'\n')
    original=Image.open(source/'textures/texture_leopardslug_8bpp.png').convert('RGB').resize((64,64),Image.Resampling.LANCZOS)
    image=np.array(original,dtype=float); lighting=np.ones((64,64))*.8
    light=np.array([.2,-.4,1.]); light/=np.linalg.norm(light)
    for faceuv,facenormal in zip(uv,normals):
        a,b,c=faceuv*64
        matrix=np.column_stack((b-a,c-a))
        if abs(np.linalg.det(matrix))<1e-9: continue
        for y in range(max(0,int(min(a[1],b[1],c[1]))),min(64,int(max(a[1],b[1],c[1]))+1)):
            for x in range(max(0,int(min(a[0],b[0],c[0]))),min(64,int(max(a[0],b[0],c[0]))+1)):
                t,s=np.linalg.solve(matrix,np.array([x+.5,y+.5])-a)
                if min(t,s,1-t-s)>=-.02:
                    normal=(1-t-s)*facenormal[0]+t*facenormal[1]+s*facenormal[2]
                    lighting[y,x]=.58+.42*max(0,normal@light)
    Image.fromarray(np.uint8(np.clip(image*lighting[:,:,None],0,255))).save(out/'body.png')
    eye=Image.open(source/'textures/billboard_eye_4bpp.png'); mask=np.array(eye)==0
    rgba=np.array(eye.convert('RGBA')); rgba[mask]=0
    Image.fromarray(rgba).resize((64,64),Image.Resampling.NEAREST).save(out/'eye.png')
    palette=np.tile(np.repeat(np.arange(16,dtype=np.uint8)*17,4)[None,:,None],(64,1,3))
    # Upper half: near-black keyed pupil disk, inscribed in the two-face
    # diamond. Lower half: opaque grayscale swatches for stalks/full pupils.
    yy,xx=np.mgrid[:32,:64]
    disk=((xx+.5-32)/64)**2+((yy+.5-16)/32)**2<=.125
    palette[:32]=0; palette[:32,:,2][disk]=8
    Image.fromarray(palette).save(out/'palette.png')
    files=['meshes/ps1slug_onlyModel.dae','meshes/slugUpTentacle.ply','meshes/slugPupil.ply',
           'textures/texture_leopardslug_8bpp.png','textures/billboard_eye_4bpp.png']
    (out/'SOURCE.md').write_text('# PS1Slug showcase assets\n\nConverted from the user’s PS1Slug project. Original artwork remains the property of its author.\n'
        'Body: 44/32/24/20/16/12 triangle LODs, original skin weights and corner UVs; static diffuse lighting baked into the 64×64 texture. '
        'Eye: original palette index zero made transparent, scaled to 64×64. Stalk and pupil: original PLY meshes; runtime reduces radial segments for medium LODs. For LODs 20 and below, stalks use two-triangle ribbons and each pupil uses a six-sided, four-triangle raised ridge. All stalks and pupils use solid materials; stalk lighting is calculated on the host and pupils are opaque black. '
        'Palette: legacy grayscale/pupil-mask data is retained in the converted asset; the runtime uses this texture slot only for its generated grass region. No game code, audio or disc image included.\n\nRebuild: `make slug-assets PS1SLUG_SOURCE=/path/to/PS1Slug`\n\nSource SHA-256:\n\n'+''.join(f'- `{name}`: `{hashlib.sha256((source/name).read_bytes()).hexdigest()}`\n' for name in files))
    print(f'Converted slug assets to {out}')

if __name__=='__main__': main()

"""Host-side atlas packing. Hardware stores only indices and one RGB565 palette."""
from pathlib import Path
import numpy as np
from PIL import Image

WIDTH, HEIGHT = 128, 160

def rgb565(image):
    p=np.asarray(image.convert('RGB'),dtype=np.uint16)
    return ((p[:,:,0]>>3)<<11)|((p[:,:,1]>>2)<<5)|(p[:,:,2]>>3)

def encode(colors):
    colors=np.asarray(colors,dtype=np.uint16)
    if colors.shape!=(HEIGHT,WIDTH): raise ValueError('atlas must be 128x160')
    palette,indices=np.unique(colors,return_inverse=True)
    if len(palette)>256: raise ValueError(f'atlas needs {len(palette)} colours; maximum is 256')
    return indices.astype(np.uint8).tobytes(),np.pad(palette,(0,256-len(palette))).astype('<u2').tobytes()

def decode(indices,palette):
    return np.frombuffer(palette,dtype='<u2')[np.frombuffer(indices,dtype=np.uint8)].reshape(HEIGHT,WIDTH)

def uv(u,v,x=0,y=0,width=64,height=64):
    # Endpoints lie inside the tile, including at the reciprocal ROM's small
    # approximation error. There is no filtering or runtime subtexture state.
    return ((x+.5+u*(width-1))/WIDTH,(y+.5+v*(height-1))/HEIGHT)

def diagnostic_uv(u,v,tile=0):
    return uv(u,v,(tile%2)*64,(tile//2)*64)

def slug_atlas(source,out):
    source,out=Path(source),Path(out)
    skin=Image.open(source/'texture_leopardslug_8bpp.png')
    if skin.size!=(128,128): raise ValueError('expected original 128x128 slug skin')
    eye=Image.open(source/'billboard_eye_4bpp.png')
    if eye.size!=(32,32) or eye.mode!='P': raise ValueError('expected indexed 32x32 eye')
    colors=np.zeros((HEIGHT,WIDTH),dtype=np.uint16)
    colors[:128]=rgb565(skin)
    eyes=rgb565(eye); eyes[np.asarray(eye)==0]=0
    colors[128:160,:32]=eyes
    noise=np.random.default_rng(9182).integers(0,8,size=(16,64))
    grass=np.array([((r>>3)<<11)|((g>>2)<<5)|(b>>3) for r,g,b in
                    ((35+4*i,91+5*i,22+3*i) for i in range(8))],dtype=np.uint16)
    colors[128:144,32:96]=grass[noise]
    # Extend the grass edges into the otherwise unused strip for safe sampling.
    colors[144:160,32:96]=colors[143:144,32:96]
    indices,palette=encode(colors)
    (out/'atlas.bin').write_bytes(indices); (out/'palette.bin').write_bytes(palette)
    preview=Image.fromarray(np.frombuffer(indices,dtype=np.uint8).reshape(HEIGHT,WIDTH),'P')
    p=np.frombuffer(palette,dtype='<u2').astype(np.uint32)
    preview.putpalette(np.column_stack((((p>>11)*255//31),(((p>>5)&63)*255//63),((p&31)*255//31))).astype(np.uint8).ravel().tolist())
    preview.save(out/'atlas.png')
    skin.save(out/'body.png')  # Original indices, palette and full spatial detail.
    rgba=np.array(eye.convert('RGBA')); rgba[np.asarray(eye)==0]=0
    Image.fromarray(rgba).save(out/'eye.png')
    print(f'Atlas: {WIDTH}x{HEIGHT}, {len(np.unique(colors))} RGB565 colours, {len(indices)+len(palette)} bytes')


def image_atlas(path):
    """Convert a complete atlas image on the host; nearest palette quantization."""
    image=Image.open(path).convert('RGB').resize((WIDTH,HEIGHT),Image.Resampling.NEAREST)
    colors=rgb565(image)
    if len(np.unique(colors))>256:
        image=image.quantize(colors=256,dither=Image.Dither.NONE)
        colors=rgb565(image)
    return encode(colors)

#!/usr/bin/env python3
"""Black fog uses existing material/light fields without changing coverage."""
from pathlib import Path
import math
import sys
import unittest
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from vibe3d import Fog,Vertex,Triangle,prepare_scene,pack_triangles,FEATURE_GOURAUD
from slug_demo import Slug,prepare_frame
from slug_fixtures import budget_bound
import serial_fixtures as reference


class FogTests(unittest.TestCase):
    def test_range_and_visibility(self):
        fog=Fog(2,10)
        for depth,expected in ((1,1),(2,1),(4,.375),(10,0),(20,0)):
            self.assertAlmostEqual(fog.visibility(1/depth),expected)
        for near,far in ((0,10),(-1,10),(10,10),(20,10),(1,float('inf')),(float('nan'),10),(1e-320,10)):
            with self.assertRaises(ValueError): Fog(near,far)
        for q in (0,-1,float('nan'),float('inf')):
            with self.assertRaises(ValueError): fog.visibility(q)

    def test_multiplies_existing_flat_and_vertex_lighting(self):
        vertices=(Vertex(10,10,.5,0,0,.25),Vertex(100,10,.25,1,0,.5),Vertex(10,100,.1,0,1,1))
        fog=Fog(2,10)
        for texture in (None,0):
            for gouraud in (False,True):
                original=Triangle(vertices,texture,True,color=0x7bef,light=.6,gouraud=gouraud,cache_key='face')
                result=fog.apply([original])[0]
                self.assertEqual(len(fog.apply([original])),1)
                self.assertTrue(result.gouraud)
                self.assertEqual((result.texture,result.color,result.color_key,result.light,result.cache_key),
                                 (texture,0x7bef,True,.6,'face'))
                expected=(.25,.1875,0) if gouraud else (1,.375,0)
                np.testing.assert_allclose([v.light for v in result.vertices],expected)
                self.assertEqual([(v.x,v.y,v.inv_z,v.u,v.v) for v in vertices],
                                 [(v.x,v.y,v.inv_z,v.u,v.v) for v in result.vertices])
                self.assertTrue(prepare_scene([original],fog=fog).features&FEATURE_GOURAUD)

    def test_rectangles_and_fully_clear_faces_keep_fast_path(self):
        vertices=(Vertex(10,10,.2),Vertex(100,10,.2,1,0),Vertex(10,100,.2,0,1))
        rectangle=Triangle(vertices,color_key=True,rectangle=True,light=.75)
        result=Fog(2,10).apply([rectangle])[0]
        self.assertTrue(result.rectangle);self.assertFalse(result.gouraud)
        self.assertAlmostEqual(result.light,.1875)
        self.assertIs(Fog(10,20).apply([rectangle])[0],rectangle)
        black=Triangle(vertices,texture=None,color=0)
        self.assertIs(Fog(2,10).apply([black])[0],black)
        self.assertEqual(len(prepare_scene([result]).records),1)

    def test_black_fog_preserves_opacity_and_depth(self):
        old=reference.ATLAS
        try:
            reference.ATLAS=np.full((160,128),0xffff,dtype=np.uint16)
            reference.ATLAS[:,::2]=0
            vertices=(Vertex(20,20,.2,0,0),Vertex(150,20,.2,1,0),Vertex(20,150,.2,0,1))
            front=Triangle(vertices,color_key=True)
            back=Triangle(tuple(Vertex(v.x,v.y,.1) for v in vertices),texture=None,color=0xf800)
            clear=reference.raster(pack_triangles([back,front]))
            fogged=reference.raster(pack_triangles([back,*Fog(1,2).apply([front])]))
            # White opaque texels become black while the red farther surface
            # remains visible through the original colour-keyed holes.
            self.assertGreater(np.count_nonzero(clear==0xffff),100)
            self.assertTrue(np.all(fogged[clear==0xffff]==0))
            self.assertTrue(np.all(fogged[clear==0xf800]==0xf800))
        finally: reference.ATLAS=old

    def test_slug_uses_same_geometry_atlas_and_black_background(self):
        original=Slug(floor_scale=4);fogged=Slug(floor_scale=4,fog=Fog())
        self.assertEqual(original.atlas(),fogged.atlas())
        for seconds in (0,1.068,3.75,7.5,20.1287,24):
            a,b=original.triangles(seconds),fogged.triangles(seconds)
            self.assertEqual(len(a),len(b));self.assertLessEqual(len(b),64)
            for x,y in zip(a,b):
                self.assertEqual((x.cache_key,x.texture,x.color,x.color_key,x.rectangle,x.wrap),
                                 (y.cache_key,y.texture,y.color,y.color_key,y.rectangle,y.wrap))
                self.assertEqual([(v.x,v.y,v.inv_z,v.u,v.v) for v in x.vertices],
                                 [(v.x,v.y,v.inv_z,v.u,v.v) for v in y.vertices])
            frame=prepare_frame(fogged,seconds,44,.6)
            self.assertEqual(frame.scene.background,0)
            self.assertEqual(budget_bound(pack_triangles(a)),budget_bound(pack_triangles(b)))


if __name__=='__main__': unittest.main()

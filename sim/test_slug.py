#!/usr/bin/env python3
"""Asset, skinning, animation and workload checks for the portable slug demo."""
from pathlib import Path
import sys
import math
import unittest
import numpy as np
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from slug_demo import Slug,blink
from slug_fixtures import budget_bound
from vibe3d import RENDER_WIDTH, pack_triangles

class SlugTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.slug=Slug()

    def test_imported_skin_and_lods(self):
        bounds=np.array(self.slug.model['body']['44']['positions'])
        for lod,mesh in self.slug.model['body'].items():
            points=np.array(mesh['positions']); weights=np.array(mesh['weights'])
            self.assertEqual(len(mesh['faces']),int(lod))
            np.testing.assert_allclose(weights.sum(axis=1),1,atol=2e-6)
            self.assertTrue(np.all(weights>=0))
            np.testing.assert_allclose(self.slug.body_positions(0,int(lod)),points,atol=5e-6)
            np.testing.assert_allclose(points.min(axis=0),bounds.min(axis=0),atol=1e-6)
            np.testing.assert_allclose(points.max(axis=0),bounds.max(axis=0),atol=1e-6)
        self.assertGreater(np.max(np.abs(self.slug.body_positions(1,12)-self.slug.body_positions(0,12))),.05)

    def test_body_detail_is_independent(self):
        coarse=self.slug.triangles(0,lod=12)
        detailed=self.slug.triangles(0,lod=44)
        self.assertGreater(sum(t.texture==0 for t in detailed),sum(t.texture==0 for t in coarse))
        self.assertEqual([t for t in coarse if t.texture!=0],[t for t in detailed if t.texture!=0])

    def test_level_orbit(self):
        # World +Z remains the vertical reference throughout the orbit.
        self.assertEqual(self.slug.roll,0)
        self.assertGreater(self.slug.elevation,0)
        self.assertNotEqual(self.slug.triangles(0),self.slug.triangles(7.5))
        points=self.slug.body_positions(0,44)
        self.assertGreaterEqual(points[:,2].min(),0)
        self.assertLess(points[:,2].min(),.02)

    def test_persistent_textures(self):
        textures=self.slug.textures()
        self.assertEqual([len(t) for t in textures],[8192]*3)
        eye=np.frombuffer(textures[1],dtype='<u2').reshape(64,64)
        alpha=np.array(Image.open(self.slug.assets/'eye.png'))[:,:,3]
        np.testing.assert_array_equal(eye==0,alpha==0)
        palette=np.frombuffer(textures[2],dtype='<u2').reshape(64,64)
        self.assertGreater(np.ptp(palette[32:48]),0)  # grass remains textured

    def test_pupils_face_head_and_cull_back_faces(self):
        for appendage_lod,front_count in ((20,8),(32,8),(44,16)):
            slug=Slug(); slug.appendage_lod=appendage_lod
            counts=[]
            for azimuth in (0,math.pi):
                slug.azimuth=azimuth
                # Body detail is independent; keep the original appendages
                # below descriptor capacity while testing their winding.
                triangles=slug.triangles(0,lod=12)
                pupils=[t for t in triangles if t.texture is None and t.color==0]
                counts.append(len(pupils))
                for tri in pupils:
                    a,b,c=tri.vertices
                    self.assertLess((b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x),0)
            self.assertEqual(counts,[front_count,0])

    def test_stalks_are_solid_single_quads(self):
        import serial_fixtures as reference
        original_textures=reference.TEXTURES
        textures=np.array([np.frombuffer(t,dtype='<u2') for t in self.slug.textures()])
        reference.TEXTURES=textures
        try:
            for seconds in (0,1,8,15,19.9):
                triangles=self.slug.triangles(seconds)
                records=pack_triangles(triangles)
                stalks=[(tri,record) for tri,record in zip(triangles,records)
                        if tri.texture is None and tri.color==0xffff]
                self.assertEqual(len(stalks),4)  # two faces per stalk, not duplicates
                faces={tuple(sorted((round(v.x,8),round(v.y,8),round(v.inv_z,12))
                                    for v in tri.vertices)) for tri,_ in stalks}
                self.assertEqual(len(faces),4)
                image=reference.raster([record for _,record in stalks],0x1083)
                pixels=image[image!=0x1083]
                self.assertGreater(len(pixels),0)
                red=pixels>>11; green=(pixels>>5)&63; blue=pixels&31
                self.assertTrue(np.all(red==blue))
                self.assertTrue(np.all((green>=red*2)&(green<=red*2+2)))
                self.assertTrue(all(not tri.color_key and 0<tri.light<=1 for tri,_ in stalks))
                self.assertTrue(all(v.u==0 and v.v==0 for tri,_ in stalks for v in tri.vertices))
        finally: reference.TEXTURES=original_textures

    def test_solid_pupils_remain_black_through_blink(self):
        import serial_fixtures as reference
        original_textures=reference.TEXTURES
        reference.TEXTURES=np.array([np.frombuffer(t,dtype='<u2') for t in self.slug.textures()])
        slug=Slug()
        try:
            for seconds in (0,4.2,4.34):
                slug.azimuth=-seconds*2*math.pi/30  # keep a frontal view during blink
                triangles=slug.triangles(seconds)
                records=pack_triangles(triangles)
                pupils=[record for tri,record in zip(triangles,records) if tri.texture is None and tri.color==0]
                image=reference.raster(pupils,0x1083)
                pixels=image[image!=0x1083]
                self.assertGreater(len(pixels),0)
                self.assertTrue(np.all(pixels==0))
        finally: reference.TEXTURES=original_textures

    def test_animation_and_budget(self):
        peak=0; supported_peak=0
        for i in range(720):
            triangles=self.slug.triangles(i/20)
            self.assertLessEqual(len(triangles),64)
            self.assertGreater(sum(t.texture==0 for t in triangles),12)
            eyes=[t for t in triangles if t.rectangle]
            self.assertEqual(len(eyes),2)
            self.assertTrue(all(t.color_key and t.texture==1 for t in eyes))
            pupils=[t for t in triangles if t.texture is None and t.color==0]
            self.assertLessEqual(len(pupils),8)
            self.assertTrue(all(not t.color_key for t in pupils))
            # The raised ridge has different camera depths within each pupil.
            if pupils:
                self.assertTrue(any(np.ptp([v.inv_z for v in t.vertices])>1e-6 for t in pupils))
                self.assertTrue(all(v.u==0 and v.v==0 for t in pupils for v in t.vertices))
            peak=max(peak,budget_bound(pack_triangles(triangles)))
            supported=self.slug.triangles(i/20,scale=.30)
            supported_peak=max(supported_peak,budget_bound(pack_triangles(supported)))
        self.assertLess(peak,1800)
        self.assertLess(supported_peak,1800)
        self.assertEqual(blink(0),1)
        self.assertEqual(blink(4.2),.125)
        self.assertEqual(blink(5),1)
        print(f'PASS {RENDER_WIDTH}-wide supported profile {supported_peak}/1800; default-scale profile {peak}/1800 across 720 poses')

if __name__=='__main__': unittest.main()

import unittest
import tempfile
from pathlib import Path
import numpy as np
from PIL import Image
import look_check as lc

class CheckLook(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.ref=self.root/'ref.png'
        self.new=self.root/'new.png'
        a=np.zeros((48,100,3),np.uint8)
        a[:,:50]=[55,25,4]
        a[:,50:]=[248,220,176]
        Image.fromarray(a).save(self.ref)
        Image.fromarray((a*.48+85).astype(np.uint8)).save(self.new)

    def test_user_words(self):
        cases={'looks very foggy and hazy':'haze','the light shape looks strange':'light','the light strip on the render is broken':'light',
               'the left door color does not match the right door color':'pair',
               'velvet looks like plastic':'scene','unify LUT across the entire multi-camera suite':'suite'}
        for phrase,want in cases.items():
            self.assertIn(want,lc.route(phrase)['checks'])
    def test_multi(self):
        self.assertEqual(lc.route('hazy contrast, light attenuation too fast, and light leak')['checks'],['haze','light','scene'])
    def test_unknown(self):
        self.assertTrue(lc.route('please take a look')['needs_context'])
    def test_haze(self):
        r=lc.haze(self.new,self.ref,self.ref)
        self.assertEqual(r['signals']['current']['flags'],['dark_lift','lost_range','lost_sat_pp'])
        self.assertFalse(r['signals']['native']['flags'])
    def test_no_ref(self):
        self.assertIn('missing comparable reference',lc.haze(self.ref)['review'])
    def test_aspect(self):
        with self.assertRaises(ValueError):lc.comparable(np.zeros((10,10)),np.zeros((10,5)))
    def test_stale(self):
        with self.assertRaises(ValueError):lc.pinned(self.root,dict(file=self.ref.name,sha256=lc.sha(self.new)))
    def test_id_set(self):
        for ids in (['R'],['L','L'],['R','L','N']):
            with self.assertRaises(ValueError):lc.require_ids(['L','R'],ids)
    def test_duplicate_json(self):
        f=self.root/'dup.json'
        f.write_text('{"L":1,"L":2}')
        with self.assertRaises(ValueError):lc.read_json(f)
    def test_nearest(self):
        tri=np.array([[[-1.,-1.,4],[1,-1,4],[0,1.,4]]])
        coll=np.concatenate([tri,tri*.5])
        self.assertEqual(lc.closest(coll,np.zeros(3),np.array([0.,0.,1.]),0,12),2.)
        self.assertEqual(lc.closest(coll,np.zeros(3),np.array([0.,0.,1.]),3,12),4.)
        self.assertTrue(np.isinf(lc.closest(coll,np.zeros(3),np.array([1.,0.,0.]),0,12)))
    def test_reserved_ref(self):
        with self.assertRaises(ValueError):
            lc.light(dict(purpose='profiles',required_profiles=['a'],profiles={'a':{'expected':['ref']}}),self.root)
    def test_uniform_beam(self):
        Image.new('RGB',(100,48),'white').save(self.new)
        with self.assertRaises(ValueError):lc.beam(self.new,[self.ref],[50,2,36,30,0,10])
    def test_invalid_extent(self):
        with self.assertRaises(ValueError):lc.beam(self.new,[self.ref],[50,2,36,1e14,0,10])


    def test_walk_route(self):
        self.assertIn('walk',lc.route('tyndall and walkthrough')['checks'])
        self.assertIn('links',lc.route('model swap')['checks'])
    def test_walk_box(self):
        a=np.array([0.,0.,0.]);b=np.array([10.,0.,0.])
        lo=np.array([3.,-1.,-1.]);hi=lo+2.
        self.assertTrue(lc.intersects_box(a,b,lo,hi))
        self.assertTrue(lc.intersects_box(b,a,lo,hi))
        self.assertFalse(lc.intersects_box(a,b,lo+4,hi+4))
    def test_embedded_gap(self):
        by={'TexBitmap':{'x':'  bitmap=a;'}}
        self.assertEqual(lc.bitmap_links(by,self.root)['status'],'blocked')
        by['RawBitmapBuffer']={'a':'  pixels=ListIntHex("bad");'}
        self.assertEqual(lc.bitmap_links(by,self.root)['status'],'blocked')
    def test_bitmap_file(self):
        by={'TexBitmap':{'x':'  bitmap=a;'},'BitmapBuffer':{'a':'  file="ref.png";'}}
        self.assertEqual(lc.bitmap_links(by,self.root)['status'],'technical_pass')
        self.ref.unlink()
        self.assertEqual(lc.bitmap_links(by,self.root)['status'],'blocked')
    def test_ring_first_surface(self):
        spec=dict(axes=[0,2,1],center_mm=[0,0,0],half_depth_mm=3,sign=-1,steps=8,
                  clear_mm=[0],rim_mm=[1],clear_material='glass',rim_material='trim')
        front=np.array([[[-5,1,-5],[5,1,-5],[0,1,5]]],float)
        back=front-[0,1,0]
        self.assertEqual(lc.annulus([('glass',back),('trim',front)],spec)['misses'],1)
        self.assertEqual(lc.annulus([],spec)['misses'],9)
        with self.assertRaises(ValueError):lc.annulus([],dict(spec,steps=0))

import unittest
from scene_coverage import *
class Coverage(unittest.TestCase):
    def setUp(self):
        self.spec=dict(id='wall',axes=[0,2,1],u=[.01,9.99],v=[.01,9.99],depth=[-.02,.02],grid=[101,101],opaque=['paint'])
        self.role=dict(role='conductor',min_metal=.9,reflect=True,rough=[.1,.32],detail='plain')
        self.cup=dict(metal=.94,raw_parameter=.17,roughness_indicator=.17,reflect_active=True,bump='absent',bump_amount=0)
    @staticmethod
    def slab(x,y):
        a,b,c,d=[x,0,0],[y,0,0],[y,0,10],[x,0,10]
        return np.array([[a,b,c],[a,c,d]],float)
    def test_full_seam(self):
        self.assertEqual(strip([('paint',self.slab(0,5)),('paint',self.slab(5,10))],self.spec)['misses'],0)
    def test_half_mm_hole(self):
        self.assertGreater(strip([('paint',self.slab(0,4.75)),('paint',self.slab(5.25,10))],self.spec)['misses'],0)
    def test_glass_does_not_hide_hole(self):
        self.assertEqual(strip([('glass',self.slab(0,10))],self.spec)['misses'],10201)
    def test_stage_wall_wrong_depth(self):
        self.assertEqual(strip([('paint',self.slab(0,10)+[0,1,0])],self.spec)['misses'],10201)
    def test_role(self):
        self.assertFalse(verify_role('cup',self.cup,self.role))
        for values in [dict(metal=0),dict(reflect_active=False),dict(roughness_indicator=.8)]:
            self.assertTrue(verify_role('cup',dict(self.cup,**values),self.role))
    def test_coating(self):
        self.assertTrue(verify_role('paint',self.cup,dict(role='coated',detail='plain')))
    def test_normal(self):
        p=dict(self.role,detail='required',type='1',strength=[.1,1.],map_sha256='p',gamma='1',color_space='linear')
        self.assertTrue(verify_role('cup',self.cup,p))
        obj=dict(self.cup,bump='texture',bump_amount=.5,bump_type='1',detail=dict(sha256='p',gamma='1',color_space='linear'))
        self.assertFalse(verify_role('cup',obj,p))
        for key in ('gamma','color_space','sha256'):
            self.assertTrue(verify_role('cup',dict(obj,detail={**obj['detail'],key:'changed'}),p))
        for key,v in [('bump_amount',0),('bump_amount',2),('bump_type','0')]:
            self.assertTrue(verify_role('cup',{**obj,key:v},p))
    def test_coverage(self):
        self.assertRaises(ValueError,run,dict(views=['a','b'],items={'a':{}}),Path('.'))
    def test_unknown_export(self):
        self.assertRaises(ValueError,parse,'#include "x"\n')
    def test_misaligned_face(self):
        self.assertRaises(ValueError,unpack,'ListIntHex("ZIPC0100000000000000eA==")')
    def test_broken_line(self):
        a=np.zeros((100,480));a[29:31]=225;b=a.copy();b[29:31,30:180]=0
        r=line_test(a,b,dict(x=[0,480],y=[0,50],threshold=182,floor=160,tolerance_px=1,min_samples=450))
        self.assertEqual(r['longest'],150)
    def test_invisible_line(self):
        a=np.zeros((20,40))
        self.assertRaises(ValueError,line_test,a,a,dict(x=[1,15],y=[0,5],threshold=180,floor=150,tolerance_px=1,min_samples=10))
    def test_fan(self):
        a=np.full((80,130),60.);b=a.copy()
        for i in range(70):
            a[i,52-i//3:78+i//3]=210-i
            b[i,52:78]=max(60,210-5*i)
        spec=dict(origin=[65,0],height=68,halfspan=60,slope=0,excess=28)
        p,q=[stage(fan(x,spec)) for x in (a,b)]
        self.assertGreater(p['width_base'],p['width_top'])
        self.assertGreater(p['shoulder_retained'],q['shoulder_retained'])
if __name__=='__main__':unittest.main()

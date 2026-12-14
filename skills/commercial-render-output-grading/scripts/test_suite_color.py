import unittest
import copy
from pathlib import Path
import tempfile
from suite_color import *
class SuiteChecks(unittest.TestCase):
    def setUp(self):
        self.plan={'mode':'scene','same_material':['floor'],'items':{'01':{},'02':{}},'views':['01','02']}
        self.plain=np.full((4,5,3),55,dtype=np.uint8)
        self.strong=self.plain+50
        self.final=self.plain+8
    def test_controls(self):
        self.assertEqual(check_mix(self.plain,self.strong,self.final,.16)['max_error'],0)
    def test_rounded(self):
        self.assertLessEqual(check_mix(self.plain,self.strong,self.final+1,.16)['max_error'],1)
    def test_no_effect(self):
        self.assertRaises(ValueError,check_mix,self.plain,self.strong,self.plain,.16)
    def test_baked_twice(self):
        self.assertRaises(ValueError,check_mix,self.plain,self.strong,self.final+7,.16)
    def test_changed_extent(self):
        self.assertRaises(ValueError,check_mix,self.plain,self.strong,self.final[:2],.16)
    def test_missing(self):
        self.assertRaises(ValueError,shape,dict(self.plan,items={'01':{}}))
    def test_single(self):
        self.assertRaises(ValueError,shape,dict(self.plan,views=['01']))
    def test_repeated(self):
        self.assertRaises(ValueError,shape,dict(self.plan,views=['01','01']))
    def test_zero_strength(self):
        self.assertRaises(ValueError,check_mix,self.plain,self.strong,self.final,0)
    def test_region(self):
        self.assertEqual(crop_metrics(self.plain,[0,0,1,1])['sat_pct'],0)
        self.assertRaises(ValueError,crop_metrics,self.plain,[0,0,0,1])
        self.assertRaises(ValueError,crop_metrics,self.plain,[0,0,1,1.1])
    def test_declared_mix(self):
        plan=dict(curve='q',lut_sha256='L',mix=.16,graphs={k:signature('v'+k) for k in ('plain','strong','final')})
        row=dict(native_sha256='a',plain_sha256='b',strong_sha256='c',final_sha256='d')
        r={k:dict(graph='v'+k,source_sha256='a',out_sha256=row[k+'_sha256'],curve='q',lut_sha256='L',mix=m)
           for k,m in [('plain',0),('strong',1),('final',.16)]}
        self.assertTrue(provenance(plan,row,r))
        for field in ('curve','mix','lut_sha256','graph','source_sha256','out_sha256'):
            q=copy.deepcopy(r);q['final'][field]='other'
            self.assertRaises(ValueError,provenance,plan,row,q)
    def test_material(self):
        with tempfile.TemporaryDirectory() as td:
            s="""
MtlSingleBRDF _Floor {
  brdf=mat;
}
BRDFVRayMtl mat {
  diffuse=tex;
  reflect=AColor(1, 1, 1, 1);
  option_use_roughness=1;
  reflect_glossiness=0.25;
  bump_map=AColor(0, 0, 0, 1);
  bump_amount=1;
}
TexBitmap tex {
  bitmap=source;
  uvwgen=uv;
  color_mult=AColor(1, 1, 1, 1);
}
BitmapBuffer source {
  file="board.bin";
}
UVWGenChannel uv {
  uvw_transform=original;
}
MtlMulti wrapper {
  mtls_list=List(
    SU|Default,
    _Floor
  );
}
Node n {
  material=wrapper;
  visible=1;
}
"""
            file=Path(td)/'board.bin';file.write_bytes(b'one')
            read=lambda t:dict(materials={'_Floor':mat(t,'_Floor',Path(td))})
            rec=read(s);self.assertFalse(drift({'A':rec,'B':read(s)},['_Floor']))
            for a,b in [('0.25','0.29'),('original','changed'),('bump_amount=1','bump_amount=2')]:
                self.assertTrue(drift({'A':rec,'B':read(s.replace(a,b))},['_Floor']))
            self.assertRaises(ValueError,read,s.replace('visible=1','visible=0'))
            self.assertRaises(ValueError,read,s.replace('material=wrapper','material=none'))
            self.assertRaises(ValueError,read,s.replace('bump_map=AColor(0, 0, 0, 1)','bump_map=detail'))
            file.write_bytes(b'two')
            self.assertTrue(drift({'A':rec,'B':read(s)},['_Floor']))
            file.unlink()
            self.assertRaises(FileNotFoundError,read,s)
    def test_bad_prebalance(self):
        self.assertRaises(ValueError,shared_graph,dict(graph='colorchannelmixer=1:0:0',trim=.90),dict(trim=.90))
        self.assertRaises(ValueError,shared_graph,dict(graph='arbitrary',trim=.90),dict(trim=1.0))
    def test_no_linear(self):
        self.assertRaises(ValueError,shape,dict(self.plan,mode='display',display='linear',blend_space='encoded_rgb'))
    def test_duplicate_render_block(self):
        self.assertRaises(ValueError,get,'\nX a {\n}\nX a {\n}','X','a')
if __name__=='__main__':unittest.main()

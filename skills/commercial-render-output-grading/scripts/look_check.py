"""Read-only look diagnostics. Never a substitute for visual review or the render gate."""
import argparse
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import suite_color as color
import scene_coverage as scene
from suite_color import require, sha, prop

ROUTES = {
    'haze': r'\bhaze\b|\bfog\b|\bmist\b|washed.out|flat.contrast|low.contrast|desaturated|gray.veil|grey.veil|foggy|hazy',
    'pair': r'left.door|right.door|door.color|two.doors|same.material|color.mismatch|mismatched|colour.mismatch',
    'light': r'light.aperture|light.strip|broken.strip|light.shape|beam|falloff|wall.wash|hotspot|cone|distribution|attenuation',
    'scene': r'reflection|plastic|velvet|fabric|leather|material|bump|normal|metalness|light.leak|seam|gap',
    'walk': r'walkthrough|camera.path|clipping|tyndall|volumetric|animation.preflight',
    'links': r'missing.texture|broken.link|model.swap|model.replace|relink',
    'suite': r'suite|multi.camera|all.views|unify.*lut|consistent.*lut',
}

def route(text):
    todo = [k for k, pattern in ROUTES.items() if re.search(pattern, text, re.I)]
    return dict(status='route_only', checks=todo, needs_context=not todo)

def read_json(p):
    def unique(items):
        obj = dict(items)
        require(len(obj) == len(items), 'duplicate JSON key')
        return obj
    return json.loads(p.read_text('utf-8-sig'), object_pairs_hook=unique)

def comparable(a, b):
    h, w = a.shape[:2]
    j, i = b.shape[:2]
    require(abs(w*j/(i*h)-1) <= .02, 'frame aspect differs: align views first')

def haze(image, reference=None, native=None, scene_file=None):
    a = color.image(image)
    current = color.metrics(a)
    r = dict(status='screen_only', current=current, hashes={'image':sha(image)}, review=[], signals={})
    if native:
        raw = color.image(native)
        require(raw.shape == a.shape, 'native dimensions changed')
        r['native'] = color.metrics(raw)
        r['hashes']['native'] = sha(native)
    if reference:
        baseline = color.image(reference)
        comparable(a, baseline)
        ref = color.metrics(baseline)
        r['reference'] = ref
        r['hashes']['reference'] = sha(reference)
        for key in ('current','native'):
            if key not in r:
                continue
            x = r[key]
            # Advisory differences in display RGB only. No fixed project acceptance threshold.
            delta = {'dark_lift': x['y'][1]-ref['y'][1],
                     'lost_range': ref['contrast_90']-x['contrast_90'],
                     'lost_sat_pp': ref['sat_pct']-x['sat_pct'],
                     'extra_clipped_pp': x['max_channel_pct']-ref['max_channel_pct']}
            flags = [k for k,limit in zip(delta,(8,12,2,2)) if delta[k] >= limit]
            r['signals'][key] = {'delta':{k:round(v,3) for k,v in delta.items()}, 'flags':flags}
            r['review'].extend(key+' '+k for k in flags)
    else:
        r['review'].append('missing comparable reference')
    if scene_file:
        info = color.scene(scene_file, [])
        r['scene'] = info
        for k in ('fog_enabled','glare','dof'):
            if info[k] not in (False,'0','0.0'):
                r['review'].append('inspect '+k)
        if info['lut_layers'] > 1:
            r['review'].append('multiple active VFB LUTs')
    else:
        r['review'].append('scene unverified')
    return r

def pinned(root, asset):
    p = root/asset['file']
    require(sha(p) == asset['sha256'], 'stale evidence '+p.name)
    return p

def require_ids(expected, observed):
    require(isinstance(expected,list) and len(expected)>=2 and
            all(isinstance(i,str) and i.strip() for i in expected) and
            len(expected)==len(set(expected)) and sorted(expected)==sorted(observed),
            'missing, duplicated or extra member')

def rays(by, frame, samples):
    view = by['RenderView']['_RenderView']
    cam = by['CameraPhysical']['_CameraPhysical']
    output = by['SettingsOutput']['_SettingsOutput']
    h,w = frame.shape[:2]
    require((int(prop(output,'img_height')),int(prop(output,'img_width')))==(h,w) and
            float(prop(output,'img_pixelAspect'))==1,'full uncropped frame required')
    for b, keys in [(view,'orthographic stereo_on exclude_enabled'),
                    (cam,'type distortion lens_shift horizontal_shift horizontal_offset vertical_offset use_dof use_moblur')]:
        require(all(float(prop(b,k))==0 for k in keys.split()), 'unsupported camera or effects')
    fov = float(prop(view,'fov'))
    require(0 < fov < math.pi and prop(cam,'specify_fov')=='1' and
            abs(float(prop(cam,'fov'))-fov)<1e-5 and float(prop(view,'zoom'))==float(prop(cam,'zoom_factor'))==1,
            'unsupported FOV or zoom')
    mat = scene.transform(view)
    require(np.allclose(mat[:3]@mat[:3].T,np.eye(3),atol=1e-5),'camera basis')
    near,far = ((float(prop(view,'clipping_near')),float(prop(view,'clipping_far')))
                if prop(view,'clipping')=='1' else (0,math.inf))
    require(0<=near<far,'clip range')
    scale = math.tan(fov/2)
    d = [(2*x-1)*scale*mat[0]+(1-2*y)*scale*h/w*mat[1]-mat[2] for x,y in samples]
    return mat[3], np.asarray(d), near, far

def closest(tri, origin, direction, near, far):
    # Double-sided triangles. Ray parameter is camera-axis depth, in export units.
    a,b,c = tri.transpose(1,0,2)
    e,f = b-a,c-a
    p = np.cross(direction,f)
    dot = lambda x,y: np.sum(x*y,axis=1)
    det = dot(e,p)
    valid = abs(det)>1e-11
    inv = np.divide(1.,det,out=np.zeros_like(det),where=valid)
    t = origin-a
    u = dot(t,p)*inv
    q = np.cross(t,e)
    v = dot(q,direction)*inv
    z = dot(q,f)*inv
    ok = valid & (u>=-1e-8) & (v>=-1e-8) & (u+v<=1.00000001) & (z>near) & (z<far)
    return float(z[ok].min()) if ok.any() else math.inf

def intersect(by, frame, samples, tracked):
    eye,dirs,near,far = rays(by,frame,samples)
    first = np.full(len(dirs),float(far))
    hits = [None]*len(dirs)
    slots = {n:set() for n in tracked}
    for n,g,slot,tri,m,_ in scene.planes(by):
        if n in slots:
            slots[n].add(slot)
        t = tri@m[:3]+m[3]
        lo,hi = t.min((0,1))-eye, t.max((0,1))-eye
        with np.errstate(divide='ignore',invalid='ignore'):
            a,b = lo/dirs,hi/dirs
        flat = dirs==0
        start = np.where(flat,-np.inf,np.minimum(a,b)).max(1)
        end = np.where(flat,np.inf,np.maximum(a,b)).min(1)
        inside = ~(flat & ((lo>0)|(hi<0))).any(1)
        for i in np.flatnonzero(inside & (end>=near) & (end>=start) & (start<=first+1e-6)):
            z = closest(t,eye,dirs[i],near,far)
            if not math.isfinite(z):
                continue
            if abs(first[i]-z)<1e-6 and hits[i]!=(n,slot):
                hits[i] = None
            elif z<first[i]:
                first[i],hits[i] = z,(n,slot)
    return hits,slots

def swatch(frame, box):
    x = color.crop_metrics(frame,box)
    rgb = np.array(x['mean_rgb'])
    y = rgb@[.2126,.7152,.0722]
    require(y>1 and y<254, 'clipped or black swatch')
    return dict(y=round(float(y),2),rgb=x['mean_rgb'],relative_rgb=np.round(rgb/y,4).tolist())

def pair(plan,root):
    # The independently frozen manifest defines the expected cohort, not the current sample list.
    manifest = read_json(pinned(root,plan['manifest']))
    groups = manifest['instances']
    expected = manifest['expected_ids']
    require_ids(expected,groups)
    ids = manifest['compare']
    require_ids(ids,plan['regions'])
    require(set(ids)<=set(groups) and manifest['role'].strip() and manifest['slot'].strip(),'unbound role')
    nodes = [i for v in groups.values() for i in v]
    require(all(isinstance(v,list) and v for v in groups.values()) and len(nodes)==len(set(nodes)),
            'ambiguous or shared instance path')
    frame = color.image(pinned(root,plan['image']))
    reference = color.image(pinned(root,plan['reference']))
    comparable(frame,reference)
    result,samples,targets = {},[],[]
    for i in ids:
        s = plan['regions'][i]
        require(s['node'] in groups[i],'wrong instance '+i)
        box = s['box']
        result[i] = dict(node=s['node'],box=box,actual=swatch(frame,box),
                         reference=swatch(reference,s.get('ref_box',box)))
        x,y,r,b = box
        for u,v in ((.5,.5),(.15,.15),(.15,.85),(.85,.15),(.85,.85)):
            samples.append((x+(r-x)*u,y+(b-y)*v))
            targets.append((s['node'],manifest['slot']))
    source = pinned(root,plan['scene'])
    by = scene.parse(source.read_text('utf-8-sig'))
    finish = scene.material(by,manifest['slot'],source.parent)
    require(finish['fingerprint']==manifest['fingerprint'],'finish changed under same name')
    hits,slots = intersect(by,frame,samples,nodes)
    for n,values in slots.items():
        require(values=={manifest['slot']},'missing instance or different face slot '+n+' '+str(values))
    for k,(hit,requested) in enumerate(zip(hits,targets)):
        require(hit==requested,'ROI first hit mismatch '+ids[k//5]+' '+str(hit)+' expected '+str(requested))
    limits = manifest['limits']
    for k in ('y','relative_rgb'):
        require(0<=scene.num(limits[k])<math.inf,'invalid limit')
    review,deltas = [],{}
    for j,i in enumerate(ids):
        for other in ids[j+1:]:
            def diff(field,mode):
                return np.array(result[i][mode][field])-np.array(result[other][mode][field])
            row = {'actual_y':round(float(diff('y','actual')),2),
                   'reference_y':round(float(diff('y','reference')),2)}
            for field in ('y','relative_rgb'):
                gap = float(np.max(np.abs(diff(field,'actual')-diff(field,'reference'))))
                row['residual_'+field] = round(gap,4)
                if gap>float(limits[field]):
                    review.append(i+'/'+other+' '+field)
            deltas[i+'/'+other] = row
    return dict(status='review' if review else 'technical_pass',review=review,role=manifest['role'],
                instances=len(groups),nodes=len(slots),slot=manifest['slot'],fingerprint=finish['fingerprint'],first_hits=len(hits),
                regions=result,deltas=deltas,manifest_sha256=plan['manifest']['sha256'])

def light(plan,root):
    require(plan.get('purpose')=='profiles','use a profiles plan')
    required = plan['required_profiles']
    require(isinstance(required,list) and len(set(required))==len(required),'duplicate profile')
    for item in plan['profiles'].values():
        names = item['expected']
        require(isinstance(names,list) and len(names)==len(set(names)) and 'ref' not in names,'duplicate or reserved sample')
    result = scene.run(plan,root)
    hints = []
    for name,test in plan['profiles'].items():
        for k in test['expected']:
            item = result['profiles'][name][k]
            for field in item['failed']:
                lo,hi = test['limits'][field]
                sense = 'low' if item['metrics'][field]<lo else 'high'
                tip = ('Re-check wall offset, emitter orientation, and occlusion, then test diffusion or narrowing independently while preserving falloff' if field.startswith('width') or field=='shoulder_retained'
                       else 'Re-check light aperture sightlines, trim lip, and strip segmentation' if test['kind']=='line'
                       else 'Check off-axis alignment and occlusion on both sides' if field=='asymmetry'
                       else 'Lock camera and exposure; separate emitter aperture, direct light, reflection, and specular highlight')
                hints.append([name,k,field,sense,tip])
    result['hints'] = hints
    return result

def beam(reference,images,roi,sample_roi=None):
    """Compare aligned samples. Advisory only, with no inferred approval or relighting."""
    def measure(p,box):
        x,y,h,w,s,e = map(scene.num,box)
        img = color.image(p)
        require(20<=w<=img.shape[1] and 12<=h<=img.shape[0] and 0<e<255 and
                0<=x<img.shape[1] and 0<=y<img.shape[0] and abs(s)<=2,'invalid shelf ROI')
        profile = scene.fan(img@[.2126,.7152,.0722],dict(origin=[x,y],height=h,halfspan=w,slope=s,excess=e))
        values = scene.stage(profile)
        require(values['top']-profile[0]['ambient']>=e and values['width_top']>0,'no distinct upper pool '+p.name)
        return dict(file=str(p),sha256=sha(p),metrics=values)
    ref = measure(reference,roi)
    require(images and len({p.resolve() for p in images})==len(images),'missing or duplicate sample')
    rows = []
    for p in images:
        row = measure(p,sample_roi or roi)
        m = row['metrics']
        delta = {k:round(m[k]-ref['metrics'][k],4) for k in ('width_top','width_mid','width_base','shoulder_retained')}
        row.update(delta=delta,mean_abs_gap=round(sum(map(abs,delta.values()))/len(delta),5))
        rows.append(row)
    return dict(status='screen_only',reference=ref,roi=roi,sample_roi=sample_roi or roi,
                by_shape_gap=sorted(rows,key=lambda r:r['mean_abs_gap']))


def bitmap_links(by,root):
    issues=[]; assets={}
    for name,b in by.get('TexBitmap',{}).items():
        buf=scene.field(b,'bitmap')
        if not buf or sum(buf in by.get(k,{}) for k in ('RawBitmapBuffer','BitmapBuffer'))!=1:
            issues.append(name+' missing or ambiguous bitmap '+str(buf))
            continue
        if buf in assets:continue
        try:
            if buf in by.get('RawBitmapBuffer',{}):
                raw=by['RawBitmapBuffer'][buf]
                require('pixels=ListIntHex(' in raw,'missing pixels')
                scene.unpack(prop(raw,'pixels'))
                assets[buf]=dict(kind='embedded',sha256=scene.hashlib.sha256(raw.encode()).hexdigest())
            else:
                file=(root/json.loads(prop(by['BitmapBuffer'][buf],'file'))).resolve(strict=True)
                require(file.is_file() and file.stat().st_size>0,'missing file')
                assets[buf]=dict(kind='external',file=str(file),sha256=sha(file))
        except (ValueError,OSError,KeyError,TypeError) as e:
            issues.append(name+' '+str(e))
    return dict(status='blocked' if issues else 'technical_pass',issues=issues,
                textures=len(by.get('TexBitmap',{})),buffers=assets,scope='SU flat TexBitmap references only')

def intersects_box(a,b,lo,hi):
    """Continuous segment against closed, expanded AABB. A contact needs review."""
    t0,t1=0.,1.
    for x,d,l,h in zip(a,b-a,lo,hi):
        if abs(d)<1e-10:
            if x<l or x>h:return False
        else:
            u,v=(l-x)/d,(h-x)/d
            t0=max(t0,min(u,v));t1=min(t1,max(u,v))
            if t0>t1:return False
    return True

def annulus(triangles,rule):
    # First visible surface over a local depth interval, including unlisted obstructions.
    u,v,w=rule['axes']
    require(sorted((u,v,w))==[0,1,2],'probe axes')
    origin=np.asarray(rule['center_mm'],dtype=float)
    depth=scene.num(rule['half_depth_mm']); sign=rule['sign']
    samples=rule['steps']
    require(origin.shape==(3,) and np.isfinite(origin).all() and depth>0 and sign in (-1,1)
            and type(samples)==int and 8<=samples<=720,'annulus parameters')
    inner,edge=([scene.num(x) for x in rule[k]] for k in ('clear_mm','rim_mm'))
    require(0<len(inner)<=16 and 0<len(edge)<=16 and min(inner)>=0 and max(inner)<min(edge)
            and rule['clear_material']!=rule['rim_material'],'clear and rim sampling required')
    radius=max(edge)
    span=np.full(3,radius);span[w]=depth
    near={}
    for slot,t in triangles:
        mask=((t.min(1)<=origin+span)&(t.max(1)>=origin-span)).all(1)
        if mask.any():near.setdefault(slot,[]).append(t[mask])
    near={s:np.concatenate(ts) for s,ts in near.items()}
    direction=np.eye(3)[w]*sign
    counts={}; missed=[]; total=0
    for zone,radii in [('clear',inner),('rim',edge)]:
        for r in radii:
            for j in range(samples if r else 1):
                total+=1; a=(j+.5)*2*math.pi/samples
                ray=origin-depth*direction
                ray[u]+=r*math.cos(a);ray[v]+=r*math.sin(a)
                hits=sorted((closest(t,ray,direction,0,2*depth),s) for s,t in near.items())
                actual=hits[0][1] if hits and math.isfinite(hits[0][0]) else 'gap'
                if actual!='gap' and len(hits)>1 and hits[1][0]-hits[0][0]<1e-5:actual='coplanar'
                if actual!=rule[zone+'_material']:
                    key=zone+'->'+actual
                    counts[key]=counts.get(key,0)+1
                    if len(missed)<5:missed.append([zone,r,j,actual])
    return dict(samples=total,misses=sum(counts.values()),reasons=counts,examples=missed)

def walk(plan,root):
    source=pinned(root,plan['scene'])
    by=scene.parse(source.read_text('utf-8-sig'))
    r=bitmap_links(by,source.parent)
    issues=list(r['issues']); review=[]
    require(type(plan.get('use_source_view',False))==bool and isinstance(plan.get('rings',[]),list),'invalid view flag or probes')
    units=list(by['SettingsUnitsInfo'].values())
    require(len(units)==1 and abs(scene.num(prop(units[0],'meters_scale'))-.0254)<1e-8,'inch export required')
    path=np.asarray(plan['path_mm'],dtype=float)
    limits=np.asarray(plan['interior_mm'],dtype=float)
    margin=scene.num(plan['clearance_mm'])
    clip=scene.num(plan['near_mm'])
    require(path.ndim==2 and path.shape[1]==3 and 2<=len(path)<=4096 and np.isfinite(path).all()
            and np.linalg.norm(np.diff(path,axis=0),axis=1).sum()>0,'empty or invalid path')
    require(0<clip<=margin and limits.shape==(2,3) and np.isfinite(limits).all()
            and (limits[1]-limits[0]>2*margin).all(),'invalid envelope or clip larger than clearance')
    if not ((path>=limits[0]+margin)&(path<=limits[1]-margin)).all():issues.append('path outside interior clearance')
    view=by['RenderView']['_RenderView']
    original=scene.transform(view)[3]*25.4
    orig_clip=scene.num(prop(view,'clipping_near'))*25.4 if prop(view,'clipping')=='1' else 0.
    reusable=bool(((original>=limits[0]+margin)&(original<=limits[1]-margin)).all() and 0<=orig_clip<=margin)
    if plan.get('use_source_view',False) and not reusable:issues.append('exterior or clipped source camera')
    meshes={}; hits=set(); tris=[]; used=set()
    for name,g,slot,t,m,h in scene.planes(by):
        meshes[g]=h;used.add(name)
        world=(t@m[:3]+m[3])*25.4
        if plan.get('rings'):tris.append((slot,world))
        lo=world.min((0,1))-margin;hi=world.max((0,1))+margin
        for i,(a,b) in enumerate(zip(path,path[1:])):
            if intersects_box(a,b,lo,hi):hits.add((i,name))
    require(meshes and len(meshes)==len(by['GeomStaticMesh']),'untracked geometry')
    for g,h in meshes.items():
        if h['invalid_normals'] or h['opposed']:issues.append('normal anomaly '+g)
        if h['flat']:review.append('degenerate triangles '+g)
    if hits:review.append('conservative geometry overlaps; inspect before animation')
    tests={}
    for probe in plan.get('rings',[]):
        name=probe['id']
        require(name and name not in tests,'duplicate or empty ring')
        tests[name]=annulus(tris,probe)
        if tests[name]['misses']:issues.append('uncovered or obscured ring '+name)
    return dict(status='blocked' if issues else 'review' if review else 'technical_pass',
        scene_sha256=sha(source),source_eye_mm=original.tolist(),source_near_mm=orig_clip,
        source_within_limits=reusable,segments=len(path)-1,clearance_mm=margin,near_mm=clip,
        meshes=len(meshes),instances=len(used),contacts=sorted(hits),probes=tests,
        issues=issues,review=review,bitmap_links=r,scope='planned linear camera centre path, conservative bounds and specified probes only')



def dispatch(a):
    if a.mode=='links':
        result=bitmap_links(scene.parse(a.plan.read_text('utf-8-sig')),a.plan.resolve().parent)
        result['input_sha256']=sha(a.plan)
        return result
    if a.mode=='beam':
        return beam(a.reference,a.images,a.roi,a.sample_roi)
    if a.mode=='route':
        return route(a.text)
    if a.mode=='haze':
        return haze(a.image,a.reference,a.native,a.scene)
    if a.mode=='inventory':
        return scene.enumerate_scene(a.plan)
    plan = read_json(a.plan)
    if a.mode=='scene':
        require(plan.get('purpose') in ('preview','finish'),'use a scene plan')
    fn = dict(pair=pair,scene=scene.run,suite=color.run,walk=walk,light=light)[a.mode]
    result = fn(plan,a.plan.resolve().parent)
    result['input_sha256'] = sha(a.plan)
    return result

def main():
    p = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    sub = p.add_subparsers(dest='mode',required=True)
    sub.add_parser('route',help='triage only').add_argument('text')
    for key in ('haze','beam','pair','light','scene','suite','inventory','walk','links'):
        t = sub.add_parser(key,allow_abbrev=False)
        if key=='beam':
            t.add_argument('--reference',type=Path,required=True)
            t.add_argument('--roi',nargs=6,type=float,required=True,metavar=('X','Y','HEIGHT','HALFSPAN','SLOPE','EXCESS'))
            t.add_argument('--sample-roi',nargs=6,type=float,help='when sample geometry differs')
            t.add_argument('images',nargs='+',type=Path)
        elif key=='haze':
            for k in ('image','reference','native','scene'):
                t.add_argument('--'+k,type=Path,required=k=='image')
        else:
            t.add_argument('plan',type=Path,help='flat vrscene' if key in ('inventory','links') else 'JSON plan')
        t.add_argument('--out',type=Path,required=True,help='new JSON file, never overwritten')
    a = p.parse_args()
    try:
        names = [s.split('=')[0] for s in sys.argv[2:] if s.startswith('--')]
        require(len(names)==len(set(names)), 'repeated option')
        r = dispatch(a)
        r.update(mode=a.mode,visual_signoff=False)
        data = json.dumps(r,ensure_ascii=False,allow_nan=False,indent=2)
    except Exception as e:
        r = dict(mode=a.mode,status='blocked',visual_signoff=False,reason=str(e))
        data = json.dumps(r,ensure_ascii=False)
    if a.mode=='route':
        print(data)
        return 2 if r['status']=='blocked' else 0
    try:
        with a.out.open('x',encoding='utf8') as f:
            f.write(data+'\n')
    except OSError as e:
        print(str(e),file=sys.stderr)
        return 2
    info = {k:r[k] for k in ('mode','status','reason') if k in r}
    for k in ('issues','review','hints'):
        v = r.get(k,[])
        if isinstance(v,dict):
            v = [(key,val) for key,val in v.items() if val]
        if v:
            info[k] = v[:3]
            info[k+'_count'] = len(v)
    print(json.dumps(info,ensure_ascii=False))
    return 2 if r['status']=='blocked' else 3 if r['status']=='review' else 0

if __name__=='__main__':
    sys.exit(main())

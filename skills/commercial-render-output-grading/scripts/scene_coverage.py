"""Offline diagnostics for SU flat text exports, axis-aligned seam strips and light profiles.
No scene mutations. A clean diagnostic is never a visual sign-off.
"""
import re,json,hashlib,base64,zlib,struct,sys,argparse,math
from pathlib import Path
from collections import Counter,defaultdict
import numpy as np
from suite_color import require,sha,decode,image,signature,prop

def num(a):
    v=float(a)
    require(math.isfinite(v),'non-finite field')
    return v
def unpack(value,kind='<i4'):
    m=re.fullmatch(r'List(?:Int|Vector)Hex\("ZIPC([a-fA-F0-9]{16})([A-Za-z0-9+/=]+)"\)',value)
    require(m is not None,'unsupported buffer')
    need,have=struct.unpack('<II',bytes.fromhex(m[1]))
    raw=base64.b64decode(m[2],validate=True)
    require(0<need<=268435456 and len(raw)==have,'buffer length')
    z=zlib.decompressobj()
    buf=z.decompress(raw,need+1)
    require(len(buf)==need and z.eof and not z.unused_data,'broken compressed data')
    a=np.frombuffer(buf,kind)
    require(np.isfinite(a).all(),'nonfinite geometry')
    return a
def parse(text):
    require(not re.search(r'(?m)^\s*#include',text),'include tree requires a resolved export')
    by=defaultdict(dict)
    # Fail closed on dialect changes. Text in nested strings is never executed.
    matches=re.finditer(r'(?m)^([A-Za-z]\w*) ([^ \r\n]+) \{\n',text)
    count=0
    for m in matches:
        k,n=m.groups()
        require(n not in by[k],'duplicate '+k+' '+n)
        end=text.index('\n}',m.end()-1)
        by[k][n]=text[m.end():end]
        count+=1
    require(count and all(by.get(k) for k in ('Node','GeomStaticMesh','MtlMulti','BRDFVRayMtl','RenderView')),'missing SU plugin class')
    return by
def field(b,key,fallback=None):
    m=re.search(r'(?m)^  '+re.escape(key)+r'=([^\n;]*);$',b)
    return fallback if not m else m[1]
def color(v):
    m=re.fullmatch(r'A?Color\(([^()]+)\)',v)
    require(m,'unsupported colour network '+v[:55])
    vals=[num(x) for x in m[1].split(',')]
    require(len(vals) in (3,4),'bad RGB')
    return vals[:3]
def texture(by,n,root):
    tex=by['TexBitmap'][n]
    src=prop(tex,'bitmap')
    if src in by['RawBitmapBuffer']:
        block=by['RawBitmapBuffer'][src]
        require('pixels=ListIntHex(' in block,'missing embedded texture')
        ident=hashlib.sha256(block.encode()).hexdigest()
        source='embedded'
    else:
        block=by['BitmapBuffer'][src]
        fp=(root/json.loads(prop(block,'file'))).resolve(strict=True)
        ident=sha(fp)
        source=fp.name
    uv=by['UVWGenChannel'][prop(tex,'uvwgen')]
    return dict(source=source,sha256=ident,uv=prop(uv,'uvw_transform'),mult=field(tex,'color_mult'),
        gamma=field(block,'gamma'),color_space=field(block,'color_space'),channel=field(uv,'uvw_channel'),
        tex_fingerprint=signature([tex,uv]))
def material(by,n,root):
    b=by['BRDFVRayMtl'][prop(by['MtlSingleBRDF'][n],'brdf')]
    mode=prop(b,'option_use_roughness')
    require(mode in ('0','1'),'unknown gloss mode')
    r=num(prop(b,'reflect_glossiness'))
    diffuse=prop(b,'diffuse')
    bump=field(b,'bump_map')
    roughness=round(r if mode=='1' else 1-r,8)
    # Glossiness complement here is an indicator, not a BSDF conversion.
    data=dict(metal=num(prop(b,'metalness')),reflection=color(prop(b,'reflect')),
      reflect_weight=num(prop(b,'reflect_weight')),trace=prop(b,'reflect_trace'),roughness_mode=mode,
      raw_parameter=r,roughness_indicator=roughness,ior=field(b,'fresnel_ior'),fresnel=field(b,'fresnel'),
      bump_type=field(b,'bump_type'),bump_amount=num(field(b,'bump_amount','0')),
      bump='absent' if bump is None else 'constant' if re.match(r'^A?Color\(',bump) else 'texture',
      diffuse=color(diffuse) if re.match(r'^A?Color\(',diffuse) else texture(by,diffuse,root))
    if data['bump']=='texture':data['detail']=texture(by,bump,root)
    data['reflect_active']=data['trace']=='1' and data['reflect_weight']>0 and max(data['reflection'])>0
    data['fingerprint']=signature([b,data])
    return data
def verify_role(n,d,p):
    reasons=[]
    if p.get('role') not in ('conductor','dielectric','coated','reference'):reasons.append('role missing')
    if p.get('role')=='coated' and not p.get('basis'):reasons.append('coating basis missing')
    if not 0<=d['metal']<=1 or not 0<=d['raw_parameter']<=1:reasons.append('parameter out of range')
    if p.get('role')=='conductor' and (d['metal']<num(p['min_metal']) or not d['reflect_active']):reasons.append('conductor response')
    if p.get('role')=='dielectric' and d['metal']>num(p['max_metal']):reasons.append('dielectric metal')
    if p.get('reflect') and not d['reflect_active']:reasons.append('reflection off')
    if 'rough' in p and not (p['rough'][0]<=d['roughness_indicator']<=p['rough'][1]):reasons.append('surface finish')
    if p.get('mapped') and not isinstance(d['diffuse'],dict):reasons.append('missing albedo')
    if p.get('detail') not in ('required','plain','preview'):reasons.append('detail mode unassigned')
    if p.get('detail')=='required':
        if d['bump']!='texture' or d['bump_amount']==0:reasons.append('no active relief map')
        elif d['bump_type']!=p['type'] or d['detail']['sha256']!=p['map_sha256'] or d['detail']['gamma']!=p['gamma'] or d['detail']['color_space']!=p['color_space'] or not p['strength'][0]<=d['bump_amount']<=p['strength'][1]:reasons.append('wrong detail interpretation')
    if p.get('detail')=='preview' and not p.get('basis'):reasons.append('preview reason missing')
    return [n+' '+s for s in reasons]
def transform(b):
    s=prop(b,'transform')
    a=np.array([num(k) for k in re.findall(r'-?(?:\d*\.)?\d+(?:e[+-]?\d+)?',s,re.I)])
    require(a.size==12 and s.startswith('Transform(Matrix('),'unsupported transform')
    m=a.reshape(4,3)
    require(abs(np.linalg.det(m[:3]))>1e-12,'singular transform')
    return m
def mesh(b):
    v=unpack(prop(b,'vertices'),'<f4').reshape(-1,3)
    f=unpack(prop(b,'faces')).reshape(-1,3)
    n=unpack(prop(b,'normals'),'<f4').reshape(-1,3)
    j=unpack(prop(b,'faceNormals')).reshape(-1,3)
    require(f.shape==j.shape and 0<=f.min() and f.max()<len(v) and 0<=j.min() and j.max()<len(n),'face or normal index')
    ids=unpack(prop(b,'face_mtlIDs'))
    require(len(ids) in (len(f),2*len(f)),'material index length')
    if len(ids)==2*len(f):
        require(np.array_equal(ids[::2],ids[1::2]),'ambiguous front/back face material')
        ids=ids[::2]
    tri=v[f].astype(float)
    g=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    gl=np.linalg.norm(g,axis=1)
    nl=np.linalg.norm(n,axis=1)
    dot=np.einsum('ij,ikj->ik',g,n[j])
    bad=int(np.sum((nl<.99)|(nl>1.01)))
    anomalous=int(np.sum(np.all(dot < -.01*gl[:,None],axis=1)))
    return (v,tri,ids),dict(triangles=len(f),flat=int(np.sum(gl<1e-12)),invalid_normals=bad,opposed=anomalous)
def binding(b):
    ids=unpack(prop(b,'ids_list'))
    names=[s.strip() for s in re.search(r'  mtls_list=List\(([^)]+)\);',b)[1].split(',')]
    require(len(names)==len(set(ids))==len(ids),'ambiguous multi material')
    return dict(zip(map(int,ids),names))
def planes(by):
    # Node transforms in this SU flavour are global, even with a parent path.
    mats={n:binding(b) for n,b in by['MtlMulti'].items()}
    cached={}
    for n,b in by['Node'].items():
        g=field(b,'geometry')
        if not g:continue
        require(field(b,'visible')=='1','hidden node needs explicit export '+n)
        if g not in cached:cached[g]=mesh(by['GeomStaticMesh'][g])
        (v,tri,ids),health=cached[g]
        slots=mats[prop(b,'material')]
        m=transform(b)
        for i in np.unique(ids):
            name=slots[int(i)]
            faces=tri[ids==i] if np.any(ids!=i) else tri
            yield n,g,name,faces,m,health
def strip(triangles,plan):
    """Sample an opaque layer at specified depths. Use millimetres and scene axes."""
    u,v,w=plan['axes']
    require(sorted((u,v,w))==[0,1,2],'axes')
    a,b=plan['u'];c,d=plan['v'];e,f=plan['depth']
    nu,nv=plan['grid']
    require(a<b and c<d and e<f and 1<nu<=2048 and 1<nv<=2048 and nu*nv<=300000,'strip range')
    xs=np.linspace(a,b,nu);ys=np.linspace(c,d,nv)
    hit=np.zeros((nv,nu),dtype=bool)
    for name,tt in triangles:
        if name not in plan['opaque']:continue
        x=tt[:,:,[u,v,w]]
        filt=((x.max(1)>=[a,c,e])&(x.min(1)<=[b,d,f])).all(1)
        for A,B,C in x[filt]:
            l,h=np.min([A,B,C],0),np.max([A,B,C],0)
            i,j=xs.searchsorted(l[0]-1e-7),xs.searchsorted(h[0]+1e-7)
            k,m=ys.searchsorted(l[1]-1e-7),ys.searchsorted(h[1]+1e-7)
            if i==j or k==m:continue
            p,q=B-A,C-A
            det=p[0]*q[1]-p[1]*q[0]
            if abs(det)<1e-10:continue
            X=xs[None,i:j]-A[0];Y=ys[k:m,None]-A[1]
            s=(X*q[1]-Y*q[0])/det;r=(Y*p[0]-X*p[1])/det
            z=A[2]+s*p[2]+r*q[2]
            hit[k:m,i:j]|=(s>=-1e-8)&(r>=-1e-8)&(s+r<=1+1e-8)&(z>=e)&(z<=f)
    where=np.argwhere(~hit)
    return dict(rays=hit.size,misses=len(where),step_mm=[round((b-a)/(nu-1),5),round((d-c)/(nv-1),5)],
        examples=[[round(xs[x],4),round(ys[y],4)] for y,x in where[:4]])
def inspect(file,policies,probes,inventory=False):
    by=parse(file.read_text('utf-8-sig'))
    slots=defaultdict(list); normals={};bounds=[];tris=[];issues=[];review=[]
    for n,g,label,tt,m,health in planes(by):
        normals[g]=health
        slots[label].append([n,g,len(tt)])
        if probes or inventory:
            actual=(tt @ m[:3]+m[3])*25.4
            if probes:tris.append((label,actual))
            if inventory:
                bounds.append([n,g,label,actual.min((0,1)).round(3).tolist(),actual.max((0,1)).round(3).tolist()])
    require(slots and len(normals)==len(by['GeomStaticMesh']),'untracked mesh definitions')
    materials={};alerts={g:h for g,h in normals.items() if any(h[k] for k in ('flat','invalid_normals','opposed'))}
    for n,z in sorted(slots.items()):
        d=material(by,n,file.parent)
        d.update(instances=len(z),faces=sum(t[2] for t in z),nodes=z)
        if n not in policies:issues.append('unassigned material '+n)
        else:
            p=policies[n];issues+=verify_role(n,d,p)
            if p.get('detail')=='preview':review.append(n+' '+p['basis'])
        materials[n]=d
    if alerts:review.append('mesh geometry warnings '+str(len(alerts)))
    for g,h in alerts.items():
        if h['invalid_normals'] or h['opposed']:issues.append('normal anomaly '+g)
    lights={n:dict(kind=k,enabled=field(b,'enabled'),intensity=field(b,'intensity'),
        directional=field(b,'directional'),u=field(b,'u_size'),v=field(b,'v_size'),
        diffuse=field(b,'affectDiffuse'),specular=field(b,'affectSpecular'),
        reflections=field(b,'affectReflections'),fingerprint=signature([k,b]))
        for k,items in by.items() if k.startswith('Light') for n,b in items.items()}
    tests={}
    for rule in probes:
        name=rule['id'];require(name not in tests,'duplicate seam')
        tests[name]=strip(tris,rule)
        if tests[name]['misses']:issues.append('uncovered samples '+name)
    return dict(issues=issues,review=review,alerts=alerts,probes=tests,slots=materials,
        mesh_definitions=len(normals),instances=sum('  geometry=' in b for b in by['Node'].values()),
        lights=lights,bounds=bounds,unused=sorted(set(by['MtlSingleBRDF'])-set(slots)),
        face_map_hash=signature([by['MtlMulti'],{n:prop(b,'face_mtlIDs') for n,b in by['GeomStaticMesh'].items()}]),
        view_hash=signature(by['RenderView']),geometry_hash=signature([by['Node'],{g:re.sub('(?m)^  face_mtlIDs=.*?;$','',b) for g,b in by['GeomStaticMesh'].items()}]))


def line_test(ref,actual,rule):
    require(ref.shape==actual.shape,'line registration')
    x0,x1=rule['x'];y0,y1=rule['y'];thr=num(rule['threshold'])
    require(0<=x0<x1<=ref.shape[1] and 0<=y0<y1<=ref.shape[0],'invalid line box')
    ref=ref[y0:y1,x0:x1];actual=actual[y0:y1,x0:x1]
    # Follow the prescribed bright ridge in the reference, never derive the mask from the failure.
    valid=ref.max(0)>=thr
    require(int(valid.sum())>=rule['min_samples'],'insufficient reference line')
    centers=ref.argmax(0)
    match=np.abs(np.arange(len(ref))[:,None]-centers)<=rule['tolerance_px']
    lost=valid&~(match&(actual>=rule['floor'])).any(0)
    edges=np.diff(np.r_[False,lost,False].astype(int))
    gaps=np.flatnonzero(edges==-1)-np.flatnonzero(edges==1)
    return dict(samples=int(valid.sum()),lost=int(lost.sum()),longest=int(gaps.max(initial=0)))
def fan(y,spec):
    # Work in shelf-local coordinates. The centre is deliberately excluded below the bottle caps.
    x0,y0=spec['origin'];h=num(spec['height']);w=num(spec['halfspan']);s=num(spec['slope'])
    require(h>=12 and w>=20,'light profile too small')
    q=np.arange(-int(w),int(w)+1);xs=q+int(x0)
    require(xs[0]>=0 and xs[-1]<y.shape[1],'horizontal extent')
    rows=[]
    for ratio in [.095,.29,.49,.72]:
        yy=np.rint(y0+q*s+h*ratio).astype(int)
        require(yy.min()>=1 and yy.max()+1<len(y),'vertical extent')
        p=np.median(y[yy[:,None]+[-1,0,1],xs[:,None]],axis=1)
        outside=float(np.median(p[np.abs(q)>=.90*w]))
        crown=float(np.percentile(p,95))
        # Fixed local contrast threshold for *all* rows, independent of the trial's peak.
        def side(sign):
            pos=q*sign
            # Ignore the central occlusion. Suppress isolated glints with a three-pixel median.
            smooth=np.median(np.lib.stride_tricks.sliding_window_view(np.pad(p,1,mode='edge'),3),axis=-1)
            reach=pos[(smooth>=outside+spec['excess'])&(pos>=0)&(pos<=.90*w)]
            zone=(pos>=w*.34)&(pos<=w*.56)
            return round(float(reach.max(initial=0)/w),4),round(float(np.median(p[zone])),2)
        left,l=side(-1);right,r=side(1)
        rows.append(dict(depth=ratio,ambient=round(outside,2),peak=round(crown,2),
           left=l,right=r,shoulder=round((l+r)*.5,2),width=round((left+right)/2,4)))
    return rows
def stage(profile):
    return {k:round(float(v),4) for k,v in dict(top=profile[0]['peak'],
        width_top=profile[0]['width'],width_mid=profile[1]['width'],width_base=profile[-1]['width'],
        shoulder_retained=profile[-1]['shoulder']/max(profile[0]['peak'],1),
        spill=profile[-1]['ambient'],asymmetry=abs(profile[-1]['left']-profile[-1]['right'])).items()}
def light_checks(plan,root):
    def load(asset):
        p=root/asset['file']
        require(sha(p)==asset['sha256'],'stale comparison frame')
        return image(p) @ [.2126,.7152,.0722]
    ref=load(plan['ref']);result={}
    if plan['kind']=='fan':
        result['ref']=stage(fan(ref,plan['reference_roi']))
    for key,row in plan['items'].items():
        a=load(row)
        if plan['kind']=='fan':
            profile=fan(a,plan['candidate_roi'])
            metrics=stage(profile)
        elif plan['kind']=='patch':
            require(ref.shape==a.shape,'misaligned patch')
            x,y,w,h=plan['box'];require(0<=x<w<=a.shape[1] and 0<=y<h<=a.shape[0],'patch extent')
            z=a[y:h,x:w];profile=None
            metrics=dict(peak=round(float(z.max()),3),median=round(float(np.median(z)),3),
              mean=round(float(z.mean()),3),p95=round(float(np.percentile(z,95)),3),
              delta=round(float(np.mean(z-ref[y:h,x:w])),3))
        else:
            require(plan['kind']=='line','invalid light test')
            profile=None;metrics=line_test(ref,a,plan['line'])
        require(plan['limits'],'missing project light limits')
        failed=[n for n,(lo,hi) in plan['limits'].items() if not (lo<=metrics[n]<=hi)]
        result[key]=dict(metrics=metrics,profile=profile,failed=failed)
    return result
def run(plan,root):
    if plan.get('purpose')=='profiles':
        require(plan['profiles'] and sorted(plan['profiles'])==sorted(set(plan['required_profiles'])),'missing light tests')
        checks={};issues=[]
        for name,test in plan['profiles'].items():
            require(test['items'] and sorted(test['items'])==sorted(set(test['expected'])),'missing light sample')
            checks[name]=light_checks(test,root)
            for k in test['items']:
                if checks[name][k]['failed']:issues.append(name+' '+k+' '+str(checks[name][k]['failed']))
        return dict(schema='su-profiles/1',status='blocked' if issues else 'technical_pass',
            visual_signoff=False,issues=issues,plan_hash=signature(plan),profiles=checks)
    require(plan['views'] and sorted(plan['views'])==sorted(plan['items']),'missing or duplicate views')
    issues=[];review=[];records={};checks={};used=set()
    for k,row in plan['items'].items():
        p=root/row['scene']
        require(plan['purpose'] in ('preview','finish'),'unknown purpose')
        require(sha(p)==row['sha256'],'scene changed '+k)
        probes=row['probes']
        require(sorted(q['id'] for q in probes)==sorted(set(row['required_probes'])),'seam scope '+k)
        require(probes or row.get('seam_exclusion'),'no seam checks or reason')
        a=inspect(p,plan['roles'],probes)
        records[k]=a;used.update(a['slots'])
        if sorted(a['slots'])!=sorted(row['expected_slots']):issues.append(k+' material coverage')
        if signature(a['lights'])!=row['light_hash'] or len(a['lights'])!=row['light_count']:issues.append(k+' lights changed')
        for n,d in a['lights'].items():
            if d['enabled']!='1' and n not in row.get('allowed_off',[]):issues.append(k+' inactive light '+n)
        if a['geometry_hash']!=row['geometry_hash'] or a['view_hash']!=row['view_hash']:issues.append(k+' camera or mesh changed')
        if a['face_map_hash']!=row['face_map_hash']:issues.append(k+' material assignment changed')
        if signature({n:z['nodes'] for n,z in a['slots'].items()})!=row['bindings']:issues.append(k+' face binding counts changed')
        for n,v in a['slots'].items():
            if v['fingerprint']!=row['finishes'].get(n):issues.append(k+' finish changed '+n)
        issues.extend(k+' '+x for x in a['issues']);review.extend(k+' '+x for x in a['review'])
    if plan['purpose']=='finish' and review:issues.append('unresolved preview items')
    issues.extend('unbound role '+n for n in sorted(set(plan['roles'])-used))
    require(sorted(plan['profiles'])==sorted(set(plan['required_profiles'])),'missing profile region')
    for name,test in plan['profiles'].items():
        require(test['items'] and sorted(test['items'])==sorted(set(test['expected'])),'missing light sample')
        checks[name]=light_checks(test,root)
        for k in test['items']:
            if checks[name][k]['failed']:issues.append(name+' '+k+' '+str(checks[name][k]['failed']))
    return dict(schema='su-coverage/1',status='blocked' if issues else 'technical_pass',issues=issues,
        review=review,visual_signoff=False,plan_hash=signature(plan),records=records,profiles=checks)
def enumerate_scene(file):
    a=inspect(file,{},[],False)
    # Compact index only. Never accept current values as approved quality.
    pin=dict(expected_slots=sorted(a['slots']),light_count=len(a['lights']),light_hash=signature(a['lights']),
        face_map_hash=a['face_map_hash'],geometry_hash=a['geometry_hash'],view_hash=a['view_hash'],
        bindings=signature({n:z['nodes'] for n,z in a['slots'].items()}),
        finishes={n:z['fingerprint'] for n,z in a['slots'].items()},scene=str(file.resolve()),sha256=sha(file))
    return dict(status='inventory_only',visual_signoff=False,unassigned=pin['expected_slots'],observed=pin,
        materials={n:{key:v for key,v in z.items() if key!='nodes'} for n,z in a['slots'].items()},
        issues=a['issues'],alerts=a['alerts'],lights=a['lights'],unused=a['unused'])
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan',type=Path);parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--inventory',action='store_true',help='read a flat .vrscene, list unassigned materials only')
    args=parser.parse_args()
    try:result=enumerate_scene(args.plan) if args.inventory else run(decode(args.plan),args.plan.resolve().parent)
    except (ValueError,KeyError,TypeError,OSError,IndexError,ArithmeticError,AttributeError,struct.error,zlib.error) as exc:
        result=dict(status='blocked',visual_signoff=False,reason=str(exc))
    with args.out.open('x',encoding='utf8') as file:json.dump(result,file,ensure_ascii=False,indent=2,allow_nan=False)
    print(result['status'],result.get('reason',''),len(result.get('issues',[])))
    print('review',len(result.get('review',[])),'first',result.get('issues',[])[:4])
    raise SystemExit(0 if result['status'] in ('technical_pass','inventory_only') else 1)

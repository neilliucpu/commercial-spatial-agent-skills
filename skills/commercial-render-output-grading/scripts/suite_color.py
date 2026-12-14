"""Read-only consistency check for explicitly listed V-Ray SU text exports and display RGB renders.

Requires numpy and Pillow. Only follows SU's named MtlSingleBRDF / BRDFVRayMtl /
TexBitmap chain. A declared node link does not establish visible pixels, UVs on the
object itself, or the appearance of any frame. Unsupported evidence is blocked.
"""
import argparse,hashlib,json,math,re,sys
from pathlib import Path
import numpy as np
from PIL import Image

def require(ok,why):
    if not ok:raise ValueError(why)
def sha(f):
    with Path(f).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()
def decode(p):return json.loads(Path(p).read_text('utf-8-sig'))
def signature(o):
    return hashlib.sha256(json.dumps(o,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
def get(text,kind,name):
    h='\n'+kind+' '+name+' {\n'
    i=text.find(h)
    require(i>=0 and text.find(h,i+len(h))<0,'missing or duplicate '+kind+' '+name)
    j=text.index('\n}',i+len(h))
    return text[i+len(h):j]
def prop(b,k):
    vals=re.findall(r'^  '+re.escape(k)+r'=(.+);$',b,re.M)
    require(len(vals)==1,'no unique value for '+k)
    return vals[0]
def mat(s,name,root):
    require(bool(re.fullmatch(r'[\w.|\-]+',name)),'invalid slot')
    top=get(s,'MtlSingleBRDF',name)
    brdf=get(s,'BRDFVRayMtl',prop(top,'brdf'))
    binding=prop(brdf,'diffuse')
    tex=get(s,'TexBitmap',binding)
    source=prop(tex,'bitmap')
    if '\nRawBitmapBuffer '+source+' {\n' in s:
        bitmap=get(s,'RawBitmapBuffer',source)
        require('  pixels=ListIntHex(' in bitmap,'unsupported embedded texture')
        digest=hashlib.sha256(bitmap.encode('utf8')).hexdigest()
        filename='embedded '+prop(bitmap,'width')+'x'+prop(bitmap,'height')
        bitmap='RawBitmapBuffer '+digest
    else:
        bitmap=get(s,'BitmapBuffer',source)
        file=(root/json.loads(prop(bitmap,'file'))).resolve(strict=True)
        digest=sha(file)
        filename=file.name
        bitmap=bitmap.replace(prop(bitmap,'file'),'ASSET')
    tex=tex.replace('  bitmap='+source+';','  bitmap=ASSET;')
    uv=get(s,'UVWGenChannel',prop(tex,'uvwgen'))
    maps=[name]
    for m in re.finditer(r'\nMtlMulti ([^ \n]+) \{\n  mtls_list=List\(([^)]*)\);',s):
        if name in [k.strip() for k in m[2].split(',')]:maps.append(m[1])
    # Restrict to actual node declarations. This is a link check, not a visibility solver.
    node_count=sum(n[1] in maps and '\n  visible=0;' not in n[0] for n in re.finditer(
        r'\nNode [^ \n]+ \{(?:(?!\n\}).)*?\n  material=([^;\n]+);.*?\n\}',s,re.S))
    require(node_count>0,'unbound material '+name)
    sample=dict(file=filename,texture_sha256=digest,texture_color=prop(tex,'color_mult'),
        reflection=prop(brdf,'reflect'),roughness_mode=prop(brdf,'option_use_roughness'),
        reflection_parameter=prop(brdf,'reflect_glossiness'),bump=prop(brdf,'bump_map'),
        bump_amount=prop(brdf,'bump_amount'),uv=prop(uv,'uvw_transform'))
    # Only constant bump and no auxiliary maps in this implementation. Refuse to
    # silently claim a match if the network has a second bump texture.
    require(re.fullmatch(r'(?:A?Color\([0-9e., +\-]+\)|0(?:\.0+)?)',sample['bump']),'unsupported bump graph')
    sample['fingerprint']=signature([top,brdf,tex,bitmap,uv,sample['texture_sha256']])
    sample['linked_nodes']=node_count
    return sample

def scene(p,names):
    p=Path(p)
    s='\n'+p.read_text('utf-8-sig')
    vfb=get(s,'SettingsVFB','_SettingsVFB')
    layer=prop(vfb,'vfb2_layers')
    require(layer[:1]=="'" and layer[-1:]=="'","unrecognized VFB encoding")
    root=json.loads(layer[1:-1])
    def walk(q,on=True):
        require('class' in q and isinstance(q.get('properties'),dict),'invalid VFB layer')
        enabled=on and q['properties'].get('enable',True)
        if enabled:yield q['class']
        for child in q.get('sub-layers',[]):yield from walk(child,enabled)
    active=list(walk(root))
    fog=re.findall(r'\nEnvironmentFog [^\n ]+ \{\n(.*?)\n\}',s,re.S)
    gi=get(s,'SettingsGI','_SettingsGI')
    view=get(s,'CameraPhysical','_CameraPhysical')
    tone=get(s,'SettingsColorMapping','_SettingsColorMapping')
    return dict(scene_sha256=sha(p),materials={n:mat(s,n,p.parent) for n in names},
      active_vfb_layers=active,lut_layers=sum('lut' in n.lower() for n in active),
      fog_enabled=any(prop(x,'enabled')!='0' for x in fog),dof=prop(view,'use_dof'),
      glare=prop(vfb,'glare_on'),display_srgb=prop(vfb,'display_srgb'),
      shutter=prop(view,'shutter_speed'),white=prop(view,'white_balance'),burn=prop(tone,'bright_mult'),
      gi=[prop(gi,k) for k in ('primary_multiplier','secondary_multiplier','saturation')])

def image(path):
    with Image.open(path) as im:
        require(im.mode in {'RGB','RGBA'},'RGB/RGBA required')
        if im.mode=='RGBA':require(im.getextrema()[3]==(255,255),'nonopaque alpha')
        return np.array(im)[:,:,:3]
def metrics(a):
    a=a.astype(np.float32)
    y=a[:,:,0]*.2126+a[:,:,1]*.7152+a[:,:,2]*.0722
    c=np.ptp(a,axis=2)
    # These are RGB-code diagnostics, not radiance, EV or perceived color difference.
    q=np.percentile(y,[1,5,50,95,99])
    pct=lambda x:round(100*float(np.mean(x)),4)
    return dict(y=[round(float(t),2) for t in q],contrast_90=round(float(q[3]-q[1]),2),
        chroma_rgb=round(float(c.mean()),3),sat_pct=pct(c/np.maximum(a.max(axis=2),1.)),
        dark_pct=pct(y<=5),light_pct=pct(y>=250),max_channel_pct=pct(a.max(axis=2)>=254),
        mean_rgb=[round(float(t),2) for t in a.mean(axis=(0,1))])
def crop_metrics(a,box):
    require(len(box)==4 and all(type(n) in (float,int) and math.isfinite(n) and 0<=n<=1 for n in box),'invalid ROI')
    h,w=a.shape[:2]
    l,t,r,b=[round(v*m) for v,m in zip(box,[w,h,w,h])]
    require(r-l>=3 and b-t>=3,'empty or tiny ROI')
    return metrics(a[t:b,l:r])
def check_mix(plain,strong,final,mix):
    require(plain.shape==strong.shape==final.shape,'output size changed')
    require(type(mix) in (float,int) and 0<mix<1,'mix must be between 0 and 1')
    delta=final.astype(np.float32)-plain
    error=np.abs(delta-(strong.astype(np.float32)-plain)*mix)
    changed=np.count_nonzero(np.any(delta!=0,axis=2))
    require(changed>0,'graded pixels identical to control')
    # For the declared display-RGB blend only. 0%, 100% and final have independent
    # integer quantization, so corner values can differ by one encoded step.
    require(float(error.max())<=1.021,'decoded pixels do not match declared display blend')
    return dict(changed=int(changed),max_error=round(float(error.max()),4),
                mean_change=round(float(np.abs(delta).mean()),4))
def shared_graph(receipt,row):
    # Optional, explicit luminance-preserving input balance before the common look.
    g=receipt['graph']
    t=row.get('trim',1)
    require(type(t) in (int,float) and .5<=t<=1.1 and receipt.get('trim',1)==t,'unexpected trim')
    if t==1:return g
    weights=[.2126,.7152,.0722]
    matrix='colorchannelmixer='+':'.join(f"{'rgb'[i]}{'rgb'[j]}="+f'{((t if i==j else 0)+(1-t)*x):.6f}' for i in range(3) for j,x in enumerate(weights))+','
    require(g.startswith('[0:v]format=gbrp16le,'+matrix+'curves=') and g.count(matrix)==1,'different input balance')
    return g.replace(matrix,'',1)
def provenance(plan,row,receipts):
    for stage,amt in [('plain',0.),('strong',1.),('final',plan['mix'])]:
        receipt=receipts[stage]
        require(receipt['source_sha256']==row['native_sha256'],'grading source changed')
        require(receipt['out_sha256']==row[stage+'_sha256'],'grade output changed')
        require(receipt['curve']==plan['curve'] and receipt['lut_sha256']==plan['lut_sha256'],'curve or LUT mismatch')
        require(receipt['mix']==amt and type(receipt['mix']) in (int,float),'mix mismatch')
        require(signature(shared_graph(receipt,row))==plan['graphs'][stage],'different grade recipe in suite')
    return True
def drift(records,labels):
    errors=[]
    for label in labels:
        groups={}
        for k,item in records.items():
            group=item['materials'][label]['fingerprint']
            groups.setdefault(group,[]).append(k)
        if len(groups)>1:errors.append(dict(slot=label,variants=groups))
    return errors
def shape(plan):
    views=plan['views'];names=plan['same_material']
    require(isinstance(names,list) and names and len(set(names))==len(names),'empty/duplicate materials')
    require(isinstance(views,list) and len(views)>=2 and all(isinstance(n,str) and n for n in views),'need at least two view IDs')
    require(len(views)==len(set(views)) and sorted(views)==sorted(plan['items']),'incomplete/duplicate view list')
    require(plan['mode'] in ('scene','display'),'invalid mode')
    if plan['mode']=='display':
        require(plan['display']=='sRGB' and plan['blend_space']=='encoded_rgb','unsupported display transform')
        require(bool(re.fullmatch('[a-f0-9]{64}',plan['lut_sha256'])),'invalid LUT hash')
    return views,names
def run(plan,root):
    views,names=shape(plan)
    records={};issues=[];observations={}
    display=plan['mode']=='display'
    if display:require(sha(root/plan['lut'])==plan['lut_sha256'],'LUT changed')
    for k in views:
        row=plan['items'][k]
        require(row.get('scene_sha256')==sha(root/row['scene']),'stale scene '+k)
        x=scene(root/row['scene'],names)
        records[k]=x
        if not display:continue
        if x['lut_layers'] or x['display_srgb']!='1':issues.append('source VFB chain '+k)
        require(sha(root/row['render_receipt'])==row['render_receipt_sha256'],'changed render receipt')
        raw=decode(root/row['render_receipt'])
        require(sha(root/row['log'])==raw['verification']['log']['sha256'],'different V-Ray log')
        require(sha(root/row['rgb'])==raw['verification']['artifact']['sha256'],'different raw RGB')
        require(raw['ok'] is True and raw['exit_code']==0 and raw['verification']['status']=='passed','failed V-Ray job')
        eff=raw['verification']['effects_result']
        require(eff['status']=='verified' and eff['sha256']==row['native_sha256'],'different VFB output')
        require(sha(root/row['request'])==row['request_sha256'],'changed render request')
        req=decode(root/row['request'])
        require(req.get('sha256',req.get('scene_sha'))==row['scene_sha256'],'scene and request mismatch')
        argv=req['args']
        require(argv.count('--out')==argv.count('--vrscene')==1,'ambiguous render arguments')
        require(Path(argv[argv.index('--out')+1])==Path(raw['delivery_image']),'mismatched render output path')
        require(Path(argv[argv.index('--vrscene')+1]).stem==Path(raw['delivery_image']).stem==k,'mismatched render ID')
        receipts={stage:decode(root/row[stage+'_receipt']) for stage in ['plain','strong','final']}
        provenance(plan,row,receipts)
        arrays={}
        for stage in ['reference','old','native','plain','strong','final']:
            path=root/row[stage]
            require(sha(path)==row[stage+'_sha256'],'stale '+stage+' '+k)
            arrays[stage]=image(path)
        require(arrays['native'].shape==arrays['final'].shape==arrays['old'].shape,'old/native/final size mismatch '+k)
        require(row['regions'],'supply named comparison regions')
        for stage,arr in arrays.items():
            if stage=='strong':continue
            x[stage]=metrics(arr)
            x[stage]['regions']={n:crop_metrics(arr,box['reference' if stage=='reference' else 'image']) for n,box in row['regions'].items()}
        x['mix_check']=check_mix(arrays['plain'],arrays['strong'],arrays['final'],plan['mix'])
        f,o,r=x['final'],x['old'],x['reference']
        notes=[]
        for metric in ('contrast_90','sat_pct','chroma_rgb'):
            if abs(f[metric]-r[metric])>abs(o[metric]-r[metric]):notes.append(metric+' farther from reference')
        for metric in ('dark_pct','light_pct','max_channel_pct'):
            if f[metric]>o[metric]:notes.append(metric+' increased')
        observations[k]=notes
    issues.extend(drift(records,names))
    return dict(schema='su-color-check/1',status='blocked' if issues else 'technical_pass',visual_signoff=False,
        mode=plan['mode'],plan_sha256=signature(plan),issues=issues,review=observations,records=records)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('plan',type=Path)
    p.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    try:
        report=run(decode(args.plan),args.plan.resolve().parent)
    except (ValueError,KeyError,TypeError,OSError,IndexError,ArithmeticError) as e:
        report=dict(status='blocked',visual_signoff=False,reason=str(e))
    with args.out.open('x',encoding='utf8') as f:json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(report['status'],report.get('reason',''),len(report.get('issues',[])))
    raise SystemExit(0 if report['status']=='technical_pass' else 1)

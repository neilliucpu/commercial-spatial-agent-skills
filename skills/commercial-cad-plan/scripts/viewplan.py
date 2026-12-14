"""Build a read-only offline drawing browser and a machine-readable recheck queue."""
import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote, unquote


def read(path):
    return json.loads(path.read_text('utf-8-sig'))


def need(cond, why):
    if not cond:
        raise ValueError(why)


def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def sheet_id(pg):
    bmp = pg.render(scale=.65)
    try:
        return hashlib.sha256(bytes(bmp.buffer)).hexdigest()
    finally:
        bmp.close()


def calculate(file, out):
    file = file.resolve()
    root = file.parent
    job = read(file)
    fresh = {}

    def source(spec):
        raw = spec['file']
        need(raw and not raw.startswith(('\\', '/')) and not re.match(r'^[A-Za-z]+:', raw), 'Relative local paths only: ' + str(raw))
        p = (root / raw).resolve()
        if p not in fresh:
            fresh[p] = digest(p) if p.is_file() else None
        need(re.fullmatch('[0-9a-f]{64}', spec['sha256']), 'Invalid SHA-256 digest for ' + raw)
        return p, fresh[p] == spec['sha256']

    def locked(spec):
        p, ok = source(spec)
        need(ok, 'Manifest or evidence missing or changed: ' + spec['file'])
        return p

    def link(p):
        need(p.suffix.lower() in {'.pdf', '.html', '.png', '.jpg', '.md', '.json', '.csv', '.dwg', '.dxf'}, 'Unsupported local file type')
        return quote(Path(os.path.relpath(p, out)).as_posix(), safe='/')

    cat = read(locked(job['catalog']))
    reg = read(locked(cat['register']))
    proof = read(locked(job['proof']))
    need(proof['revision'] == reg['revision'] == cat['revision'], 'Revision mismatch across catalog, register, and proof')
    need(cat['register']['sha256'] in proof['files'].values(), 'Setcheck register does not match view catalog')
    need(bool(cat['sets']) and bool(cat['sources']), 'Missing sets or sources in catalog')
    need(cat['default'] in proof['pages'] and cat['proof'] == job['proof']['sha256'], 'Unregistered default page or mismatched proof hash')
    current = {}
    changed = []
    global_reasons = []
    unverified = []
    # Resolve the original, pinned setcheck task before accepting repinned view inputs.
    pfile = locked(job['proof'])
    if job.get('set_task'):
        task = locked(job['set_task'])
    elif proof.get('input_rel'):
        task = (pfile.parent / proof['input_rel']).resolve()
    else:
        task = None
    if task is None or not task.is_file() or digest(task) != proof.get('task'):
        global_reasons.append('Original setcheck task unverified; rerun setcheck at current revision')
    else:
        for filename, expected in proof['files'].items():
            f = (task.parent / filename).resolve()
            if f not in fresh:
                fresh[f] = digest(f) if f.is_file() else None
            if fresh[f] != expected:
                unverified.append(filename)
        if unverified:
            global_reasons.append('Setcheck inputs or bundled assets have changed')
    roles = cat.get('source_roles', {})
    for b, inputs in proof.get('book_hashes', {}).items():
        for kind, expected in inputs.items():
            key = roles.get(b, {}).get(kind)
            if key is None:
                if kind == 'pdf':
                    continue
                matches = [k for k, s in cat['sources'].items() if s['sha256'] == expected]
                if len(matches) == 1:
                    key = matches[0]
            if key not in cat['sources'] or cat['sources'][key]['sha256'] != expected:
                global_reasons.append('Source hash mismatch with setcheck proof: ' + b + '/' + kind)
    if not proof.get('book_hashes'):
        global_reasons.append('Legacy proof lacks book_hashes; rerun setcheck')

    for k, s in cat['sources'].items():
        p, ok = source(s)
        current[k] = fresh[p]
        if not ok:
            changed.append(k)
            if s.get('all'):
                global_reasons.append(k)
    if digest(Path(__file__).resolve().parents[2] / 'commercial-cad-review/scripts/setcheck.py') != proof['checker']:
        global_reasons.append('setcheck.py checker script has changed')
    if digest(Path(__file__)) != cat['planner']:
        global_reasons.append('viewplan.py script has changed')

    assets = {}
    missing = []
    for k, s in cat['assets'].items():
        p, ok = source(s)
        if ok:
            assets[k] = link(p)
        else:
            missing.append(k)
    need(all(s.get('all') or any(k in v['sources'] for v in cat['views']) for k, s in cat['sources'].items()), 'Unbound source not referenced by any view')
    sheets = {s['id']: s for s in reg['sheets']}
    ids = set(sheets)
    need(ids == set(proof['pages']) and len(sheets) == len(reg['sheets']) == reg['counts']['sheets'], 'Register and proof sheet mismatch')
    need(set(cat['pages']) <= ids, 'Unregistered page entries in catalog')
    views = {v['id']: v for v in cat['views']}
    need(len(views) == len(cat['views']) == cat['view_count'] and all(views), 'Missing or duplicate view IDs')

    pages = {}
    queue = []
    affected = {}
    notices = {k: [] for k in ids}
    edges = {k: [] for k in ids}
    for item in proof['links']:
        x, y = item['source'], item['target']
        edges[x].append([y, item['tag'], item['ok']])
        if not item['ok']:
            notices[x].append('Callout pending check: ' + item['tag'] + ' -> ' + y)
    for t in proof['chains']:
        if not t['geometry_ok']:
            notices[t['sheet']].append(t['id'] + ' endpoints or gaps require check')
        delta = t['block_label_delta']
        if delta:
            notices[t['sheet']].append('%s segment label sum delta %+.3g mm' % (t['id'], delta))
    for t in proof['repeat']:
        if not t['ok']:
            for group in reg['repeat']:
                if t['id'] == group['id']:
                    for k in group['sheets']:
                        notices[k].append('Cross-sheet mismatch: ' + t['id'])
    for k, msg in proof['issues']:
        if k in ids and not msg.startswith('Callout missing source or target sheet'):
            notices[k].append(msg)

    physical = set()
    pdfbooks = {}
    binding_errors = []
    bad_pages = set()

    def binding_error(k, msg):
        binding_errors.append(k + ' ' + msg)
        notices[k].append(msg)
        bad_pages.add(k)

    # Check the actual assembled PDF. Sequence and asset names cannot prove page identity.
    import pypdfium2 as pdfium

    for k, sheet in sheets.items():
        pg = proof['pages'][k]
        cfg = cat['pages'].get(k, {})
        if not pg['ref'] or cfg.get('pdf') not in assets:
            continue
        spec = cat['assets'][cfg['pdf']]
        sig = spec['sha256']
        num = cfg.get('page')
        need(Path(spec['file']).suffix.lower() == '.pdf', k + ' invalid PDF asset type')
        if sig not in pdfbooks:
            pdfbooks[sig] = pdfium.PdfDocument(str(locked(spec)))
        book = pdfbooks[sig]
        if type(num) != int or not 1 <= num <= len(book):
            binding_error(k, 'PDF page number out of range')
            continue
        addr = (sig, num)
        if addr in physical:
            raise ValueError('Duplicate PDF page binding on ' + k)
        physical.add(addr)
        if not pg.get('print_id'):
            binding_error(k, 'Legacy proof missing print_id fingerprint')
        else:
            page = book[num - 1]
            try:
                if sheet_id(page) != pg['print_id']:
                    binding_error(k, 'Bound PDF page raster mismatches verified single sheet')
            finally:
                page.close()
    for h in pdfbooks.values():
        h.close()

    for k, s in sheets.items():
        actual = proof['pages'][k]
        cfg = cat['pages'].get(k, {})
        if actual['ref']:
            need(cfg.get('pdf') and type(cfg.get('page')) == int and cfg['page'] > 0, k + ' missing PDF binding')
        if not actual['ref']:
            need(not cfg.get('pdf') and not cfg.get('image'), 'Missing register sheet must not bind fake assets: ' + k)
        for kind in ('pdf', 'image'):
            if cfg.get(kind):
                need(cfg[kind] in cat['assets'], k + ' unregistered asset')
                if cfg[kind] in missing:
                    notices[k].append('Deliverable missing or revised: ' + cfg[kind])
        pages[k] = dict(
            title=s['title'],
            number=s.get('number', ''),
            actual=actual['ref'],
            notes=cfg.get('notes', []),
            pdf=None if k in bad_pages else assets.get(cfg.get('pdf')),
            page=cfg.get('page'),
            image=assets.get(cfg.get('image')),
            notices=notices[k],
            links=edges[k],
            views=[],
            status=actual['status'],
            dirty=[],
        )

    seen = set()

    def visit(k):
        need(k in views and k not in seen, 'Missing or cyclic view dependency: ' + k)
        if k in affected:
            return affected[k]
        seen.add(k)
        v = views[k]
        ds = v['sources']
        ps = v['on']
        deps = v.get('via', [])
        need(
            v['label'].strip()
            and v['path']
            and all(v['path'])
            and (ds or deps)
            and set(ds) <= set(current)
            and ps
            and set(ps) <= ids
            and len(ps) == len(set(ps)),
            k + ' incomplete view placement or sources',
        )
        reasons = set(global_reasons) | set(ds).intersection(changed)
        for d in deps:
            reasons.update(visit(d))
        seen.remove(k)
        affected[k] = sorted(reasons)
        for sheet in ps:
            pages[sheet]['views'].append(k)
            pages[sheet]['dirty'].extend(sorted(reasons))
        return affected[k]

    for k in views:
        visit(k)
    for k, pg in pages.items():
        if pg['dirty']:
            for key in pg['views']:
                for same in views[key]['on']:
                    if same != k:
                        pages[same]['notices'].append('Shared-view sheet requires recheck: ' + k)

    for k, pg in pages.items():
        need(pg['views'], k + ' has no associated views')
        pg['dirty'] = sorted(set(pg['dirty']))
        if not pg['actual']:
            pg['status'] = 'unmatched'
        elif pg['dirty']:
            pg['status'] = 'recheck_required'
        elif pg['status'] == 'matched' and pg['notices']:
            pg['status'] = 'needs_review'
        if pg['status'] != 'matched':
            queue.append(dict(
                sheet=k,
                state=pg['status'],
                views=pg['views'],
                changed=pg['dirty'],
                checks=pg['notices'],
                preserve=pg['notes'],
            ))

    sets = {}
    defects = list(binding_errors)
    for name, item in cat['sets'].items():
        want = item['expected']
        bound = item['bound']
        need(len(want) == len(set(want)) and set(want) <= ids and want and len(bound) == len(set(bound)), name + ' invalid issue set')
        if item.get('full'):
            need(set(want) == ids, 'Full set is missing sheets from register')
        for k in bound:
            if k not in ids or not pages[k]['actual'] or not pages[k]['pdf']:
                defects.append(name + ' missing valid output for ' + k)
        diff = [k for k in want if k not in bound]
        extra = sorted(set(bound) - set(want))
        if diff or extra or [k for k in want if k in bound] != bound:
            defects.append(name + ' register, order, or output mismatch')
        sets[name] = dict(expected=want, bound=bound, missing=diff, extra=extra)
    need(any(t.get('full') for t in cat['sets'].values()), 'At least one full master set is required')
    # Previews are independent of the print-page check, and never grant sign-off.
    note_index = {code: [k for k, pg in pages.items() if any(t[0].startswith(code) for t in pg['notes'])] for code in ('S', 'D', 'H')}
    return dict(
        note_index=note_index,
        title=cat['title'],
        revision=cat['revision'],
        default=cat['default'],
        intro=cat['intro'],
        nav=[(name, assets[key]) for name, key in cat['nav'] if key in assets],
        pages=pages,
        views=views,
        evidence=dict(catalog=job['catalog']['sha256'], proof=job['proof']['sha256'], job=digest(file), planner=digest(Path(__file__))),
        changed=changed,
        global_reasons=global_reasons,
        missing_assets=missing,
        recheck=queue,
        sets=sets,
        scope_errors=defects,
        unverified_files=unverified,
        view_changes={k: v for k, v in affected.items() if v},
        sources=current,
        review_open=bool(any(note_index.values()) or queue or missing or defects or changed or global_reasons or not proof['ok']),
        release=False,
    )


HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';script-src 'unsafe-inline';img-src 'self' file: data:"><title>Local Drawing Workbench</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#182e3c;background:#edf1f3;font:14px/1.55 system-ui,-apple-system,sans-serif}header{display:flex;align-items:center;justify-content:space-between;background:#12303d;color:white;min-height:64px;padding:12px 25px;gap:12px;flex-wrap:wrap}header b{font-size:18px;margin-right:20px;letter-spacing:1px}a,button,input,select{font:inherit}a{text-decoration:none;color:#00665e}header a{display:inline-block;color:#e7f1f5;border-bottom:1px solid #699c9f;margin:4px 10px}header span{font-size:12px;color:#a3c9cc}
main{display:grid;grid-template-columns:315px minmax(0,1fr);height:calc(100dvh - 65px)}aside{overflow:auto;background:#fbfcfd;border-right:1px solid #ccd7db}nav{position:sticky;top:0;padding:19px 16px 13px;border-bottom:1px solid #dce6e7;background:#fff;z-index:1}input,select{padding:8px 9px;border:1px solid #bbcdd1;min-width:0;border-radius:5px;background:white;color:inherit}input{width:100%;margin-bottom:8px}select{max-width:100%;font-size:13px}nav div{display:flex;gap:6px}#count{font-size:12px;color:#516675;margin-top:10px}#tree{padding:10px 10px 50px}summary{cursor:pointer;font-weight:bold;padding:7px 4px;color:#385462}details details{margin-left:11px;border-left:1px solid #d6e3e3;padding-left:6px}
button{border:0;border-radius:5px;background:#e1eded;color:#105b58;cursor:pointer;padding:7px 11px}button:hover,button:focus{background:#cce3e5}#tree button{display:flex;align-items:center;gap:7px;width:100%;text-align:left;background:none;color:#314852;padding:7px;font-size:13px}#tree button:hover{background:#edf4f4}#tree button.active{background:#0a6766;color:white}#tree button b{font:600 12px Consolas;opacity:.85}i{display:inline-block;width:7px;height:7px;border-radius:50%;background:#b36622;flex:none}i.good{background:#4aab91}i.missing{background:#c04840}#tree small{margin-left:auto;opacity:.92;flex:none}
article{padding:19px 24px 45px;overflow:auto}h2{margin:4px 0 8px;font-size:21px;line-height:1.38}h3{font-size:14px;margin:0 0 8px}.top,.row{display:flex;flex-wrap:wrap;align-items:center;gap:10px}.top{justify-content:space-between;margin-bottom:10px}.sub{font-size:12px;color:#54717b}.top a{background:#006b65;color:#fff;border-radius:5px;padding:8px 14px}.screen{display:flex;justify-content:center;align-items:flex-start;overflow:auto;background:#dbe3e7;border:1px solid #d2dcdf;border-radius:6px;padding:8px;max-height:73vh}.screen img{display:block;max-width:100%;max-height:63vh;cursor:zoom-in;box-shadow:0 1px 5px #16263427}.screen.zoom{justify-content:flex-start}.zoom img{max-width:none;max-height:none;width:1800px;cursor:zoom-out}.absent{padding:45px;background:white;border-left:4px solid #ba5d38;font-size:16px}.row button{font-size:13px;background:#ecf3f4}.row button:hover{background:#d3e7e7}.split{display:grid;grid-template-columns:1.12fr 1fr;gap:12px}section{background:white;padding:15px 17px;margin-top:12px;border-radius:5px;overflow-wrap:anywhere}section div+div{margin-top:6px}.tag{display:inline-block;background:#fcf0dd;color:#994c19;font-size:12px;padding:3px 8px;border-radius:4px}.note{padding:8px 1px;border-top:1px solid #dde5e9}.note b{color:#086d69}#board small{color:#647c87}.warn{color:#a04c27}.foot{color:#506674;font-size:12px;margin:14px 0}.foot a{border-bottom:1px solid}
@media(max-width:860px){main{display:block;height:auto}aside{max-height:42vh}article{padding:14px}.split{grid-template-columns:1fr}header{padding:10px 14px}header a{margin:2px 7px 2px 0}.screen img{max-height:none}.screen.zoom img{width:1300px}}
</style></head>
<body><header><div><b id="title"></b><span id="rev"></span></div><div id="nav"></div></header>
<main><aside><nav><input type="search" id="find" aria-label="Search sheets" placeholder="Sheet no., room, component, or margin note"><div><select id="set" aria-label="Drawing set"></select><select id="status" aria-label="Status"><option value="all">All statuses</option><option value="open">Action required</option><option value="unmatched">unmatched</option><option value="recheck_required">recheck_required</option><option value="matched">matched</option><option value="S">Design Review S</option><option value="D">Dimension Variance D</option><option value="H">Data Gap H</option></select></div><div id="count"></div></nav><div id="tree"></div></aside><article id="board"></article></main>
<script>
const D=DATA_HERE,$=x=>document.getElementById(x),E=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const P=D.pages,V=D.views,ok='matched';let current=D.default,selectedView=null;const expansion=new Map();
$('title').textContent=document.title=D.title;$('rev').textContent=D.revision;
$('nav').innerHTML=D.nav.map(([n,u])=>'<a href="'+E(u)+'">'+E(n)+'</a>').join('');
$('set').innerHTML=Object.keys(D.sets).map(n=>'<option>'+E(n)+'</option>').join('');
function tree(){
 let needle=$('find').value.toLowerCase().trim(),st=$('status').value,all=D.sets[$('set').value].expected,seen=new Set(),groups=new Map();
 for(let [id,v] of Object.entries(V)) for(let k of v.on){
  let p=P[k];if(!all.includes(k))continue;
  if(/^[SDH]$/.test(st)){if(!p.notes.some(a=>a[0].startsWith(st)))continue}
  else if(st==='unmatched'){if(p.actual)continue}
  else if(st==='recheck_required'){if(!p.dirty.length)continue}
  else if(st==='open'?p.status===ok:st!=='all'&&st!==p.status)continue;
  if(needle&&![k,id,p.title,p.number,v.path,v.label,v.sources,p.notes.flat(),p.notices].flat().join(' ').toLowerCase().includes(needle))continue;
  seen.add(k);let g=groups;for(let s of v.path){if(!g.has(s))g.set(s,new Map());g=g.get(s)}
  let tag=p.status===ok?'':!p.actual?(p.dirty.length?'missing·recheck':'missing'):p.dirty.length?'recheck':'review';
  g.set(JSON.stringify([id,k]),'<button data-vid="'+E(id)+'" data-k="'+E(k)+'" class="'+(k===current&&id===selectedView?'active':'')+'"><i class="'+(tag?(p.actual?'':'missing'):'good')+'"></i><b>'+E(k)+'</b>'+E(v.label)+'<small>'+tag+'</small></button>');
 }
 function show(g,parent=''){return [...g].map(([n,c])=>{
  if(typeof c==='string')return c;
  const path=parent+'/'+n,body=show(c,path);
  const opened=needle||body.includes('class="active"')||(expansion.has(path)?expansion.get(path):c.size<=18);
  return '<details data-path="'+E(path)+'" '+(opened?'open':'')+'><summary>'+E(n)+'</summary>'+body+'</details>'
 }).join('')}
 $('tree').innerHTML=show(groups)||'<p>No matching views</p>';
 $('count').textContent=seen.size+' / '+all.length+' sheets · '+[...seen].filter(k=>P[k].status!==ok).length+' pending review';
 $('tree').querySelectorAll('details').forEach(el=>el.ontoggle=()=>{if(!needle&&el.isConnected)expansion.set(el.dataset.path,el.open)});
 $('tree').querySelectorAll('button').forEach(b=>b.onclick=()=>openPage(b.dataset.k,false,b.dataset.vid))
}
function openPage(k,reset,vid){
 if(!P[k])return;current=k;selectedView=vid||P[k].views[0];if(reset){$('find').value='';$('status').selectedIndex=0;$('set').selectedIndex=0}
 let p=P[k],n=p.notes,links=p.links.map(([to,t,o])=>'<button data-go="'+E(to)+'">'+E(t)+' → '+E(to)+(o?'':' (pending)')+'</button>').join(''),
 img=p.image?'<div class="screen"><img src="'+E(p.image)+'" alt="'+E(p.title)+'" title="Click to zoom"></div>':'<div class="absent">'+(p.actual?'Preview pending update; inspect original file.':'Sheet not matched in this package; verify source files and export scope.')+'</div>';
 $('board').innerHTML='<div class="top"><div><div class="sub">'+E(p.views.map(x=>V[x].path.join('  /  ')).filter((x,i,a)=>a.indexOf(x)==i).join(' · '))+'</div><h2>'+E(k)+'  '+E(p.title)+(p.views.length>1?' · '+E(V[selectedView].label):'')+'</h2><div class="row"><span class="tag">'+E(p.status)+'</span>'+([...new Set(n.map(a=>String(a[0]).slice(0,1)).filter(c=>'SDH'.includes(c)))].map(c=>'<span class="sub">'+({S:'Design Review',D:'Dimension Variance',H:'Data Gap'})[c]+'</span>').join(''))+'<span class="sub">'+(p.actual?'Source '+E(p.actual):'Register only')+(p.number&&k!==p.number?' · Orig No. '+E(p.number):'')+(p.page?' · PDF p.'+p.page:'')+'</span></div></div>'+(p.pdf?'<a href="'+E(p.pdf)+'#page='+p.page+'">Open PDF Page ↗</a>':'')+'</div>'+img+
 (links?'<section><h3>Linked Sheets</h3><div class="row">'+links+'</div></section>':'')+
 '<div class="split"><section><h3>Margin Notes</h3>'+n.map(a=>'<div class="note"><b>'+E(a.slice(0,2).join('  '))+'</b><div>'+a.slice(2).map(E).join('<br>')+'</div></div>').join('')+(!n.length?'No margin notes registered for this sheet.':'')+'</section><section><h3>Verification & Sources</h3>'+
 (p.dirty.length?'<div class="warn">Prior check invalidated: '+E(p.dirty.join(', '))+'</div>':'')+
 p.notices.map(t=>'<div class="warn">'+E(t)+'</div>').join('')+
 p.views.map(id=>'<div class="note"><b>'+E(V[id].label)+'</b><br><small>'+E([id,...V[id].sources,...(V[id].via||[])].join(' · '))+'</small></div>').join('')+'</section></div><div class="foot">'+E(D.intro)+'  <a href="state.json">Verification Data</a></div>';
 $('board').querySelectorAll('button').forEach(b=>b.onclick=()=>{const id=P[b.dataset.go].views.find(id=>V[id].jump&&b.textContent.startsWith(V[id].jump));openPage(b.dataset.go,true,id)});
 const im=$('board').querySelector('img');if(im)im.onclick=()=>im.parentNode.classList.toggle('zoom');
 $('board').scrollTop=0;tree();if(reset){const node=$('tree').querySelector('.active');let t=node;while(t){if(t.tagName==='DETAILS')t.open=true;t=t.parentElement}node?.scrollIntoView({block:'nearest'});}
}
for(let k of ['find','set','status'])$(k).oninput=tree;openPage(current,true);
</script></body></html>"""

if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('viewplan <view_task.json> <new_dir>')
    out = Path(sys.argv[2]).resolve()
    data = calculate(Path(sys.argv[1]), out)
    need(data['default'] in data['pages'], 'Default home page is not in pages')
    out.mkdir(parents=True, exist_ok=False)
    (out / 'state.json').write_text(json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False), 'utf8')
    if read(Path(sys.argv[1])).get('embed'):
        for pg in data['pages'].values():
            if not pg.get('image'):
                continue
            pic = (out / unquote(pg['image'])).resolve()
            need(pic.suffix.lower() in ('.png', '.jpg'), 'Only PNG or JPG images can be embedded')
            pg['image'] = 'data:image/' + ('png' if pic.suffix.lower() == '.png' else 'jpeg') + ';base64,' + base64.b64encode(pic.read_bytes()).decode('ascii')
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    (out / 'index.html').write_text(HTML.replace('DATA_HERE', raw), 'utf8')
    print(len(data['pages']), 'sheets', len(data['views']), 'views', len(data['recheck']), 'recheck', len(data['view_changes']), 'views_affected')
    if data['review_open']:
        raise SystemExit(2)

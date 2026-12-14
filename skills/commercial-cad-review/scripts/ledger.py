"""Expand independent scope and compute every result again on resume. Never issues a drawing."""
import argparse
from collections import Counter, defaultdict
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
BOOK = HERE.parent / 'references/checks.json'

FALLBACK_HTML = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Drawing Review Ledger</title>
<style>
*{box-sizing:border-box}body{background:#f4f4ef;color:#183431;margin:0;font:15px/1.6 system-ui,-apple-system,sans-serif}main{max-width:1340px;margin:auto;padding:28px}header{background:#143d3a;color:#f4f4e9;padding:24px 32px}header p{margin:4px 0;color:#beddd4}h1{margin:0;font-size:clamp(20px,3vw,32px)}h2{font-size:18px}#counts{display:flex;flex-wrap:wrap;gap:7px;margin:18px 0}button,select,input{font:inherit;border:1px solid #becdc5;background:white;padding:7px 13px;border-radius:4px;color:inherit;max-width:100%}button{cursor:pointer}button:hover,button.sel{background:#146c62;color:white}#bar{position:sticky;top:0;background:#f4f4ef;padding:10px 0;display:flex;flex-wrap:wrap;gap:8px;align-items:center}input{flex:1;min-width:210px}.table{overflow:auto;background:white}table{width:100%;border-collapse:collapse;font-size:14px;text-align:left;table-layout:fixed;min-width:870px}td,th{padding:10px 13px;vertical-align:top;border-bottom:1px solid #e1e5de;word-wrap:break-word}th{background:#d9e6df}small{display:block;color:#5b736c;font-size:12px}.issue{color:#a7391e}.pending,.unverified{color:#936012}.pass{color:#16776a}#top div{display:flex;gap:10px;align-items:baseline;padding:7px 0;border-bottom:1px solid #d9e1da}#top button{flex-shrink:0}#top span{flex:1}footer{margin-top:22px;color:#546964}summary{cursor:pointer}details{margin:16px 0}
</style><main><header><p>Commercial Interior / Construction Drawing Audit</p><h1 id="title"></h1><p id="status"></p></header>
<section id="counts"></section><h2>Priority Items</h2><p id="hint"></p><div id="top"></div>
<details><summary>Summary by Topic &amp; Status</summary><div id="groups" class="table"></div></details>
<div id="bar"><select id="s" aria-label="Filter status"></select><select id="g" aria-label="Filter topic"></select><input id="q" placeholder="Filter by sheet, room, object, or clause"><button id="clear">Reset</button><span id="num"></span></div>
<div class="table"><table><thead><tr><th style="width:13%">Status &amp; Location</th><th style="width:26%">Requirement &amp; Basis</th><th style="width:32%">Observed / Gap</th><th>Action &amp; Audit Ref</th></tr></thead><tbody id="body"></tbody></table></div>
<footer id="foot"></footer></main>
<script type="application/json" id="data">@@DATA@@</script><script>
const $=id=>document.getElementById(id),r=JSON.parse($('data').textContent),esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),states=['issue','unverified','pending','pass','na'],topics=Object.keys(r.groups),rows=r.rows.sort((a,b)=>states.indexOf(a.status)-states.indexOf(b.status)||a.priority.localeCompare(b.priority));
$('title').textContent=r.revision;
if(r.groups['Motion Clearance'])$('hint').textContent='Issues are counted per affected object. Motion tests reflect given trial conditions only and do not certify code compliance.';
$('status').textContent=r.status+' · '+r.total+' checks ('+r.remaining.length+' unverified or pending). Read-only review.';
$('foot').textContent=r.version+' / run '+r.run.slice(0,16)+' / Valid only for the registered revision; never grants construction sign-off.';
function select(state='',group=''){$('s').value=state;$('g').value=group;$('q').value='';draw()}
for(let [id,arr,label] of [['s',states,'All statuses'],['g',topics,'All topics']]){let o=$(id);o.add(new Option(label,''));arr.forEach(a=>o.add(new Option(a,a)));o.onchange=draw}
for(let a of ['',...states]){let b=document.createElement('button');b.textContent=(a||'all')+' '+(a?r.counts[a]||0:r.total);b.onclick=()=>select(a);b.dataset.state=a;$('counts').append(b)}
let priorities=new Map;for(let x of rows)if(['issue','unverified'].includes(x.status)){let key=x.group+x.status;if(!priorities.has(key))priorities.set(key,[]);priorities.get(key).push(x)}
for(let list of [...priorities.values()].slice(0,10)){
 let x=list[0],d=document.createElement('div'),b=document.createElement('button'),v=document.createElement('span');b.textContent=x.group+' · '+x.status+' '+list.length;b.onclick=()=>{select(x.status,x.group);$('bar').scrollIntoView()};v.textContent=(list.length>1?'e.g. ':'')+x.location+' '+x.actual+' -> '+x.fix;d.append(b,v);$('top').append(d)}
if(!priorities.size)$('top').textContent=r.remaining.length?'Pending items remain; expand by topic below.':'No issues reported within registered scope.';
$('groups').innerHTML='<table><tr><th>Topic</th>'+states.map(x=>'<th>'+x+'</th>').join('')+'</tr>'+topics.map(t=>'<tr><td>'+esc(t)+'</td>'+states.map(a=>'<td>'+(r.groups[t][a]||0)+'</td>').join('')+'</tr>').join('')+'</table>';
function draw(){let st=$('s').value,gr=$('g').value,t=$('q').value.toLowerCase();document.querySelectorAll('#counts button').forEach(b=>b.classList.toggle('sel',b.dataset.state===st));
let a=rows.filter(x=>(!st||x.status===st)&&(!gr||x.group===gr)&&Object.values(x).join(' ').toLowerCase().includes(t));$('num').textContent=a.length+' items';
$('body').innerHTML=a.map(x=>'<tr><td><b class="'+esc(x.status)+'">'+esc(x.status)+'</b> · '+esc(x.group)+'<br>'+esc(x.location)+'</td><td>'+esc(x.expect)+'<small>'+esc(x.basis)+'</small></td><td>'+esc(x.actual||'Not yet inspected')+'<small>'+esc(x.ref)+'</small></td><td>'+esc(x.status==='pass'?'Verified':x.fix)+'<small>'+esc(x.id)+'</small></td></tr>').join('')}
$('q').oninput=draw;$('clear').onclick=()=>select();select()
</script></html>"""


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def unique(pairs):
    d = dict(pairs)
    require(len(d) == len(pairs), 'Duplicate key in JSON')
    return d


def read(p):
    return json.loads(p.read_text('utf-8-sig'), object_pairs_hook=unique)


def hashfile(p):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else 'MISSING'


def sig(x):
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf8')).hexdigest()


def emit(p, x):
    q = p.with_suffix(p.suffix + '.tmp')
    q.write_text(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, indent=2), 'utf8')
    os.replace(q, p)


def ids(seq):
    require(isinstance(seq, list) and all(isinstance(x, str) and x.strip() and '/' not in x for x in seq) and len(seq) == len(set(seq)), 'Empty, invalid, or duplicate IDs')
    return seq


class Ledger:
    def __init__(self, j, root):
        self.j = j
        self.root = root
        self.rows = {}
        self.files = {}
        self.book = read(BOOK)
        require(j['revision'].strip() and j['basis'].strip(), 'Missing revision or basis')
        for f in [Path(__file__), HERE / 'audit.py', HERE / 'inspect_set.py', BOOK]:
            self.files[f.name] = hashfile(f)
        self.path = self.pin('drawing')
        if j.get('original'):
            self.pin('original')
            log = self.path.parent / 'native.log'
            self.files['native.log'] = hashfile(log)
            text = log.read_text('utf8') if log.is_file() else ''
            match = re.search(r'Total errors found\s+(\d+)\s+fixed\s+(\d+)', text)
            handles = sorted(set(re.findall(r'AcDb\w+\([A-Fa-f0-9]+\)', text)))
            self.add(
                'native/audit',
                'set',
                'As-Built',
                'Native AUDIT reports zero errors',
                'Inspect native.log for duplicate handles, check per entity, and audit xrefs/proxies separately',
                ('pass' if match[1] == match[2] == '0' else 'issue') if match else 'unverified',
                (f'Copy AUDIT found {match[1]}, fixed {match[2]}; objects ' + ' '.join(handles[:12])) if match else 'Readback log requires inspection',
                'native.log',
            )
        self.reg = self.data('register') if j.get('register') else {}
        self.c = self.data('contract') if j.get('contract') else {}
        if self.c:
            require(self.c['revision'] == j['revision'], 'Contract revision mismatch')
        if self.reg:
            require(self.reg['revision'] == j['revision'] and self.reg['basis'].strip(), 'Register missing basis or revision mismatch')
            for key in ['sheet', 'room', 'door', 'rcp']:
                ids(self.reg[key])
            require(self.reg['sheet'] and set(self.reg['rcp']) <= set(self.reg['sheet']), 'Empty sheet list or unknown rcp sheet ID')
        self.targets = {k: self.reg.get(k, []) for k in ['sheet', 'room', 'door', 'rcp']}
        self.targets.update(project=['set'], dimension=[])

    def pin(self, key):
        obj = self.j[key]
        p = (self.root / obj['file']).resolve()
        self.files[key] = hashfile(p)
        require(p.is_file() and self.files[key] == obj['sha256'], 'Input missing or modified: ' + key)
        return p

    def data(self, key):
        return read(self.pin(key))

    def add(self, k, loc, group, expect, fix, status='pending', actual='', ref='', priority='B', basis=''):
        require(k not in self.rows and status in ('pending', 'pass', 'issue', 'unverified', 'na'), 'Duplicate check ID or invalid status: ' + k)
        self.rows[k] = dict(
            id=k,
            location=loc,
            group=group,
            expect=expect,
            fix=fix,
            status=status,
            actual=str(actual),
            ref=ref,
            priority=priority,
            basis=basis or self.j['basis'],
        )

    def freeze(self):
        from inspect_set import inspect

        inspect(self)
        if not self.reg or not self.c:
            self.add('missing/register', 'set', 'Scope', 'Independent sheet register and contract spec', 'Obtain brief and expected sheet list; supply matching independent specs', 'unverified', 'Inventory only; cannot prove completeness', 'Intake', 'A')
        for group, targets in self.targets.items():
            if not targets and group != 'rcp':
                self.add('scope/' + group, 'set', 'Scope', 'Verify expected scope for ' + group, 'Supply independent list or formal exclusion basis')
            for loc in targets:
                for code, (topic, expect, fix) in self.book[group].items():
                    k = '/'.join((group, loc, code))
                    if k not in self.rows:
                        self.add(k, loc, topic, expect, fix, basis=self.book['version'] + ' · ' + self.j['basis'])
        for r in self.reg.get('extra', []):
            targets = self.targets[r['target']]
            require(targets and all(r[a].strip() for a in ['id', 'group', 'basis', 'expect', 'fix']), 'Extra check missing targets or required fields')
            for loc in targets:
                self.add('extra/' + loc + '/' + r['id'], loc, r['group'], r['expect'], r['fix'], basis=r['basis'])
        self.fingerprint = sig([self.j, self.files, self.rows])
        require(self.rows, 'Empty check ledger')

    def apply(self, records):
        seen = set()
        proofs = set()
        for e in records:
            k = e['id']
            require(k in self.rows and k not in seen, 'Unknown, duplicate, or parent check ID: ' + k)
            seen.add(k)
            r = self.rows[k]
            require(
                r['status'] == 'pending'
                or (r['status'] == 'unverified' and k.startswith(('room/', 'ratio/', 'hold/', 'teaching/', 'height/', 'frame/', 'pdf/', 'paper-scale/', 'motion/'))),
                'Cannot manually override automated result: ' + k,
            )
            if r['status'] == 'unverified':
                require(e['status'] != 'na' and e.get('reason', '').strip(), 'Resolving an unverified item requires a reason')
            require(e['run'] == self.fingerprint and e['location'] == r['location'], 'Run fingerprint or location mismatch: ' + k)
            require(e['status'] in ['pass', 'issue', 'unverified', 'na'], 'Invalid entry status')
            for f in ('actual', 'basis', 'locator', 'reviewer'):
                require(
                    isinstance(e.get(f), str)
                    and e[f].strip().lower() not in ('', 'ok', 'pass', 'checked', 'none', 'na', 'pending', 'ditto', '-', 'n/a'),
                    'Missing concrete record for field: ' + f,
                )
            if e['status'] != 'pass':
                require(e.get('reason', '').strip(), 'Non-pass entry requires reason')
            if k in ('project/set/scope', 'project/set/applicability'):
                require(e['status'] != 'na', 'Scope and applicability cannot be marked na')
            p = (self.root / e['evidence']).resolve()
            require(p.is_file() and p.stat().st_size > 0 and hashfile(p) == e['sha256'], 'Evidence file missing or modified: ' + k)
            require((e['sha256'], e['locator']) not in proofs, 'Duplicate (sha256, locator) evidence pair; specify distinct object/locator')
            proofs.add((e['sha256'], e['locator']))
            r.update(
                status=e['status'],
                actual=e['actual'] + ' ' + e.get('reason', ''),
                basis=e['basis'],
                ref=p.name + ' · ' + e['locator'] + ' · ' + e['reviewer'],
            )

    def summarize(self):
        rows = list(self.rows.values())
        groups = defaultdict(Counter)
        counts = Counter(r['status'] for r in rows)
        for r in rows:
            groups[r['group']][r['status']] += 1
        remaining = [r['id'] for r in rows if r['status'] in ('unverified', 'pending')]
        status = 'Check incomplete' if remaining else 'Completed with issues' if counts['issue'] else 'Verified within registered scope'
        return dict(
            revision=self.j['revision'],
            run=self.fingerprint,
            version=self.book['version'],
            status=status,
            total=len(rows),
            counts=dict(counts),
            groups=groups,
            remaining=remaining,
            release=False,
            rows=rows,
        )


def report(out, r):
    tpl_path = HERE.parent / 'references/report.html'
    tpl = tpl_path.read_text('utf8') if tpl_path.is_file() else FALLBACK_HTML
    emit(out / 'report.html', tpl.replace('@@DATA@@', json.dumps(r, ensure_ascii=False).replace('<', r'\u003c')))
    emit(out / 'summary.json', r)
    tasks = [
        dict(id=x['id'], location=x['location'], run=r['run'], expect=x['expect'], status='', actual='', basis='', evidence='', sha256='', locator='', reviewer='', reason='')
        for x in r['rows']
        if x['status'] == 'pending'
        or (x['status'] == 'unverified' and x['id'].startswith(('room/', 'ratio/', 'hold/', 'teaching/', 'height/', 'frame/', 'pdf/', 'paper-scale/', 'motion/')))
    ]
    emit(out / 'pending.json', tasks)
    emit(out / 'next.json', tasks[:5])


def extract(src, out):
    """Non-interactive readback of a local DWG copy. Never save back or repair."""
    import subprocess
    import tempfile

    exe_cfg = os.environ.get('ACCORECONSOLE', 'accoreconsole.exe')
    exe = Path(exe_cfg) if Path(exe_cfg).is_file() else (Path(w) if (w := shutil.which(exe_cfg)) else None)
    if exe is None:
        return None
    require(not out.exists(), 'Use a new audit directory; never overwrite history')
    with tempfile.TemporaryDirectory(prefix='cadcheck-') as tmp:
        t = Path(tmp)
        shutil.copyfile(src, t / 'source.dwg')
        (t / 'read.scr').write_text('(setvar "FILEDIA" 0)\n_.AUDIT\n_N\n_.DXFOUT\ncold.dxf\n16\n(princ "\\nCAD_READ_DONE\\n")\n_.QUIT\n_Y\n\n', 'ascii')
        r = subprocess.run(
            [str(exe), '/i', str(t / 'source.dwg'), '/s', str(t / 'read.scr'), '/l', 'en-US'],
            cwd=t,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=150,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        log = r.stdout.decode('utf-16-le', errors='replace').replace('\x00', '')
        require(not r.returncode and 'CAD_READ_DONE' in log.splitlines() and (t / 'cold.dxf').is_file(), 'Native readback failed; inspect DWG and dependencies separately')
        out.mkdir(parents=True)
        shutil.copyfile(t / 'cold.dxf', out / 'cold.dxf')
        emit(out / 'native.log', log)
        return dict(file=str((out / 'cold.dxf').resolve()), sha256=hashfile(out / 'cold.dxf'))


def run(src, out=None, entries=None):
    if out is not None:
        src = src.resolve()
        if src.suffix.lower() in ('.pdf', '.dxf', '.dwg'):
            j = dict(drawing=dict(file=src.name, sha256=hashfile(src)), revision='Single-file inventory ' + src.stem, basis='Single file without independent brief')
        else:
            j = read(src)
        root = src.parent
        records = []
        if src.suffix.lower() == '.dwg':
            derived = extract(src, out)
            if derived:
                j['original'] = j['drawing']
                j['drawing'] = derived
    else:
        out = src
        state = read(out / 'state.json')
        src = Path(state['path'])
        j = state['job']
        root = src.parent
        require(hashfile(src) == state['source'], 'Source manifest changed; start a new audit run')
        require(hashfile(out / 'summary.json') == state['summary'], 'Prior summary.json missing or modified; cannot continue')
        records = state['entries']
        require(sig(records) == state['entries_hash'], 'Ledger history corrupted')
    ledger = Ledger(j, root)
    ledger.freeze()
    if 'state' in locals():
        require(ledger.fingerprint == state['run'], 'Drawings, scope, rules, or support files changed; start a new audit run')
    if entries:
        require('state' in locals(), 'Run initial review before submitting --entries on resume')
        batch = read(entries)
        require(isinstance(batch, list) and batch, 'Empty entries batch')
        ids_in_batch = [e['id'] for e in batch]
        require(len(set(ids_in_batch)) == len(batch), 'Duplicate check IDs in batch')
        for e in batch:
            if e.get('recheck'):
                old = next((i for i in records if i['id'] == e['id']), None)
                require(old and old['status'] in ('issue', 'unverified') and e.get('previous') == sig(old), 'Recheck missing valid previous entry digest')
                records.remove(old)
                e['history'] = old
            records.append(e)
    ledger.apply(records)
    r = ledger.summarize()
    if 'state' in locals():
        previous = read(out / 'summary.json')
        require([x['id'] for x in previous['rows']] == list(ledger.rows), 'Prior check items lost or reordered')
    if 'state' not in locals() and not locals().get('derived'):
        out.mkdir(exist_ok=False, parents=True)
    report(out, r)
    emit(
        out / 'state.json',
        dict(
            path=str(src),
            source=hashfile(src),
            job=j,
            entries=records,
            entries_hash=sig(records),
            run=ledger.fingerprint,
            files=ledger.files,
            summary=hashfile(out / 'summary.json'),
        ),
    )
    print(r['status'], r['total'], r['counts'], 'release=false', out / 'report.html')
    return 3 if r['remaining'] else 2 if r['counts'].get('issue') else 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('src', type=Path)
    ap.add_argument('out', type=Path, nargs='?')
    ap.add_argument('--entries', type=Path)
    a = ap.parse_args()
    try:
        sys.exit(run(a.src, a.out, a.entries))
    except (ValueError, KeyError, OSError, TypeError) as e:
        sys.exit('Audit incomplete; do not reuse prior conclusions: ' + str(e))

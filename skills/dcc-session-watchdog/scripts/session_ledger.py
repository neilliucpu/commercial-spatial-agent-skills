"""One-shot Windows DCC ownership ledger. No resident monitor and no input simulation."""
import argparse
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
from datetime import datetime, timezone
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
import uuid


k32 = ct.WinDLL("kernel32", use_last_error=True)
u32 = ct.WinDLL("user32", use_last_error=True)
def api(dll, name, args, result):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, result
    return fn

openp = api(k32, "OpenProcess", [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE)
close = api(k32, "CloseHandle", [wt.HANDLE], wt.BOOL)
times = api(k32, "GetProcessTimes", [wt.HANDLE]+[ct.POINTER(wt.FILETIME)]*4, wt.BOOL)
getexe = api(k32, "QueryFullProcessImageNameW", [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)], wt.BOOL)
kill = api(k32, "TerminateProcess", [wt.HANDLE, wt.UINT], wt.BOOL)
assign = api(k32, "AssignProcessToJobObject", [wt.HANDLE, wt.HANDLE], wt.BOOL)
in_job = api(k32, "IsProcessInJob", [wt.HANDLE, wt.HANDLE, ct.POINTER(wt.BOOL)], wt.BOOL)
create_job = api(k32, "CreateJobObjectW", [ct.c_void_p, wt.LPCWSTR], wt.HANDLE)
open_job = api(k32, "OpenJobObjectW", [wt.DWORD, wt.BOOL, wt.LPCWSTR], wt.HANDLE)
query_job = api(k32, "QueryInformationJobObject", [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD)], wt.BOOL)
class Entry(ct.Structure):
    _fields_=[("dwSize",wt.DWORD),("cntUsage",wt.DWORD),("pid",wt.DWORD),("heap",ct.c_size_t),
              ("module",wt.DWORD),("threads",wt.DWORD),("ppid",wt.DWORD),("priority",wt.LONG),
              ("flags",wt.DWORD),("exe",wt.WCHAR*260)]
snapshot = api(k32,"CreateToolhelp32Snapshot",[wt.DWORD,wt.DWORD],wt.HANDLE)
first = api(k32,"Process32FirstW",[wt.HANDLE,ct.POINTER(Entry)],wt.BOOL)
nextp = api(k32,"Process32NextW",[wt.HANDLE,ct.POINTER(Entry)],wt.BOOL)
DCC = {"sketchup.exe","3dsmax.exe","3dsmaxbatch.exe","3dsmaxcmd.exe","blender.exe",
       "vray.exe","vray_gpu.exe","d5.exe","d5render.exe","sketchup_webhelper.exe"}
RENDER = {"vray.exe","vray_gpu.exe","vrayspawner.exe"}
TIME_EPOCH = 504911232000000000

def identity(handle, pid):
    if not handle: return None
    f = [wt.FILETIME() for _ in range(4)]
    size=wt.DWORD(32768)
    buf=ct.create_unicode_buffer(size.value)
    if not times(handle,*map(ct.byref,f)) or not getexe(handle,0,buf,ct.byref(size)): return None
    return {"pid":pid,"ticks":(f[0].dwHighDateTime<<32)|f[0].dwLowDateTime,"exe":buf.value}

def key(row):
    return (row["pid"],row["ticks"],os.path.normcase(row["exe"]))

def live(unreadable=None, unreadable_names=None):
    result={}
    h=snapshot(2,0)
    if h in (None,ct.c_void_p(-1).value): raise ct.WinError(ct.get_last_error())
    e=Entry();e.dwSize=ct.sizeof(e)
    try:
        success=first(h,ct.byref(e))
        while success:
            p=openp(0x1000,False,e.pid)
            if p:
                try:
                    row=identity(p,e.pid)
                    if row: result[e.pid]=dict(row,ppid=e.ppid,name=e.exe.lower())
                finally: close(p)
            if e.pid not in result:
                if unreadable is not None:
                    unreadable.add(e.pid)
                if unreadable_names is not None:
                    unreadable_names[e.pid] = e.exe.lower()
            success=nextp(h,ct.byref(e))
    finally: close(h)
    return result

def blocked(row,service_pids):
    name=row["name"]
    return (row["pid"] in service_pids or name in {"vrlservice.exe","vrol.exe","vraylicenseserver.exe","chaosunifiedlogin.exe","adskidentitymanager.exe"}
            or "service" in name or "license" in name or name.startswith("d5system"))

def services(timeout=None):
    # Win32_Service includes third-party services under product-specific names.
    command="@(Get-CimInstance Win32_Service -ErrorAction Stop | Where-Object ProcessId -gt 0 | Select-Object -ExpandProperty ProcessId) -join ','"
    out=subprocess.check_output(["powershell","-NoProfile","-NonInteractive","-Command",command],
                                encoding="ascii",creationflags=subprocess.CREATE_NO_WINDOW,timeout=timeout)
    return {int(x) for x in out.strip().split(",") if x}

def members(name):
    h=open_job(4,False,name)
    if not h:return []
    try:
        return job_members(h)
    finally:close(h)

def job_members(handle):
    count=64
    while count<65536:
        buf=ct.create_string_buffer(8+count*ct.sizeof(ct.c_size_t))
        ret=wt.DWORD()
        if query_job(handle,3,buf,len(buf),ct.byref(ret)):
            n=int.from_bytes(buf.raw[4:8],"little")
            return list((ct.c_size_t*n).from_buffer(buf,8))
        if ct.get_last_error()!=234:raise ct.WinError(ct.get_last_error())
        count*=2
    raise RuntimeError("job member list too large")

def read(path):return json.loads(Path(path).read_text(encoding="utf-8-sig"))
def save(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    with tmp.open("w",encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)
def clock():return datetime.now(timezone.utc).isoformat()
@contextmanager
def locked(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as f:
        f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

def observe(s,procs,svcs):
    protected={key(x) for x in s["baseline"]}
    known={key(x):x for x in s["owned"]}
    jobp={p for j in s["jobs"] for p in members(j)}
    for p in jobp:
        row=procs.get(p)
        if row and key(row) not in protected and not blocked(row,svcs):known[key(row)]=row
    # Parent creation must precede child; don't adopt children of a reused PID.
    changed=True
    while changed:
        changed=False
        for row in procs.values():
            k=key(row);parent=procs.get(row["ppid"])
            if k in protected or k in known or blocked(row,svcs):continue
            if parent and key(parent) in known and parent["ticks"]<=row["ticks"]:
                known[k]=row;changed=True
    s["owned"]=list(known.values())
    return [r for r in procs.values() if key(r) in known and key(r) not in protected and not blocked(r,svcs)]

def fresh(s,svcs):return observe(s,live(),svcs)
def close_windows(rows):
    ids={x["pid"]:x for x in rows}
    cbtype=ct.WINFUNCTYPE(wt.BOOL,wt.HWND,wt.LPARAM)
    @cbtype
    def cb(hwnd,_):
        pid=wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd,ct.byref(pid))
        if pid.value in ids:
            handle=openp(0x1000,False,pid.value)
            try:
                actual=identity(handle,pid.value)
                if actual and key(actual)==key(ids[pid.value]):
                    u32.PostMessageW(hwnd,0x10,0,0)
            finally:
                if handle:close(handle)
        return True
    api(u32,"GetWindowThreadProcessId",[wt.HWND,ct.POINTER(wt.DWORD)],wt.DWORD)
    api(u32,"PostMessageW",[wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM],wt.BOOL)
    api(u32,"EnumWindows",[cbtype,wt.LPARAM],wt.BOOL)(cb,0)

def terminate(row, job=None):
    handle=openp(0x1001,False,row["pid"])
    try:
        current=identity(handle,row["pid"])
        if not current or key(current)!=key(row):
            return False
        if job is not None:
            belongs = wt.BOOL()
            if not in_job(handle,job,ct.byref(belongs)) or not belongs.value:
                return False
        return bool(kill(handle,1))
    finally:
        if handle:close(handle)

def cleanup(s,path,svcs,wait):
    rows=fresh(s,svcs);save(path,s)
    if s["mode"]=="formal" and rows and not verified(s):
        s["pending"]="pending: insufficient save or readback proof for formal model";save(path,s);return False
    if any(r["name"] in RENDER for r in rows):
        s["pending"]="renderer still running; wait for completion or stop cleanly via renderer";save(path,s);return False
    if rows:
        close_windows(rows)
        deadline=time.monotonic()+wait
        while time.monotonic()<deadline:
            time.sleep(.35)
            if not fresh(s,svcs):break
        for row in fresh(s,svcs):
            if terminate(row):s["forced"].append(dict(row,at=clock()))
        time.sleep(.4)
    remaining=fresh(s,svcs)
    s["remaining"]=remaining;s["finished"]=clock() if not remaining else None
    s["pending"]=None if not remaining else "review remaining processes"
    s["summary"]=f"owned processes remaining: {len(remaining)} / force-terminated: {len(s['forced'])}"
    save(path,s);return not remaining

def verified(s):
    proof=s.get("readback")
    if not proof:return False
    rec=read(proof); model=Path(s["model"])
    if not rec.get("ok") or not rec.get("readback") or not model.is_file():return False
    if Path(rec["model"]).resolve()!=model.resolve():return False
    with model.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()==rec["sha256"]

def launch(args,s,path,svcs,cmd=None,log=None,keep=False,cwd=None,before_resume=None,env=None,retain_job=False):
    if cmd is None:cmd=read(args.argv)
    if not isinstance(cmd,list) or not all(isinstance(x,str) for x in cmd) or not cmd:raise ValueError("argv must be JSON string array")
    exe=Path(cmd[0]).resolve(strict=True)
    if exe.name.lower() not in DCC:raise ValueError("expected a registered DCC or renderer executable")
    import _winapi as win
    si=subprocess.STARTUPINFO();si.dwFlags=subprocess.STARTF_USESHOWWINDOW;si.wShowWindow=0
    nullin=None
    handles=[]
    if log is not None:
        nullin=open(os.devnull,"rb")
        si.dwFlags|=subprocess.STARTF_USESTDHANDLES
        si.hStdInput=msvcrt.get_osfhandle(nullin.fileno())
        si.hStdOutput=si.hStdError=msvcrt.get_osfhandle(log.fileno())
        handles=[si.hStdInput,si.hStdOutput]
        for fd in handles:os.set_handle_inheritable(fd,True)
    name="Local\\Codex-DCC-"+uuid.uuid4().hex
    job=create_job(None,name)
    if not job:raise ct.WinError(ct.get_last_error())
    h=thread=inherited_job=None
    try:
        if retain_job:
            # The named object must stay open even if the controller is interrupted.
            # The child holds only a query handle and cannot use it to terminate the job.
            self_handle=win.GetCurrentProcess()
            inherited_job=win.DuplicateHandle(self_handle,job,self_handle,4,True,0)
        inherit=handles+([inherited_job] if inherited_job else [])
        if inherit:
            si.lpAttributeList={"handle_list":inherit}
        s["jobs"].append(name);save(path,s)
        h,thread,pid,_=win.CreateProcess(str(exe),subprocess.list2cmdline(cmd),None,None,bool(inherit),
                              4|subprocess.CREATE_NO_WINDOW,env,str(cwd) if cwd else None,si)
        row=identity(h,pid)
        if not row or Path(row["exe"]).resolve()!=exe:raise RuntimeError("launch identity mismatch")
        row.update(name=exe.name.lower(),ppid=os.getpid())
        s["owned"].append(row);s["roots"].append(row);save(path,s)
        if not assign(job,h):raise ct.WinError(ct.get_last_error())
        if before_resume is not None:
            before_resume(row)
        resume=api(k32,"ResumeThread",[wt.HANDLE],wt.DWORD)
        if resume(thread)==0xffffffff:raise ct.WinError(ct.get_last_error())
        if keep:
            wait_handle=h;h=None
            if retain_job:
                job_handle=job;job=None
                return row,wait_handle,job_handle
            return row,wait_handle
        return row
    except BaseException:
        if h:kill(h,1)
        raise
    finally:
        if nullin:
            for fd in handles:os.set_handle_inheritable(fd,False)
            nullin.close()
        if h:close(h)
        if thread:close(thread)
        if inherited_job:close(inherited_job)
        if job:close(job)

def run_worker(argv,ledger,stdout,cwd=None,on_started=None):
    """Block on an owned hidden worker. Write combined native stdout/stderr to stdout."""
    import _winapi as win
    ledger=Path(ledger).resolve();svcs=services()
    with locked(ledger):
        state=read(ledger)
        if state.get("finished"):raise RuntimeError("worker cannot start on closed ledger")
        row,handle=launch(None,state,ledger,svcs,list(map(str,argv)),stdout,True,cwd)
    try:
        if on_started:on_started(row)
        win.WaitForSingleObject(handle,win.INFINITE)
        return win.GetExitCodeProcess(handle)
    finally:close(handle)


PROBE_GRACE = 7


class ProbeLaunchDeferred(RuntimeError):
    pass


def new_session(mode, model, procs, controller):
    return dict(schema=1,id=uuid.uuid4().hex,started=clock(),mode=mode,model=model,baseline=list(procs.values()),
                roots=[],owned=[],jobs=[],forced=[],bridge_files=[],finished=None,controller=controller)


def begin_probe(path, model, attempt, proof_paths, helpers):
    """Create an explicit, single-launch ledger outside automatic recovery."""
    unreadable = set()
    procs = live(unreadable)
    if os.getpid() not in procs:
        raise RuntimeError("probe controller identity is unavailable")
    with locked(path):
        if path.exists():
            raise FileExistsError(path)
        state = new_session("temp", str(model), procs, procs[os.getpid()])
        state["remaining"] = []
        state["probe"] = {
            "attempt": attempt,
            "proof_paths": [str(p) for p in proof_paths],
            "helpers": [os.path.normcase(str(p)) for p in helpers],
            "baseline_unreadable": sorted(unreadable),
            "outside_job": [],
        }
        save(path, state)


def owns_probe_controller(state):
    pid = os.getpid()
    controller = state["controller"]
    if pid != controller["pid"]:
        return False
    handle = openp(0x1000, False, pid)
    try:
        current = identity(handle, pid)
        return current is not None and key(current) == key(controller)
    finally:
        if handle:
            close(handle)


def require_no_sketchup():
    unreadable = {}
    current = live(unreadable_names=unreadable)
    pids = sorted(
        {pid for pid, row in current.items() if row["name"] == "sketchup.exe"}
        | {pid for pid, name in unreadable.items() if name == "sketchup.exe"}
    )
    if pids:
        raise ProbeLaunchDeferred(f"Existing SketchUp session detected; preserving window and deferring probe launch. PID(s): {', '.join(map(str, pids))}")


def start_probe(path, argv, log, before_resume, env=None):
    launch_lock = Path(os.environ["LOCALAPPDATA"]) / "Codex" / "su-vray-probe-launch.json"
    with locked(launch_lock), locked(path):
        state = read(path)
        if not state.get("probe") or state["finished"] or state["jobs"] or not owns_probe_controller(state):
            raise RuntimeError("probe launch requires a new ledger owned by this controller")
        # Passing an SKP on the command line can open it in an existing host.
        # Serialize other probe launches and recheck the host family before CreateProcess.
        require_no_sketchup()
        return launch(None, state, path, None, argv, log, True, path.parent,
                      before_resume=before_resume, env=env, retain_job=True)


def check_deadline(deadline):
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("probe deadline expired")


def probe_fingerprint(path, deadline=None):
    if path.resolve(strict=True) != path:
        raise ValueError(f"unexpected resolved proof path: {path}")
    check_deadline(deadline)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not before.st_size:
            raise ValueError(f"expected a nonempty regular file: {path.name}")
        while True:
            check_deadline(deadline)
            block = stream.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
        after = os.fstat(stream.fileno())
    current = path.stat()
    if not os.path.samestat(before, current) or any(
        (item.st_size, item.st_mtime_ns, getattr(item, "st_birthtime_ns", None)) !=
        (before.st_size, before.st_mtime_ns, getattr(before, "st_birthtime_ns", None))
        for item in (after, current)
    ):
        raise ValueError(f"proof changed while being read: {path.name}")
    check_deadline(deadline)
    return {"bytes": before.st_size, "sha256": digest.hexdigest()}


def authorize_probe_exit(path, proof, deadline):
    """Persist acceptance before either a live controller or recovery may force exit."""
    with locked(path):
        state = read(path)
        probe = state["probe"]
        if (not owns_probe_controller(state) or state["finished"] or len(state["roots"]) != 1
                or set(proof) != set(probe["proof_paths"]) or probe.get("proof")):
            raise RuntimeError("probe exit proof does not match this active run")
        check_deadline(deadline)
        probe["proof"] = proof
        probe["accepted_at"] = clock()
        save(path, state)


def probe_inventory(state, job, service_pids):
    """Admit only members of this launch job and explicitly known process images."""
    unreadable = set()
    procs = live(unreadable)
    protected = {key(row) for row in state["baseline"]}
    previous = {row["pid"]: row for row in state["owned"]}
    root = next(iter(state["roots"]), None)
    helpers = set(state["probe"]["helpers"])
    hidden_baseline = set(state["probe"]["baseline_unreadable"])
    pids = set(job_members(job)) if job else set()
    eligible, remaining = [], []
    for pid in sorted(pids | set(previous)):
        row = procs.get(pid)
        prior = previous.get(pid)
        if pid not in pids and not (prior and (pid in unreadable or (row and key(row) == key(prior)))):
            continue
        item = dict(row or prior or {"pid": pid})
        reason = None
        if row is None:
            reason = "identity_unavailable"
        elif pid not in pids:
            reason = "job_membership_unconfirmed"
        elif key(row) in protected or pid in hidden_baseline or blocked(row, service_pids):
            reason = "protected_process"
        elif prior and key(prior) != key(row):
            reason = "identity_changed"
        elif row["name"] in RENDER:
            reason = "renderer_present"
        elif (not root or (key(row) != key(root) and
                (row["ticks"] < root["ticks"] or key(row)[2] not in helpers))):
            reason = "unverified_job_member"
        if reason:
            item["held_reason"] = reason
        else:
            eligible.append(row)
            previous[pid] = row
        remaining.append(item)
    state["owned"] = list(previous.values())
    state["remaining"] = remaining
    state["probe"]["outside_job"] = [
        dict(row, baseline=key(row) in protected) for row in procs.values()
        if row["pid"] not in pids and row["name"] in {"sketchup.exe", "sketchup_webhelper.exe"} | RENDER
        and not any(key(row) == key(item) for item in remaining if "ticks" in item)
    ]
    return eligible


@contextmanager
def open_probe_job(state):
    handle = None
    if state["jobs"]:
        if len(state["jobs"]) != 1:
            raise RuntimeError("probe requires exactly one launch job")
        handle = open_job(4, False, state["jobs"][0])
        error = ct.get_last_error()
        if not handle and error != 2:
            raise ct.WinError(error)
    try:
        yield handle
    finally:
        if handle:
            close(handle)


def clean_probe(state, path, reason):
    """Wait for the acknowledged native quit, then close verified handles only."""
    probe = state["probe"]
    if state["finished"]:
        return state
    pending = None
    try:
        with open_probe_job(state) as job:
            probe_inventory(state, job, set())
            if state["remaining"] and probe.get("proof"):
                grace_started = time.monotonic()
                probe["grace_started_at"] = clock()
                probe["grace_seconds"] = PROBE_GRACE
                save(path, state)
                until = grace_started + PROBE_GRACE
                while state["remaining"] and time.monotonic() < until:
                    time.sleep(max(0, min(.25, until - time.monotonic())))
                    probe_inventory(state, job, set())
                probe["grace_elapsed_s"] = round(time.monotonic() - grace_started, 3)
                if state["remaining"]:
                    deadline = time.monotonic() + 10
                    if set(probe["proof"]) != set(probe["proof_paths"]):
                        raise ValueError("accepted proof is incomplete")
                    for filename, original in probe["proof"].items():
                        if probe_fingerprint(Path(filename), deadline) != original:
                            raise ValueError(f"accepted proof changed: {Path(filename).name}")
                    service_pids = services(timeout=5)
                    eligible = probe_inventory(state, job, service_pids)
                    if any("held_reason" in row for row in state["remaining"]):
                        pending = "ownership, service, or renderer status still pending verification; preserving session"
                    else:
                        for row in eligible:
                            if terminate(row, job):
                                state["forced"].append(dict(row, at=clock()))
                                save(path, state)
                        until = time.monotonic() + 2
                        probe_inventory(state, job, service_pids)
                        while state["remaining"] and time.monotonic() < until:
                            time.sleep(.1)
                            probe_inventory(state, job, service_pids)
                        if state["remaining"]:
                            pending = "review remaining processes"
            elif state["remaining"]:
                pending = reason
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        pending = f"exit verification incomplete; preserving session for review: {exc}"
    state["finished"] = clock() if not pending and not state.get("remaining") else None
    state["pending"] = pending
    count = len(state.get("remaining", []))
    state["summary"] = (f"owned processes remaining: {count} / force-terminated: {len(state['forced'])}" if not pending else
                        f"exit pending; remaining: {count} / force-terminated: {len(state['forced'])}")
    save(path, state)
    return state


def finish_probe(path, reason):
    with locked(path):
        state = read(path)
        if not owns_probe_controller(state):
            raise RuntimeError("probe finish requires this run's controller")
        return clean_probe(state, path, reason)


def probe_cli(action, path):
    with locked(path):
        state = read(path)
        if action == "inspect":
            with open_probe_job(state) as job:
                probe_inventory(state, job, services(timeout=5))
            print(json.dumps({
                "attempt": state["probe"]["attempt"], "roots": state["roots"], "remaining": state["remaining"],
                "outside_job": state["probe"]["outside_job"], "pending": state.get("pending"),
            }, ensure_ascii=False))
            return 0
        if action not in {"recover", "finish"}:
            raise ValueError("probe ledgers only support inspect and targeted recovery")
        unreadable = set()
        current = live(unreadable)
        controller = state["controller"]
        pid = controller["pid"]
        if pid in unreadable or (pid in current and key(current[pid]) == key(controller)):
            print("original controller is still running or identity is pending verification")
            return 2
        clean_probe(state, path, "missing timely exit acceptance receipt; preserving session")
        save(path.with_name("recovery-receipt.json"), {
            "schema": "su-vray-probe-recovery/1", "attempt": state["probe"]["attempt"],
            "action": action, "ledger": str(path), "at": clock(), "finished": state["finished"],
            "pending": state["pending"], "forced": state["forced"], "remaining": state["remaining"],
            "summary": state["summary"],
        })
        print(state["pending"] or state["summary"])
        return 0 if state["finished"] else 2


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=("begin","start","inspect","finish","readback","import-guard","recover","bridge"))
    ap.add_argument("--ledger",type=Path,default=Path("work/dcc-session-ledger.json"))
    ap.add_argument("--mode",choices=("formal","temp","readonly","rollback"),default="temp")
    ap.add_argument("--argv",type=Path);ap.add_argument("--model");ap.add_argument("--proof",type=Path)
    ap.add_argument("--guard-baseline",type=Path);ap.add_argument("--wait",type=int,choices=range(5,11),default=7)
    ap.add_argument("--controller-pid",type=int)
    a=ap.parse_args();path=a.ledger.resolve()
    if path.is_file() and read(path).get("probe"):
        return probe_cli(a.action, path)
    svcs=services();procs=live()
    index=Path(os.environ["LOCALAPPDATA"])/"Codex"/"dcc-session-ledgers"
    if a.action=="begin":
        # A dead, explicitly declared controller proves interruption of another task.
        # An unowned lease or an inaccessible identity never authorises cross-task cleanup.
        for pointer in index.glob("*.json"):
            other=Path(read(pointer)["ledger"])
            if other==path or not other.is_file():continue
            with locked(other):
                old=read(other);owner=old.get("controller")
                if old.get("probe") or old.get("finished") or not owner:continue
                now=procs.get(owner["pid"])
                if now and key(now)==key(owner):continue
                cleanup(old,other,svcs,a.wait)
    with locked(path):
        s=read(path) if path.is_file() else None
        if s and s.get("probe"):
            raise RuntimeError("use the probe controller or targeted recovery for this ledger")
        if a.action=="begin":
            if s and not s.get("finished"):
                old=s.get("controller")
                if old and old["pid"] in procs and key(procs[old["pid"]])==key(old):
                    raise RuntimeError("declared controller still owns this session")
                if not cleanup(s,path,svcs,a.wait):print(s["pending"]);return 2
            if s:save(path.parent/("dcc-session-history-"+s["id"]+".json"),s)
            s=new_session(a.mode,a.model,procs,procs.get(a.controller_pid))
            if a.controller_pid and s["controller"] is None:raise RuntimeError("controller process not available")
            save(index/(hashlib.sha256(str(path).lower().encode()).hexdigest()+".json"),{"ledger":str(path)})
        elif not s:raise ValueError("begin a ledger first")
        elif a.action=="start":
            if s.get("finished"):raise ValueError("begin a new ledger after finish")
            row=launch(a,s,path,svcs);print(json.dumps(row,ensure_ascii=False))
        elif a.action=="import-guard":
            # Migrate an existing *owned* instance from a matching pre-launch guard receipt only.
            r=read(a.proof);b=read(a.guard_baseline);t=r["launched"];p=procs.get(t["pid"])
            expected=(t["pid"],int(t["start_ticks"])-TIME_EPOCH,os.path.normcase(t["executable"]))
            if (not p or key(p)!=expected or r["mode"]!="Launch" or not r["permitted"] or r["task"]!=b["task"]
                or any(x["pid"]==t["pid"] and x["start_ticks"]==t["start_ticks"] for x in b["processes"])):raise ValueError("unproven existing identity")
            # An already-running family can only be claimed by this admission using its original baseline.
            original={int(x["pid"]) for x in b["processes"]}; owned={key(p)}
            for _ in range(32):
                extra={key(x) for x in procs.values() if x["pid"] not in original and x["ppid"] in procs
                       and key(procs[x["ppid"]]) in owned and procs[x["ppid"]]["ticks"]<=x["ticks"] and not blocked(x,svcs)}
                if extra<=owned:break
                owned|=extra
            s["baseline"]=[x for x in s["baseline"] if key(x) not in owned]
            s["owned"]+= [x for x in procs.values() if key(x) in owned];s["roots"].append(p);s["original_guard"]=str(a.proof.resolve())
        elif a.action=="readback":
            if a.model:
                s.setdefault("saved_as",[]).append(s.get("model"))
                s["model"]=str(Path(a.model).resolve(strict=True))
            s["readback"]=str(a.proof.resolve())
            if not verified(s):raise ValueError("saved model/readback hash mismatch")
        elif a.action=="bridge":
            target=str(Path(a.model).resolve(strict=True));s["bridge_files"].append(target)
        elif a.action in ("finish","recover"):
            if a.action=="recover" and s.get("controller"):
                c=s["controller"];p=procs.get(c["pid"])
                if p and key(p)==key(c):raise RuntimeError("another live controller holds this ledger")
            if not cleanup(s,path,svcs,a.wait):print(s["pending"]);return 2
            print(s["summary"]);return 0
        elif a.action=="inspect":s["remaining"]=observe(s,procs,svcs)
        save(path,s)
    return 0

if __name__=="__main__":
    sys.exit(main())

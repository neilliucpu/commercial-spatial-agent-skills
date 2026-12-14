"""Shared serialization for native DCC exporters. Coordinates are millimetres."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import uuid

def digest(path):
    h=sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda:stream.read(2**20),b""):h.update(block)
    return h.hexdigest()

def atomic_json(path,obj):
    path=Path(path)
    tmp=path.with_suffix("."+uuid.uuid4().hex+".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,allow_nan=False),encoding="utf8")
    os.replace(tmp,path)

class Writer:
    def __init__(self,output,model,host):
        self.path=Path(output).resolve()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.model=Path(model).resolve(strict=True)
        self.start=digest(self.model)
        self.directory=self.path.parent/(self.path.stem+"-meshes")
        self.directory.mkdir(exist_ok=True)
        self.scene=dict(schema="dcc-model-preflight/1",units="mm",host=host,
                        model=dict(path=str(self.model),sha256=self.start),
                        objects=[],meshes={},materials=[],lights=[],unsupported=[])

    def mesh(self,token,triangles):
        tmp=self.directory/(uuid.uuid4().hex+".tmp")
        count=0; faces=set()
        try:
            with tmp.open("w",encoding="utf8") as f:
                for tri in triangles:
                    f.write(json.dumps(tri,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n")
                    count+=1;faces.add(tri["face"])
            sig=digest(tmp);final=self.directory/(sig+".jsonl")
            if not final.is_file() or digest(final) != sig:
                tmp.replace(final)
            token = token if token is not None else "geom-" + sig
            self.scene["meshes"][token]=dict(path=final.relative_to(self.path.parent).as_posix(),sha256=sig,format="jsonl-triangles-v1",faces=len(faces),triangles=count)
            return token
        finally: tmp.unlink(missing_ok=True)

    def finish(self,census,face_total,native_visible,unique_faces,missing,extra=None):
        ids=[o["id"] for o in self.scene["objects"]]
        if len(set(ids))!=len(ids):raise ValueError("instance identity collision")
        visible = [o for o in self.scene["objects"] if o["visible"]]
        actual=sum(self.scene["meshes"][o["mesh"]]["faces"] for o in visible if o.get("mesh"))
        self.scene.update(host_entity_total=census,scanned_entity_count=len(ids),host_face_total=face_total,
                          scanned_face_count=actual,coverage={
                              "native_objects":census,"exported_objects":len(ids),
                              "native_visible_objects":native_visible,"exported_visible_objects":len(visible),
                              "native_unique_faces":unique_faces,"native_visible_face_occurrences":face_total,
                              "exported_visible_face_occurrences":actual,"unrepresented_ids":sorted(set(missing))})
        if extra:self.scene.update(extra)
        if digest(self.model)!=self.start:raise RuntimeError("model changed during export")
        atomic_json(self.path,self.scene)

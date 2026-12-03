"""Project-specific inputs for the bounded Android jumpboard protocol."""
from dataclasses import dataclass
from pathlib import PurePosixPath, Path
import re

PLAN = ('status','build','deploy','read','patch','build','deploy','http','screenshot','export','shutdown')

@dataclass(frozen=True)
class ProjectProfile:
    app_id: str
    activity: str
    source: str
    old: str
    new: str
    def __post_init__(self):
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+', self.app_id):
            raise ValueError('invalid app id')
        if not re.fullmatch(r'\.?[A-Za-z][A-Za-z0-9_.]*',self.activity):
            raise ValueError('invalid activity')
        p=PurePosixPath(self.source)
        if p.is_absolute() or '..' in p.parts or len(p.parts)<2 or p.parts[0]!='src' or p.suffix not in ('.vue','.ts','.js','.css','.html','.json') or str(p)!=self.source:
            raise ValueError('invalid source path')
        if not self.old or not self.new or self.old==self.new or len(self.old)>256 or len(self.new)>256:
            raise ValueError('invalid revision markers')
    def command(self,seq,read_sha=None):
        op=PLAN[seq]; result={'op':op}
        if op=='read':result['path']=self.source
        elif op=='patch':
            if not isinstance(read_sha,str) or not re.fullmatch('[0-9a-f]{64}',read_sha):raise ValueError('missing source hash')
            result.update(path=self.source,sha256=read_sha,old=self.old,new=self.new)
        elif op=='http':result['revision']=self.new
        return result
    def verify_project(self,checkout):
        root=Path(checkout).resolve(strict=True)
        p=(root/self.source).resolve(strict=True)
        if not p.is_relative_to(root/'src') or p.stat().st_size>48000:raise ValueError('source outside profile bounds')
        if p.read_text().count(self.old)!=1:raise ValueError('source marker mismatch')
        config=(root/'capacitor.config.ts').read_text()
        matches=re.findall(r"\bappId\s*:\s*['\"]([^'\"]+)['\"]",config)
        if matches!=[self.app_id]:raise ValueError('project application id mismatch')
        return p

DEFAULT_PROFILE=ProjectProfile('io.ionic.echo2','.MainActivity','src/views/HomePage.vue','Echo2 Remote Revision 1','Echo2 Encrypted Adapter Probe')

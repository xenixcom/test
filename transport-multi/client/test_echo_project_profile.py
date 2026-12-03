import tempfile,time,unittest,subprocess,zipfile,hashlib
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from echo_project_profile import ProjectProfile,DEFAULT_PROFILE
from echo_jumpboard import SourcePin,Route
from echo_jumpboard_github import BoundSource,GitHubMailbox
from echo2_integration_guards import VerifiedController,VerifiedWorker
from echo_multi_client import keygen
from echo_host_operations import make_executor

class Tests(unittest.TestCase):
    def test_profile_binding(self):
        p=ProjectProfile('example.other.app','.Screen','src/views/Main.vue','rev-a','rev-b')
        source=BoundSource(SourcePin('example/project','a'*40,True),'b'*40)
        self.assertNotEqual(source.session('n',p),source.session('n',DEFAULT_PROFILE))
        a,b=keygen(),keygen()
        c=VerifiedController(source.session('n',p),a,b.public_key(),profile=p)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'evidence').mkdir()
            w=VerifiedWorker(c.session,b,a.public_key(),profile=p,execute=lambda cmd:{'op':cmd['op'],'ok':True},evidence=root/'evidence',encrypted_dir=root/'cipher')
            for op in ('status','build','deploy'):self.assertTrue(c.accept(w.respond(c.request({'op':op})))['ok'])
            with self.assertRaises(ValueError):c.request(DEFAULT_PROFILE.command(3))
            self.assertEqual(p.command(3),{'op':'read','path':'src/views/Main.vue'})
        with self.assertRaises(ValueError):ProjectProfile('example.app','.MainActivity','../outside','a','b')
    def test_real_files_and_profile_device_commands(self):
        p=ProjectProfile('example.other.app','.Screen','src/views/Main.vue','rev-a','rev-b')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);project=root/'project';project.mkdir();page=project/p.source;page.parent.mkdir(parents=True);page.write_text('rev-a')
            (project/'capacitor.config.ts').write_text("const config={appId:'example.other.app'}")
            apk=project/'android/app/build/outputs/apk/debug/app-debug.apk';apk.parent.mkdir(parents=True)
            subprocess.run(['git','-C',str(project),'init','-q'],check=True)
            subprocess.run(['git','-C',str(project),'add','src','capacitor.config.ts'],check=True)
            (project/'.env').write_text('synthetic ignored secret');apk.write_bytes(b'synthetic apk')
            calls=[]
            def run(argv,**kw):
                calls.append(argv);return SimpleNamespace(stdout='123',returncode=0)
            execute=make_executor(project,root/'evidence',p,'emulator-5554','local')
            with patch('echo_host_operations.subprocess.run',side_effect=run):
                read=execute(p.command(3));self.assertTrue(read['ok'])
                self.assertTrue(execute(p.command(4,read['sha256']))['ok']);self.assertEqual(page.read_text(),'rev-b')
                self.assertTrue(execute({'op':'deploy'})['ok'])
            self.assertIn(['adb','-s','emulator-5554','shell','am','start','-W','-n','example.other.app/.Screen'],calls)
            # Real git ls-files, archive; only identity ADB calls are mocked.
            original=subprocess.run
            def selective(argv,**kw):return run(argv,**kw) if argv[0]=='adb' else original(argv,**kw)
            with patch('echo_host_operations.subprocess.run',side_effect=selective):
                r=execute({'op':'export'});self.assertTrue(r['ok'],r)
            with zipfile.ZipFile(root/'evidence'/'Echo2.zip') as z:
                self.assertEqual(set(z.namelist()),{'project/capacitor.config.ts','project/src/views/Main.vue'})
                self.assertEqual(z.read('project/src/views/Main.vue'),b'rev-b')
            with self.assertRaises(ValueError):p.verify_project(project)
if __name__=='__main__':unittest.main()

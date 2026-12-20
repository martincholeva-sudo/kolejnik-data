import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from data_validation import validate_public
from pid_publication import ImportErrorDetail, publish_refs
from test_data_validation import revision, NOW

ROOT=Path(__file__).resolve().parents[1]
OTHER='independent-branch'


def run(folder,*args):
    p=subprocess.run(['git','-C',str(folder),*args],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if p.returncode:
        if os.name=='nt' and b'NtCreateDirectoryObject' in p.stderr:
            raise unittest.SkipTest('Git for Windows local transport is unavailable inside this AppContainer; exercised on Linux CI')
        raise AssertionError(p.stderr.decode('utf-8','replace'))
    return p.stdout


class PidPublicationTests(unittest.TestCase):
    def setUp(self):
        runtime=ROOT/'runtime';runtime.mkdir(exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(prefix='git-publication-test-',dir=runtime)
        self.base=Path(self.temp.name).resolve()
        self.addCleanup(self.clean)
        self.assertTrue(self.base.is_relative_to(runtime.resolve()))
        self.remote=self.base/'origin.git';self.remote.mkdir()
        run(self.remote,'init','--bare','--initial-branch=main')
        self.repo=self.base/'producer';self.repo.mkdir()
        run(self.repo,'init','--initial-branch=main');self.configure(self.repo)
        run(self.repo,'remote','add','origin',str(self.remote))
        (self.repo/'index.html').write_text('main application',encoding='utf-8')
        run(self.repo,'add','index.html');run(self.repo,'commit','-m','main code')
        run(self.repo,'push','origin','HEAD:refs/heads/main')
        run(self.repo,'switch','-c',OTHER)
        (self.repo/'index.html').write_text('independent test branch',encoding='utf-8')
        run(self.repo,'commit','-am','other code');run(self.repo,'push','origin','HEAD:refs/heads/'+OTHER)
        run(self.repo,'switch','main')
        self.public = self.repo/'prepared/data-v2'
        self.public.mkdir(parents=True)
        self.manifest = revision(self.public)
        def small(folder, manifest=None, now=None):
            return validate_public(folder, manifest=manifest, now=now, min_stops=1, min_trips=1)
        mock = patch('pid_publication.validate_public', side_effect=small)
        mock.start()
        self.addCleanup(mock.stop)

    def publish(self, **kwargs):
        return publish_refs(self.repo, self.public, now=NOW, **kwargs)

    def clean(self):
        target=Path(self.temp.name).resolve()
        self.assertTrue(target.is_relative_to((ROOT/'runtime').resolve()))
        self.assertNotEqual(target,(ROOT/'runtime').resolve())
        self.temp.cleanup()

    def configure(self,repo):
        run(repo,'config','user.name','publication test')
        run(repo,'config','user.email','publication-test@example.invalid')
        run(repo,'config','core.autocrlf','false')

    def heads(self):
        return {b:run(self.remote,'rev-parse','refs/heads/'+b).decode().strip() for b in ['main',OTHER]}

    def read(self,branch,path):
        return run(self.remote,'show',branch+':'+path)

    def edit_remote(self,branch,path,content):
        writer=self.base/('writer-'+str(len(list(self.base.glob('writer-*')))))
        run(self.base,'clone',str(self.remote),str(writer));self.configure(writer)
        run(writer,'switch','--detach','origin/'+branch)
        p=writer/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(content)
        run(writer,'add','--',path);run(writer,'commit','-m','independent edit')
        run(writer,'push','origin','HEAD:refs/heads/'+branch)
        return run(writer,'rev-parse','HEAD').decode().strip()

    def test_truncated_data_and_unexpected_files_never_change_remote_heads(self):
        previous = self.heads()
        (self.public/'secret.env').write_text('not data')
        with self.assertRaisesRegex(ImportErrorDetail, 'Unexpected'):
            self.publish()
        (self.public/'secret.env').unlink()
        (self.public/next(iter(self.manifest['days'].values()))).unlink()
        with self.assertRaises(FileNotFoundError):
            self.publish()
        self.assertEqual(previous, self.heads())

    def test_walking_graph_can_change_without_rewriting_daily_files(self):
        self.publish()
        name = next(iter(self.manifest['days'].values()))
        previous = self.read('main', 'spojeni/data-v2/'+name)
        walking = b'{"schema":1,"edges":[[1,2,30]]}'
        (self.public/'walking-links.json').write_bytes(walking)
        self.publish()
        self.assertEqual(walking, self.read('main', 'spojeni/data-v2/walking-links.json'))
        self.assertEqual(previous, self.read('main', 'spojeni/data-v2/'+name))

    def test_concurrent_application_change_is_retained(self):
        def race(attempt, commits):
            if attempt == 0:
                self.edit_remote('main', 'index.html', b'new application')
        result = self.publish(before_push=race)
        self.assertEqual(2, result['attempts'])
        self.assertEqual(b'new application', self.read('main', 'index.html'))

    def test_other_directories_are_rejected(self):
        with self.assertRaises(ImportErrorDetail):
            publish_refs(self.repo, self.public.parent, now=NOW)

    def test_pid_delivery_preserves_unrelated_changes_and_only_updates_main(self):
        previous=self.heads()
        (self.repo/'user-note.txt').write_text('unrelated work',encoding='utf-8')
        run(self.repo,'add','user-note.txt')
        result=self.publish()
        self.assertTrue(result['atomic'])
        self.assertEqual({'main'},set(result['branches']))
        self.assertNotEqual(previous['main'],self.heads()['main'])
        self.assertEqual(previous[OTHER], self.heads()[OTHER])
        self.assertEqual(self.manifest,json.loads(self.read('main','spojeni/data-v2/manifest.json')))
        self.assertEqual(b'main application', self.read('main','index.html'))
        self.assertEqual('user-note.txt',run(self.repo,'diff','--cached','--name-only').decode().strip())
        self.assertNotIn(b'user-note.txt',run(self.remote,'ls-tree','--name-only','main'))

    def test_stale_source_cannot_replace_newer_remote_verification(self):
        self.publish()
        previous=self.heads()
        self.manifest['checkedAt']=(NOW-dt.timedelta(minutes=1)).isoformat()
        (self.public/'manifest.json').write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(ImportErrorDetail,'newer remote'):
            self.publish()
        self.assertEqual(previous,self.heads())

    def test_immutable_daily_files_cannot_be_replaced(self):
        self.publish()
        name=next(iter(self.manifest['days'].values()))
        self.edit_remote('main','spojeni/data-v2/'+name,b'changed immutable content')
        previous=self.heads()
        with self.assertRaisesRegex(ImportErrorDetail,'Immutable remote'):
            self.publish()
        self.assertEqual(previous,self.heads())

    def test_unchanged_publication_adds_no_commits(self):
        self.publish()
        previous=self.heads()
        self.publish()
        self.assertEqual(previous,self.heads())

    def test_attempt_without_atomic_support_preserves_remote(self):
        previous=self.heads()
        run(self.remote,'config','receive.advertiseAtomic','false')
        with self.assertRaisesRegex(ImportErrorDetail,'atomic'):
            self.publish(attempts=1)
        self.assertEqual(previous,self.heads())

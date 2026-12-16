import importlib.util
import json
import os
import shutil
import stat
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
def load(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts'/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module
ops=load('operations');promote=load('prepare_deploy')


class EnvironmentTests(unittest.TestCase):
    def valid(self):
        with tempfile.TemporaryDirectory() as directory:
            private=Path(directory)/'runtime.env'
            private.write_bytes((ROOT/'.env.example').read_bytes());private.chmod(0o600)
            value=ops.dotenv(private)
        value.update(POSTGRES_PASSWORD='a'*64,BIOMETRIC_API_TOKEN='b'*64,
            CORRESPONDENCIA_API_URL='https://masters.invalid.test')
        return value

    def test_valid_private_configuration(self): ops.validate_env(self.valid())

    def test_placeholders_secrets_urls_cors_and_scheduler_rejected(self):
        for key,value in [('POSTGRES_PASSWORD','password'),('BIOMETRIC_API_TOKEN','CAMBIAR_EN_SERVIDOR'),
            ('CORRESPONDENCIA_API_URL','http://masters.test'),('BIOMETRIC_API_URL','https://user:password@host'),
            ('CORS_ALLOW_ORIGINS','*'),('SESSION_COOKIE_SECURE','false'),('RRHH_API_PORT','80'),
            ('SCHEDULER_ENABLED','false'),('SCHEDULER_INTERVAL_SECONDS','900'),
            ('LOCAL_TIMEZONE','UTC')]:
            with self.subTest(key=key),self.assertRaises(ops.Refusal):
                ops.validate_env({**self.valid(),key:value})

    def test_env_duplicate_and_expansion_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'private.env'
            for text in ['KEY=x\nKEY=y\n','KEY=$SECRET\n','KEY="quoted"\n']:
                path.write_text(text);path.chmod(0o600)
                with self.assertRaises(ops.Refusal): ops.dotenv(path)

    @unittest.skipUnless(os.name=='posix','POSIX permission semantics')
    def test_world_readable_env_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'private.env';path.write_text('KEY=x\n');path.chmod(0o644)
            with self.assertRaises(ops.Refusal): ops.dotenv(path)

    def test_malformed_release_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'release.json';value=json.loads((ROOT/'release.json').read_text())
            for key,bad in [('source_branch','main'),('source_sha','short'),('release','other'),('status','unknown')]:
                path.write_text(json.dumps({**value,key:bad}))
                with self.assertRaises(ops.Refusal): ops.manifest(directory)

    def test_repository_release_json_matches_source_sha_prefix(self):
        on_disk=json.loads((ROOT/'release.json').read_text(encoding='utf-8'))
        self.assertEqual(on_disk['release'],'qa-'+on_disk['source_sha'][:12])
        self.assertEqual(ops.manifest(ROOT)['release'],on_disk['release'])

    def test_failed_command_does_not_echo_credentials(self):
        c=object.__new__(ops.Context);c.env={};c.root=ROOT
        with patch.object(ops.subprocess,'run',return_value=SimpleNamespace(returncode=1,stderr=b'Authorization: PRIVATE',stdout=b'')):
            with self.assertRaises(ops.Refusal) as error: c.run(['dummy'])
        self.assertNotIn('PRIVATE',str(error.exception))

    def test_migration_requires_explicit_confirmation(self):
        with self.assertRaises(ops.Refusal): ops.migrate(None,SimpleNamespace(confirm_migrations=False))

    def test_local_validation_requires_explicit_confirmation(self):
        with self.assertRaises(ops.Refusal):
            ops.validate_release(None,SimpleNamespace(confirm_local_validation=False))

    def test_rollback_requires_compatibility_acknowledgement(self):
        with self.assertRaises(ops.Refusal): ops.rollback(None,SimpleNamespace(schema_compatible=False))

    def test_schema_head_operations_and_worker_healthcheck_aligned(self):
        self.assertEqual(ops.validate_schema_alignment(ROOT), ops.HEAD)
        self.assertEqual(ops.alembic_head_from_runtime(ROOT), ops.HEAD)
        self.assertEqual(ops.worker_healthcheck_revision(ROOT), ops.HEAD)

    def test_compose_export_worker_volume_and_dual_worker_healthchecks(self):
        compose=(ROOT/'docker-compose.yml').read_text(encoding='utf-8')
        revisions=re.findall(r'alembic_version"\)\)\.scalar\(\)=="([^"]+)"',compose)
        self.assertIn('export-worker:',compose)
        self.assertIn('rrhh_export_data:',compose)
        self.assertEqual(len(revisions),2)
        self.assertTrue(all(revision==ops.HEAD for revision in revisions))
        self.assertEqual(ops.APP_WRITERS,('api','worker','export-worker'))
        self.assertEqual(ops.HEALTH_SERVICES,('api','worker','export-worker','postgres'))

    def test_api_and_export_worker_compose_keep_database_url(self):
        compose=(ROOT/'docker-compose.yml').read_text(encoding='utf-8')
        api=compose.split('  api:',1)[1].split('  worker:',1)[0]
        export_worker=compose.split('  export-worker:',1)[1].split('\nnetworks:',1)[0]
        self.assertIn('<<: *app_environment',api)
        self.assertIn('EXPORT_STORAGE_DIR',api)
        self.assertIn('<<: *app_environment',export_worker)
        self.assertIn('EXPORT_STORAGE_DIR',export_worker)
        self.assertIn('SOURCE_SHA',compose)

    def test_sanitize_command_output_redacts_secrets(self):
        raw='failed postgresql+psycopg://user:secret@postgres:5432/db\nTraceback...'
        clean=ops.sanitize_command_output(raw)
        self.assertNotIn('secret',clean)
        self.assertIn('[redacted]',clean)

    def test_parse_git_porcelain_preserves_status_markers(self):
        changes=ops.parse_git_porcelain(' M release.json')
        self.assertEqual(changes,[(' M','release.json')])

    def test_clean_allows_only_validated_release_json_change(self):
        c=object.__new__(ops.Context);c.root=ROOT
        validated=json.loads((ROOT/'release.json').read_text(encoding='utf-8'))
        validated['status']='validated'
        with patch.object(c,'run',return_value=' M release.json\n'), \
             patch.object(ops,'manifest',return_value=validated):
            ops.clean(c,allow_validated_manifest=True)

    def test_clean_rejects_stripped_porcelain_comparison_regression(self):
        c=object.__new__(ops.Context);c.root=ROOT
        with patch.object(c,'run',return_value=' M release.json\n'):
            with self.assertRaises(ops.Refusal):
                ops.clean(c,allow_validated_manifest=False)


class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.source=Path(self.temp.name)/'source';self.source.mkdir()
        self.target=Path(self.temp.name)/'deploy';self.target.mkdir();(self.target/'.git').mkdir()
        self.git('init','--initial-branch=develop')
        self.git('config','user.name','Fixture');self.git('config','user.email','fixture@example.invalid')
        for n in range(40):
            path=self.source/'app'/('fixture'+str(n)+'.py');path.parent.mkdir(exist_ok=True);path.write_text('value=1\n')
        config=self.source/'app/core/config.py';config.parent.mkdir();config.write_text('value=1\n')
        path=self.source/'alembic/versions/0001_rrhh_initial_rrhh_owned_tables.py'
        path.parent.mkdir(parents=True);path.write_text('revision="0001_rrhh"\n')
        for name in ['requirements.txt','alembic.ini','Dockerfile','.dockerignore']:
            (self.source/name).write_text('fixture\n')
        (self.source/'.gitignore').write_text('.env\n')
        self.git('add','app','alembic','requirements.txt','alembic.ini','Dockerfile','.dockerignore','.gitignore')
        self.git('commit','-m','fixture');self.sha=self.git('rev-parse','HEAD').strip()
        self.override=patch.object(promote,'ROOT',self.target);self.override.start();self.addCleanup(self.override.stop)

    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.source),*args],stderr=subprocess.PIPE).decode()

    def test_exact_committed_runtime_without_local_env(self):
        (self.source/'.env').write_text('PRIVATE=not-for-copy\n')
        promote.prepare(self.source,self.sha)
        self.assertFalse((self.target/'backend/.env').exists())
        self.assertEqual(json.loads((self.target/'release.json').read_text())['source_sha'],self.sha)
        self.assertEqual((self.target/'backend/app/fixture0.py').read_bytes(),self.git('show','HEAD:app/fixture0.py').encode())

    def test_dirty_source_refused_before_any_copy(self):
        (self.source/'untracked.txt').write_text('pending')
        with self.assertRaises(AssertionError): promote.prepare(self.source,self.sha)
        self.assertFalse((self.target/'backend').exists())

    def test_wrong_branch_or_sha_refused(self):
        with self.assertRaises(AssertionError): promote.prepare(self.source,'0'*40)
        self.git('branch','-m','main')
        with self.assertRaises(AssertionError): promote.prepare(self.source,self.sha)

    def test_validation_only_does_not_mutate_target(self):
        promote.prepare(self.source,self.sha,True)
        self.assertFalse((self.target/'backend').exists())

    def test_explicit_deploy_overlay_survives_promotion(self):
        directory=self.target/'patches';directory.mkdir()
        (directory/'qa-correspondencia-http.patch').write_text(
            'diff --git a/backend/app/core/config.py b/backend/app/core/config.py\n'
            '--- a/backend/app/core/config.py\n+++ b/backend/app/core/config.py\n'
            '@@ -1 +1 @@\n-value=1\n+value=2\n')
        promote.prepare(self.source,self.sha)
        self.assertEqual((self.target/'backend/app/core/config.py').read_text(),'value=2\n')
        self.assertEqual(self.git('show','HEAD:app/core/config.py'),'value=1\n')

    @unittest.skipUnless(os.name == 'posix', 'POSIX permission normalization')
    def test_promotion_normalizes_private_file_modes(self):
        promote.prepare(self.source, self.sha)
        sample = list((self.target / 'backend/app').rglob('*.py'))[:5]
        for path in sample:
            path.chmod(0o600)
        promote.normalize_backend_runtime_permissions(self.target / 'backend')
        for path in sample:
            mode = stat.S_IMODE(path.stat().st_mode)
            self.assertEqual(mode, 0o644, path)


def _docker_daemon_ready():
    if not shutil.which('docker'):
        return False
    probe = subprocess.run(['docker', 'info'], capture_output=True, timeout=30)
    return probe.returncode == 0


class DockerRuntimePermissionTests(unittest.TestCase):
    @unittest.skipUnless(_docker_daemon_ready(), 'docker daemon required')
    def test_image_reads_mode_600_sources_and_entrypoints_import(self):
        tag = 'rrhh-deploy-perm-regression:local'
        with tempfile.TemporaryDirectory() as directory:
            context = Path(directory) / 'ctx'
            shutil.copytree(
                ROOT / 'backend',
                context,
                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'),
            )
            locked = list(context.rglob('*.py'))[:5]
            self.assertGreaterEqual(len(locked), 5)
            for path in locked:
                path.chmod(0o600)
            build = subprocess.run(
                ['docker', 'build', '-t', tag, str(context)],
                capture_output=True,
                text=True,
                timeout=900,
            )
            self.assertEqual(build.returncode, 0, build.stderr[-2000:])
            checks = (
                'import app.main',
                'import app.biometric.worker',
                'import app.exports.worker',
            )
            for statement in checks:
                run = subprocess.run(
                    ['docker', 'run', '--rm', '--user', '1000:1000', tag,
                     'python', '-B', '-c', statement],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                self.assertEqual(run.returncode, 0, f'{statement}: {run.stderr}')


if __name__=='__main__': unittest.main()

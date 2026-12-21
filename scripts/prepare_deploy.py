#!/usr/bin/env python3
"""Promote committed SOURCE/develop runtime, keeping the approved source unchanged."""
import argparse
import json
import os
from datetime import datetime,timezone
from pathlib import Path,PurePosixPath
import re
import shutil
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
SOURCE_REPO='https://github.com/AndyGuzmanEscalera/rrhh-sipe-sipe-api'
PATHS=['app','alembic','alembic.ini','requirements.txt','Dockerfile','.dockerignore','scripts']


def alembic_head_from_versions(versions_dir: Path) -> str:
    revisions: dict[str, str | None] = {}
    for path in sorted(versions_dir.glob('*.py')):
        text = path.read_text(encoding='utf-8')
        rev = re.search(r"^revision\s*=\s*['\"]([^'\"]+)['\"]", text, re.MULTILINE)
        down = re.search(r"^down_revision\s*=\s*(?:['\"]([^'\"]+)['\"]|None)", text, re.MULTILINE)
        assert rev, f'Revision missing in {path.name}'
        revisions[rev.group(1)] = down.group(1) if down and down.group(1) else None
    downstream = {value for value in revisions.values() if value}
    heads = [name for name in revisions if name not in downstream]
    assert len(heads) == 1, f'Alembic head must be unique; found: {", ".join(heads)}'
    return heads[0]


def sync_operational_schema_head(deploy_root: Path) -> str:
    """Alinea operations.py y healthchecks de compose con la cabeza Alembic promovida."""
    head = alembic_head_from_versions(deploy_root / 'backend' / 'alembic' / 'versions')
    ops_path = deploy_root / 'scripts' / 'operations.py'
    if ops_path.is_file():
        ops_text = ops_path.read_text(encoding='utf-8')
        ops_text, count = re.subn(r"^HEAD='[^']+'$", f"HEAD='{head}'", ops_text, count=1, flags=re.MULTILINE)
        assert count == 1, 'Could not update operations HEAD'
        ops_path.write_text(ops_text, encoding='utf-8')
    compose_path = deploy_root / 'docker-compose.yml'
    if compose_path.is_file():
        compose = compose_path.read_text(encoding='utf-8')
        compose, replaced = re.subn(
            r'(alembic_version"\)\)\.scalar\(\)==")[^"]+(")',
            rf'\g<1>{head}\2',
            compose,
        )
        assert replaced >= 2, 'Worker/export-worker Alembic healthchecks not updated'
        compose_path.write_text(compose, encoding='utf-8')
    return head


def git(source,*args):
    return subprocess.check_output(['git','-C',str(source),*args],stderr=subprocess.PIPE)


def normalize_backend_runtime_permissions(backend: Path) -> None:
    """Promoted trees must be group/world-readable on POSIX regardless of host umask."""
    if os.name != 'posix':
        return
    for relative in ('app', 'alembic'):
        root = backend / relative
        if not root.exists():
            continue
        for path in sorted(root.rglob('*'), key=lambda item: len(item.parts), reverse=True):
            if path.is_symlink():
                continue
            path.chmod(0o755 if path.is_dir() else 0o644)
    for name in ('alembic.ini', 'requirements.txt', 'Dockerfile', '.dockerignore'):
        path = backend / name
        if path.is_file() and not path.is_symlink():
            path.chmod(0o644)


def apply_deploy_overlays(files):
    """Check and apply the explicit deploy-only QA overlay before touching runtime."""
    patches=sorted((ROOT/'patches').glob('*.patch'))
    if not patches: return files
    with tempfile.TemporaryDirectory() as directory:
        stage=Path(directory)
        for name,data in files.items():
            target=stage/'backend'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
        for patch in patches:
            assert patch.name=='qa-correspondencia-http.patch', 'Unrecognized deployment overlay'
            headers=[line for line in patch.read_text().splitlines() if line.startswith('diff --git ')]
            assert headers==['diff --git a/backend/app/core/config.py b/backend/app/core/config.py'], 'Overlay must target only approved QA configuration'
            for args in [('apply','--check'),('apply',)]:
                subprocess.run(['git',*args,'-'],cwd=stage,input=patch.read_bytes().replace(b'\r\n',b'\n'),
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
        return {name:(stage/'backend'/name).read_bytes() for name in files}


def prepare(source,expected,validate_only=False,*,exact_runtime=False):
    source=Path(source).resolve()
    assert source!=ROOT and (ROOT/'.git').exists(), 'Separate deploy checkout required'
    assert git(source,'branch','--show-current').decode().strip()=='develop', 'SOURCE must be develop'
    assert not git(source,'status','--porcelain').strip(), 'SOURCE must be completely clean'
    sha=git(source,'rev-parse','HEAD').decode().strip()
    assert re.fullmatch('[0-9a-f]{40}',expected) and sha==expected, 'Unexpected SOURCE SHA'
    listing=git(source,'ls-tree','-rz','HEAD','--',*PATHS).split(b'\0')
    files={}
    for entry in filter(None,listing):
        metadata,name=entry.split(b'\t',1)
        mode,kind,oid=metadata.decode().split()
        name=name.decode()
        path=PurePosixPath(name)
        assert mode=='100644' or mode=='100755', 'Links/submodules not allowed'
        assert kind=='blob' and not path.is_absolute() and '..' not in path.parts
        assert not set(path.parts)&{'tests','__pycache__','.env','.local','build'}
        assert not path.name.startswith('.env') and path.suffix not in {'.key','.pem','.pyc','.dump','.db'}
        data=git(source,'cat-file','blob',oid)
        assert not re.search(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',data)
        files[name]=data
    assert len(files)>=40 and 'alembic/versions/0001_rrhh_initial_rrhh_owned_tables.py' in files
    if not exact_runtime:
        files=apply_deploy_overlays(files)
    if validate_only:
        print('SOURCE clean: '+sha+'; runtime files: '+str(len(files)))
        return
    # Delete obsolete runtime only within these two owned, verified directories.
    for relative in ['backend/app','backend/alembic']:
        target=ROOT/relative
        assert target.resolve().is_relative_to(ROOT.resolve())
        for p in [ROOT,ROOT/'backend',target,*target.rglob('*')]:
            assert not p.is_symlink() and not p.is_junction(), 'Linked runtime refused'
        if target.exists(): shutil.rmtree(target)
    for name,data in files.items():
        target=ROOT/'backend'/name
        assert target.resolve().is_relative_to((ROOT/'backend').resolve())
        assert not target.is_symlink() and not target.is_junction()
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
        if os.name == 'posix' and target.is_file():
            target.chmod(0o644)
    normalize_backend_runtime_permissions(ROOT / 'backend')
    promoted_head = sync_operational_schema_head(ROOT)
    manifest=dict(release='qa-'+sha[:12],source_sha=sha,source_branch='develop',
        build_date=datetime.now(timezone.utc).isoformat(),status='prepared',
        notes='Base runtime from '+SOURCE_REPO+('; exact committed runtime' if exact_runtime else '; QA overlay applied if present')
        +f'; Alembic head {promoted_head}; local validation required; no server deployment.')
    (ROOT/'release.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    assert git(source,'rev-parse','HEAD').decode().strip()==sha
    assert not git(source,'status','--porcelain').strip()
    print('Prepared '+sha+'; '+str(len(files))+' runtime files; no commit/push/deployment')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',required=True)
    parser.add_argument('--expected-source-sha',required=True)
    parser.add_argument('--validate-only',action='store_true')
    parser.add_argument('--exact-runtime',action='store_true',help='Copy committed source without QA overlays')
    args=parser.parse_args()
    try: prepare(args.source,args.expected_source_sha,args.validate_only,exact_runtime=args.exact_runtime)
    except (AssertionError,OSError,subprocess.CalledProcessError) as exc:
        raise SystemExit('Promotion refused: '+(str(exc) if isinstance(exc,AssertionError) else 'Git/filesystem operation failed'))

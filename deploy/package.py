#!/usr/bin/env python3
"""Build the portal image and deployment bundle from one tested main commit."""

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


REPO = 'Vmax-lab/identity-portal'
API_URL = f'https://api.github.com/repos/{REPO}'
BUILD_INPUTS = {'.dockerignore', 'Dockerfile', 'requirements.txt', 'identity', 'templates', 'dist'}
DEPLOY_FILES = (
    'deploy/authentik/compose.yaml',
    'deploy/portal.compose.yaml',
    'deploy/ops/media-leases.compose.yaml',
)
DEPLOY_SUFFIXES = {'.css', '.Dockerfile', '.md', '.py', '.service', '.sql', '.timer', '.yaml', '.yml'}
# 登录页的 Logo 和背景，只收这个目录里的图片。
BRAND_DIR, BRAND_SUFFIXES = PurePosixPath('deploy/authentik/brand'), {'.svg', '.webp'}
CREDENTIAL_FIELD = re.compile(
    r'(?im)^\s*(?:-\s*)?[\x22\x27]?[A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN|API_KEY)[A-Z0-9_]*'
    r'[\x22\x27]?\s*[:=]([^\r\n]*)'
)
CREDENTIAL_TEMPLATE_VALUE = re.compile(r'\$\{[A-Z_][A-Z0-9_]*(?::?\?[^}\n]+|:-)?\}|<[A-Z0-9_]+>')
PRIVATE_KEY = re.compile(r'-----BEGIN [^\n-]*PRIVATE KEY(?: BLOCK)?-----')


def full_sha(value):
    if not re.fullmatch(r'[0-9a-fA-F]{40}', value):
        raise ValueError('请输入完整的 40 位 Git 提交号。')
    return value.lower()


def git(repo, *args):
    return subprocess.check_output(['git', '-C', repo, *args])


def public_get(endpoint):
    headers = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'identity-portal-release',
    }
    request = Request(API_URL + endpoint, headers=headers)
    token = os.environ.get('GITHUB_TOKEN')
    if token:
        request.add_unredirected_header('Authorization', f'Bearer {token}')
    try:
        with urlopen(request, timeout=20) as response:
            return json.load(response)
    except (URLError, TimeoutError, ValueError) as error:
        raise RuntimeError('CI 状态无法确认。请查看 Actions 后重试组包。') from error


def successful_push(revision):
    query = urlencode({'head_sha': revision, 'branch': 'main', 'event': 'push', 'per_page': 100})
    runs = public_get('/actions/workflows/ci.yml/runs?' + query)['workflow_runs']
    run = next((run for run in runs if (
        run['head_sha'] == revision and run['head_branch'] == 'main' and run['event'] == 'push'
        and (run.get('head_repository') or {}).get('full_name') == REPO
    )), None)
    if not run or run['status'] != 'completed' or run['conclusion'] != 'success':
        raise ValueError('该提交的 main push CI 尚未成功。')
    jobs = public_get(
        f'/actions/runs/{run["id"]}/attempts/{run["run_attempt"]}/jobs?per_page=100',
    )['jobs']
    if not any(job['name'] == 'test-and-build' and job['status'] == 'completed'
               and job['conclusion'] == 'success' for job in jobs):
        raise ValueError('该提交的 main push 未通过 test-and-build。')
    return run['id']


def verify_main(repo, revision):
    if git(repo, 'cat-file', '-t', revision).strip() != b'commit' or subprocess.run(
        ['git', '-C', repo, 'merge-base', '--is-ancestor', revision, 'refs/remotes/origin/main'],
        capture_output=True,
    ).returncode:
        raise ValueError('提交不在 origin/main 的历史中。')
    return successful_push(revision)


def export_source(repo, revision, source):
    # Never build the current checkout or pass deployment files to Docker.
    stream = io.BytesIO(git(repo, 'archive', '--format=tar', revision))
    with tarfile.open(fileobj=stream) as archive:
        for item in archive:
            if item.isdir() or PurePosixPath(item.name).parts[0] not in BUILD_INPUTS:
                continue
            if not item.isfile():
                raise ValueError(f'构建输入必须是普通文件：{item.name}')
            archive.extract(item, source, filter='data')


def regular_files(root, paths):
    for name in paths:
        candidate = root / name
        if not candidate.is_file() or candidate.resolve() != candidate:
            raise ValueError(f'发布布局缺少普通文件：{name}')


def export_deploy(repo, revision, bundle):
    stream = io.BytesIO(git(repo, 'archive', '--format=tar', revision, 'deploy'))
    with tarfile.open(fileobj=stream) as archive:
        for item in archive:
            if item.isdir():
                continue
            path = PurePosixPath(item.name)
            # The local configuration example is never deployed. Do not allow other JSON files.
            if item.isfile() and item.name == 'deploy/portal.config.example.json':
                continue
            example_env = path.name.endswith('.env.example')
            brand_image = path.parent == BRAND_DIR and path.suffix in BRAND_SUFFIXES
            if (not item.isfile() or path.parts[0] != 'deploy' or '..' in path.parts
                    or any(part.startswith('.') for part in path.parts)
                    or (path.suffix not in DEPLOY_SUFFIXES and not example_env and not brand_image)):
                raise ValueError(f'部署包包含未获支持的文件：{item.name}')
            contents = archive.extractfile(item).read()
            text = contents.decode(errors='replace' if path.suffix == '.webp' else 'strict')
            if PRIVATE_KEY.search(text):
                raise ValueError(f'部署包中含有私钥：{item.name}')
            if path.suffix in {'.yaml', '.yml'} or example_env:
                for match in CREDENTIAL_FIELD.finditer(text):
                    value = re.split(r'[ \t]+#', match[1], maxsplit=1)[0].strip()
                    if len(value) >= 2 and value.startswith(('"', "'")) and value[-1] == value[0]:
                        value = value[1:-1]
                    if value and not CREDENTIAL_TEMPLATE_VALUE.fullmatch(value):
                        raise ValueError(f'部署模板中含凭据字面值：{item.name}')
            target = bundle.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
            target.chmod(item.mode & 0o777)


def build_image(source, revision, archive, env):
    tag = f'portal:{revision}'
    subprocess.run(['docker', 'build', '-f', 'Dockerfile', '-t', tag, '.'], cwd=source, env=env, check=True)
    image_id = subprocess.check_output(
        ['docker', 'image', 'inspect', '--format', '{{.Id}}', tag], env=env, text=True,
    ).strip()
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
        raise ValueError('无法读到构建镜像的 SHA-256。')
    with subprocess.Popen(['docker', 'save', tag], env=env, stdout=subprocess.PIPE) as saved:
        with gzip.open(archive, 'wb', compresslevel=6) as compressed:
            shutil.copyfileobj(saved.stdout, compressed, length=1024 * 1024)
        if saved.wait() != 0:
            raise RuntimeError('导出门户镜像失败。')
    return image_id


def package(repo, revision, run_id, output, env):
    if output.exists() or output.is_symlink():
        raise ValueError('发布目录已存在，请使用新的工作目录。')
    with tempfile.TemporaryDirectory(prefix='portal-package-', dir=output.parent) as temp:
        source = Path(temp) / 'source'
        export_source(repo, revision, source)
        regular_files(source, ('Dockerfile', 'identity/policy.py'))
        bundle = Path(temp) / 'bundle'
        bundle.mkdir()
        export_deploy(repo, revision, bundle)
        regular_files(bundle, DEPLOY_FILES)
        (bundle / 'identity').mkdir()
        shutil.copyfile(source / 'identity/policy.py', bundle / 'identity/policy.py')
        archive = bundle / 'image.tar.gz'
        image_id = build_image(source, revision, archive, env)
        with archive.open('rb') as data:
            archive_hash = hashlib.file_digest(data, 'sha256').hexdigest()
        for name in ('revision', 'deploy-revision'):
            (bundle / name).write_text(revision + '\n')
        (bundle / 'source.json').write_text(json.dumps({
            'sha': revision,
            'ci_run_id': run_id,
            'image_sha256': image_id,
            'archive_sha256': archive_hash,
        }, indent=2) + '\n')
        bundle.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--sha', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        revision = full_sha(args.sha)
        repo = Path(__file__).resolve().parents[1]
        run_id = verify_main(repo, revision)
        output = args.output.parent.resolve() / args.output.name
        env = {key: value for key, value in os.environ.items()
               if not key.startswith('GIT_') and key not in ('GH_TOKEN', 'GITHUB_TOKEN')}
        package(repo, revision, run_id, output, env)
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{error}\n')
    print(f'Portal package {revision} ready (CI {run_id}).')


if __name__ == '__main__':
    main()

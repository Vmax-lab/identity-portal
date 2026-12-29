import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler

from deploy import package

ROOT = Path(__file__).resolve().parents[1]


class PackageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.output = self.root / 'release'
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.test')
        self.files = {
            'Dockerfile': 'FROM scratch\n',
            'identity/policy.py': 'POLICY = 1\n',
            'deploy/portal.config.example.json': '{}',
            **{name: 'services: {}\n' for name in package.DEPLOY_FILES},
        }
        self.sha = self.commit(self.files)
        self.git('update-ref', 'refs/remotes/origin/main', self.sha)

    def git(self, *args):
        return subprocess.check_output([
            'git', '-C', self.repo, '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', *args,
        ], text=True).strip()

    def commit(self, files):
        for relative, data in files.items():
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data if isinstance(data, bytes) else data.encode())
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')

    def assemble(self, sha):
        package.package(self.repo, sha, 42, self.output, os.environ.copy())

    def test_only_full_commit_in_origin_main_before_ci(self):
        self.assertEqual(package.full_sha(self.sha.upper()), self.sha)
        for value in (self.sha[:8], 'main', self.sha + '\n', 'g' * 40):
            with self.subTest(value=value), self.assertRaises(ValueError):
                package.full_sha(value)
        self.git('switch', '-qc', 'topic')
        other = self.commit({'deploy/README.md': 'unmerged\n'})
        self.git('tag', '-a', 'tag', self.sha, '-m', 'fixture')
        with patch.object(package, 'successful_push') as ci:
            for ref in (other, self.git('rev-parse', 'tag')):
                with self.subTest(ref=ref), self.assertRaises(ValueError):
                    package.verify_main(self.repo, ref)
            ci.assert_not_called()

    def test_requires_successful_main_push_and_build_job_for_exact_sha_and_attempt(self):
        run = {'id': 42, 'run_attempt': 2, 'head_sha': self.sha, 'status': 'completed',
               'head_branch': 'main', 'event': 'push', 'conclusion': 'success',
               'head_repository': {'full_name': package.REPO}}
        job = {'name': 'test-and-build', 'status': 'completed', 'conclusion': 'success'}
        for change in ({'conclusion': 'failure'}, {'status': 'in_progress'}, {'event': 'pull_request'},
                       {'head_branch': 'topic'}, {'head_sha': 'a' * 40}, {'head_repository': None},
                       {'head_repository': {'full_name': 'fork/identity-portal'}}):
            with self.subTest(change=change), patch.object(package, 'public_get', return_value={
                'workflow_runs': [{**run, **change}],
            }), self.assertRaisesRegex(ValueError, 'main push CI'):
                package.successful_push(self.sha)
        for change in ({'conclusion': 'skipped'}, {'status': 'queued'}, {'name': 'other'}):
            with self.subTest(change=change), patch.object(package, 'public_get', side_effect=[
                {'workflow_runs': [run]}, {'jobs': [{**job, **change}]},
            ]), self.assertRaisesRegex(ValueError, 'test-and-build'):
                package.successful_push(self.sha)
        with patch.object(package, 'public_get', side_effect=[
            {'workflow_runs': [run]}, {'jobs': [job]},
        ]) as get:
            self.assertEqual(package.verify_main(self.repo, self.sha), 42)
            self.assertIn('event=push', get.call_args_list[0].args[0])
            self.assertEqual(get.call_args_list[1].args[0], '/actions/runs/42/attempts/2/jobs?per_page=100')

    def test_ci_lookup_is_anonymous_without_token(self):
        for env in ({}, {'GITHUB_TOKEN': ''}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), patch.object(
                package, 'urlopen', return_value=io.BytesIO(b'{"jobs": []}'),
            ) as open_url:
                self.assertEqual(package.public_get('/jobs'), {'jobs': []})
                self.assertFalse(open_url.call_args.args[0].has_header('Authorization'))

    def test_ci_token_is_only_sent_on_the_original_request(self):
        with patch.dict(os.environ, {'GITHUB_TOKEN': 'fixture'}), patch.object(
            package, 'urlopen', return_value=io.BytesIO(b'{"jobs": []}'),
        ) as open_url:
            self.assertEqual(package.public_get('/jobs'), {'jobs': []})
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, package.API_URL + '/jobs')
        self.assertEqual(request.get_header('Authorization'), 'Bearer fixture')
        for target in (package.API_URL + '/next', 'https://redirect.example.test/jobs'):
            redirected = HTTPRedirectHandler().redirect_request(request, None, 302, 'Found', {}, target)
            self.assertFalse(redirected.has_header('Authorization'))

    def test_denied_ci_lookup_stops_without_retry_or_token_output(self):
        denied = HTTPError('test', 403, 'denied', {}, None)
        with patch.dict(os.environ, {'GITHUB_TOKEN': 'fixture'}), patch.object(
            package, 'urlopen', side_effect=denied,
        ) as open_url, self.assertRaises(RuntimeError) as error:
            package.public_get('/jobs')
        open_url.assert_called_once()
        self.assertNotIn('fixture', str(error.exception))

    def test_cli_keeps_token_out_of_docker_and_logs(self):
        argv = ['package.py', '--sha', self.sha, '--output', str(self.output)]
        with (
            patch.dict(os.environ, {'GITHUB_TOKEN': 'fixture-only'}),
            patch('sys.argv', argv),
            patch('sys.stdout', new_callable=io.StringIO) as stdout,
            patch('sys.stderr', new_callable=io.StringIO) as stderr,
            patch.object(package, '__file__', str(self.repo / 'deploy/package.py')),
            patch.object(package, 'successful_push', return_value=42),
            patch.object(package, 'build_image', side_effect=RuntimeError('build failed')) as build,
            self.assertRaises(SystemExit) as caught,
        ):
            package.main()
        self.assertEqual(caught.exception.code, 1)
        build.assert_called_once()
        self.assertNotIn('GITHUB_TOKEN', build.call_args.args[-1])
        self.assertNotIn('fixture-only', stdout.getvalue() + stderr.getvalue())

    def test_one_historical_tree_for_build_policy_and_deploy(self):
        latest = self.commit({'identity/policy.py': 'POLICY = 2\n', 'Dockerfile': 'new\n',
                              'deploy/portal.compose.yaml': 'new\n'})
        self.git('update-ref', 'refs/remotes/origin/main', latest)
        (self.repo / 'deploy/portal.compose.yaml').write_text('dirty\n')
        (self.repo / 'deploy/local.env').write_text('excluded\n')
        (self.repo / 'identity/local.py').write_text('excluded\n')
        digest = 'sha256:' + 'a' * 64

        def build(source, sha, archive, env):
            self.assertEqual(sha, self.sha)
            for name in ('Dockerfile', 'identity/policy.py'):
                self.assertEqual((source / name).read_text(), self.files[name])
            for name in ('.git', 'identity/local.py', 'deploy'):
                self.assertFalse((source / name).exists())
            self.assertFalse(self.output.exists())
            archive.write_bytes(gzip.compress(b'image'))
            return digest

        with patch.object(package, 'build_image', side_effect=build):
            self.assemble(self.sha)
        paths = {p.relative_to(self.output).as_posix() for p in self.output.rglob('*') if p.is_file()}
        self.assertEqual(paths, {'revision', 'deploy-revision', 'identity/policy.py', 'image.tar.gz',
                                 'source.json', *package.DEPLOY_FILES})
        for name in ('revision', 'deploy-revision'):
            self.assertEqual((self.output / name).read_text(), self.sha + '\n')
        for name in ('identity/policy.py', *package.DEPLOY_FILES):
            self.assertEqual((self.output / name).read_text(), self.files[name])
        archive = (self.output / 'image.tar.gz').read_bytes()
        self.assertEqual(gzip.decompress(archive), b'image')
        self.assertEqual(json.loads((self.output / 'source.json').read_text()), {
            'sha': self.sha, 'ci_run_id': 42, 'image_sha256': digest,
            'archive_sha256': hashlib.sha256(archive).hexdigest(),
        })
        with self.assertRaises(ValueError):
            self.assemble(self.sha)

    def test_missing_source_or_deploy_file_leaves_no_artifact(self):
        with patch.object(package, 'build_image') as build:
            for name in ('identity/policy.py', 'deploy/ops/media-leases.compose.yaml'):
                self.git('rm', '-q', name)
                sha = self.commit({})
                with self.assertRaisesRegex(ValueError, name):
                    self.assemble(sha)
                self.commit({name: self.files[name]})
            build.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_failed_docker_export_leaves_no_partial_bundle(self):
        with patch.object(package, 'build_image', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.assemble(self.sha)
        self.assertEqual(list(self.root.iterdir()), [self.repo])

    def test_only_sign_in_page_images_and_template_placeholders_are_exported(self):
        files = {name: (ROOT / name).read_bytes() for name in (
            'deploy/authentik/brand/dawn-logo.svg', 'deploy/authentik/brand/dawn-bg.webp')}
        files['deploy/backup.env.example'] = b'SMB_PASSWORD=<DEDICATED_SMB_PASSWORD>\n'
        files['deploy/config.yaml'] = b'environment:\n  PASSWORD: "${PASSWORD:?required}"\n'
        sha = self.commit(files)
        bundle = self.root / 'images'
        package.export_deploy(self.repo, sha, bundle)
        for name, data in files.items():
            self.assertEqual((bundle / name).read_bytes(), data)

    def test_unsafe_deployment_files_stop_before_build(self):
        cases = (
            ('backup.env.example', 'SMB_PASSWORD=literal\n', '凭据字面值'),
            ('portal.compose.yaml', 'environment:\n  PASSWORD: "abc"\n', '凭据字面值'),
            ('portal.compose.yaml', 'environment:\n  PASSWORD: "<APP_PASSWORD>#suffix"\n', '凭据字面值'),
            ('ops/extra.py', '# -----BEGIN RSA PRIVATE KEY-----\n', '私钥'),
            ('ops/diagram.svg', '<svg/>', '未获支持'),
            ('local.json', '{}', '未获支持'),
            ('.hidden.py', '', '未获支持'),
        )
        with patch.object(package, 'build_image') as build:
            for name, content, error in cases:
                self.git('switch', '--detach', '-q', self.sha)
                sha = self.commit({'deploy/' + name: content})
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, error):
                    self.assemble(sha)
            self.git('switch', '--detach', '-q', self.sha)
            (self.repo / 'deploy/link.py').symlink_to('../identity/policy.py')
            with self.assertRaisesRegex(ValueError, '未获支持.*link.py'):
                self.assemble(self.commit({}))
            build.assert_not_called()
        self.assertFalse(self.output.exists())

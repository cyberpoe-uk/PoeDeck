import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class PoeDeckLauncherTests(unittest.TestCase):
    def test_stable_tag_selection_and_dry_run(self):
        launcher = Path(os.environ.get('POEDECK_TEST_LAUNCHER',
                        Path(__file__).resolve().parents[1] / 'bootstrap.sh'))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / 'repository'
            repo.mkdir()
            git = shutil.which('git')

            def run_git(*args):
                return subprocess.check_output([git, '-C', str(repo), *args], text=True).strip()

            run_git('init', '-q')
            run_git('config', 'user.name', 'Launcher test')
            run_git('config', 'user.email', 'launcher@example.invalid')
            marker = root / 'installer-ran'
            (repo / 'install.sh').write_text(f'#!/bin/bash\ntouch "{marker}"\n')
            run_git('add', 'install.sh')
            run_git('commit', '-qm', 'Fixture installer')
            for tag in ('v0.1.0', 'v0.9.0', 'v0.10.0', 'v99.0.0-rc1', 'preview'):
                run_git('tag', '-a', tag, '-m', tag)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            shim = bin_dir / 'git'
            shim.write_text('#!/bin/bash\nargs=()\nfor arg; do\n'
                            '  if [[ "$arg" == https://github.com/cyberpoe-uk/PoeDeck.git ]]; then\n'
                            '    args+=("$POEDECK_FIXTURE")\n'
                            '  else args+=("$arg"); fi\ndone\n'
                            f'exec "{git}" "${{args[@]}}"\n')
            shim.chmod(0o755)
            env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}',
                       POEDECK_FIXTURE=repo.as_uri())
            result = subprocess.run(['bash', str(launcher), '--dry-run'],
                                    env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Verified PoeDeck v0.10.0:', result.stdout)
            self.assertIn(run_git('rev-parse', 'v0.10.0'), result.stdout)
            self.assertIn(run_git('rev-parse', 'HEAD'), result.stdout)
            self.assertFalse(marker.exists(), 'Dry run executed the installer')
            for tag in ('v0.1.0', 'v0.9.0', 'v0.10.0'):
                run_git('tag', '-d', tag)
            result = subprocess.run(['bash', str(launcher), '--dry-run'],
                                    env=env, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('No stable PoeDeck release tag', result.stderr)
            self.assertFalse(marker.exists())


if __name__ == '__main__':
    unittest.main()

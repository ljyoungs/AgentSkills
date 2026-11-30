"""Prepare a reviewed test copy and run NVIDIA SkillEvaluator by explicit opt-in."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from grader import dataset, expected, grade, CASES

VERSION = '1.2.1'


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def files(root):
    if not root.is_dir() or root.is_symlink():
        raise ValueError('expected a real directory')
    result = {}
    total = 0
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root)
        if any(part.startswith('.') or part in ('__pycache__', 'node_modules', 'evals', 'results') for part in rel.parts):
            continue
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError('unsupported file: ' + rel.as_posix())
        if p.is_file():
            size = p.stat().st_size
            total += size
            if total > 50 * 1024 * 1024 or len(result) >= 1000:
                raise ValueError('package size limit exceeded')
            if p.suffix.lower() in ('.pem', '.key', '.pfx', '.p12'):
                raise ValueError('possible private credential: ' + rel.as_posix())
            result[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return result


def prepare(source, output):
    if source.is_symlink():
        raise ValueError('source must not be a symlink')
    source, output = source.resolve(), output.resolve()
    if output.exists() or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('use a fresh output directory outside the original skill')
    manifest = files(source)
    if 'SKILL.md' not in manifest:
        raise ValueError('SKILL.md missing')
    text = (source / 'SKILL.md').read_text(encoding='utf-8')
    header = re.match(r'\A---\s*\n(.*?)\n---', text, re.S)
    name = re.search(r'^name:\s*([a-z0-9-]+)\s*$', header[1], re.M) if header else None
    if not name or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name[1]):
        raise ValueError('SKILL.md needs a standard name')
    output.mkdir(parents=True, exist_ok=False)
    target = output / name[1]
    target.mkdir()
    for rel in manifest:
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, dest)
    if files(target) != manifest:
        raise ValueError('source changed during copy; discard this output')
    ev = target / 'evals'
    ev.mkdir()
    dump(ev / 'evals.json', dataset(name[1]))
    shutil.copyfile(Path(__file__).with_name('grader.py'), ev / 'grader.py')
    (ev / 'config.yml').write_text('schema_version: 1\ngrading:\n  mode: default_plus_custom\n', encoding='utf-8')
    dump(output / 'manifest.json', {'skill': name[1], 'engine': VERSION, 'files': manifest,
         'evals': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in ev.iterdir()}})
    print('Prepared:', target, '\nReview all copied files and the 10 cases before running. No agent was executed.')


def run(args):
    root = args.prepared.resolve()
    meta = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    name = meta['skill']
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or meta['engine'] != VERSION:
        raise ValueError('invalid manifest or engine version')
    target = root / name
    ev = target / 'evals'
    if ev.is_symlink() or any(p.is_symlink() or not p.is_file() for p in ev.iterdir()):
        raise ValueError('invalid evals directory')
    if files(target) != meta['files'] or {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in ev.iterdir()} != meta['evals']:
        raise ValueError('prepared inputs changed; prepare again')
    results = root / 'results'
    if results.exists():
        raise ValueError('results already exist; prepare a fresh run')
    cmd = ['skillevaluator', 'tier3', 'evaluate', str(target), '--agents', args.agent,
           '--model', args.model, '--env-mode', 'docker', '--max-cases', str(args.cases),
           '--n-attempts', str(args.attempts), '--n-concurrent', '1', '--no-stop-on-pass',
           '--grading-mode', 'default_plus_custom', '--results-dir', str(results), '--harbor-keep-jobs']
    print(json.dumps({'command': cmd, 'planned_agent_trials': 2 * args.cases * args.attempts,
                      'note': 'planned trials only; model/judge calls and monetary cost are not bounded by this count'}, ensure_ascii=False))
    if not args.execute:
        return 0
    if not args.reviewed or not sys.platform.startswith('linux'):
        raise ValueError('live run requires reviewed inputs and isolated Linux Docker host; no Windows host execution')
    version = subprocess.check_output(['skillevaluator', '--version'], text=True).strip()
    if not re.search(r'(?<![\d.])' + re.escape(VERSION) + r'(?![\d.])', version):
        raise ValueError('expected skillevaluator ' + VERSION)
    check = subprocess.run(['skillevaluator', 'tier3', 'validate', str(target), '--strict'], check=False)
    if check.returncode:
        print('Dataset preflight failed; no live run started.', file=sys.stderr)
        return check.returncode
    code = subprocess.run(cmd, check=False).returncode
    print('Engine exit:', code, '; inspect native result.json, report.html and retained trials under', results)
    return code


def selftest():
    import tempfile
    checks = 0
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / 'report.json'
        for case in CASES:
            dump(p, expected(case))
            assert grade(case, p)[0]['records_exact'] == 1, case
            checks += 1
            dump(p, {'answer': 41} if case == 'negative' else {'records': []})
            assert grade(case, p)[0]['records_exact'] == 0, case
            checks += 1
        for invalid in ('{"records":[],"records":[]}', '{', '{"records":[{"id":"R01","date":"2026-01-02","amount":12.5,"source":"A"}]}'):
            p.write_text(invalid, encoding='utf-8')
            assert grade('basic', p)[0]['records_exact'] == 0
            checks += 1
        p.unlink()
        assert grade('basic', p)[0]['records_exact'] == 0
        checks += 1
        source = Path(tmp) / 'source'
        source.mkdir()
        (source / 'SKILL.md').write_text('---\nname: demo\ndescription: demo\n---\n', encoding='utf-8')
        prepare(source, Path(tmp) / 'prepared')
        assert len(json.loads((Path(tmp) / 'prepared/demo/evals/evals.json').read_text())['evals']) == 10
        checks += 1
    print(f'{checks} offline checks passed; no Agent, API, NVIDIA runtime or payment was tested.')
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    sub.add_parser('selftest')
    prep = sub.add_parser('prepare')
    prep.add_argument('skill', type=Path)
    prep.add_argument('output', type=Path)
    live = sub.add_parser('run')
    live.add_argument('prepared', type=Path)
    live.add_argument('--agent', choices=('codex', 'claude-code', 'opencode'), default='codex')
    live.add_argument('--model', required=True)
    live.add_argument('--cases', type=int, choices=range(1, 11), default=3)
    live.add_argument('--attempts', type=int, choices=range(1, 4), default=1)
    live.add_argument('--execute', action='store_true')
    live.add_argument('--reviewed', action='store_true')
    args = p.parse_args()
    try:
        if args.action == 'selftest':
            return selftest()
        if args.action == 'prepare':
            prepare(args.skill, args.output)
            return 0
        return run(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print('Blocked:', exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())

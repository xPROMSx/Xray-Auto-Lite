"""Run registered active LITE tests once; fail on missing or duplicate classes."""
import argparse
import importlib
import inspect
from pathlib import Path
import sys
import unittest

SUITES = {
    'nonroot': (
        'test_foundation.Foundation',
        'test_release.Release',
        'test_xray_pin.XrayPin',
        'test_connections.Connections',
        'test_lite_config.LiteConfig',
        'test_install_failures.InstallFailures',
        'test_update.Update',
        'test_lite_security.LiteSecurity',
        'test_backup.Backup',
        'test_git_identity.GitIdentity',
        'test_fresh_local.FreshLocalRunner',
        'test_cover_sites.CoverResources',
    ),
    'covers': ('test_cover_sites.CoverVariants',),
}


def collect():
    directory = Path(__file__).resolve().parent
    sys.path.insert(0, str(directory))
    classes = {}
    for path in sorted(directory.glob('test_*.py')):
        module = importlib.import_module(path.stem)
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, unittest.TestCase) and cls.__module__ == module.__name__:
                classes[f'{module.__name__}.{cls.__qualname__}'] = cls
    registered = [name for names in SUITES.values() for name in names]
    if len(registered) != len(set(registered)) or set(registered) != set(classes):
        raise ValueError(f'Test registry mismatch: unassigned {sorted(set(classes) - set(registered))}; stale {sorted(set(registered) - set(classes))}')
    loader = unittest.TestLoader()
    suites = {}
    for name, names in SUITES.items():
        tests = []
        for cls in names:
            if not loader.getTestCaseNames(classes[cls]):
                raise ValueError(f'TestCase has no methods: {cls}')
            tests.extend(loader.loadTestsFromTestCase(classes[cls]))
        suites[name] = tests
    if loader.errors:
        raise ValueError('Test collection errors: ' + '\n'.join(loader.errors))
    print('COMPLETENESS: PASS', flush=True)
    return suites


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check-completeness', action='store_true')
    mode.add_argument('--suite', choices=SUITES)
    parser.add_argument('--test', action='append', metavar='ID')
    args = parser.parse_args()
    if args.test and not args.suite:
        parser.error('--test requires --suite')
    try:
        suites = collect()
    except (Exception, SystemExit) as error:
        print(f'COMPLETENESS: FAIL — {error}', file=sys.stderr)
        return 1
    if args.check_completeness:
        return 0
    tests = suites[args.suite]
    if args.test:
        requested = set(args.test)
        matched = set()
        selected = []
        for test in tests:
            selectors = requested & {test.id(), test.id().rsplit('.', 1)[0]}
            if selectors:
                matched.update(selectors)
                selected.append(test)
        if requested - matched:
            parser.error('Unknown test ID: ' + ', '.join(sorted(requested - matched)))
        tests = selected
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(tests))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())

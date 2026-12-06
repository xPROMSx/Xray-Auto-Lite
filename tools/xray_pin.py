"""Update the existing Xray pin from GitHub release metadata; no runtime dependency."""
import json
from pathlib import Path
import re
import sys

PIN = Path('assets/lite/install.py')
VERSION = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
DIGEST = re.compile(r'[0-9a-f]{64}')


def version_key(tag):
    match = VERSION.fullmatch(tag) if isinstance(tag, str) else None
    if not match:
        raise ValueError('Expected a numeric Xray version vMAJOR.MINOR.PATCH')
    return tuple(map(int, match.groups()))


def read_pin(source):
    def value(name, pattern):
        values = re.findall(rf"^{name} = '([^']+)'$", source, re.M)
        if len(values) != 1 or not pattern.fullmatch(values[0]):
            raise ValueError(f'Invalid {PIN}: {name}')
        return values[0]
    return {'version': value('VERSION', VERSION), 'sha256': value('SHA256', DIGEST)}


def candidate(source, releases):
    pin = read_pin(source)
    published = [release for release in releases
                 if release.get('draft') is False and VERSION.fullmatch(release.get('tag_name', ''))]
    if not published:
        return None
    release = max(published, key=lambda item: version_key(item['tag_name']))
    version = release['tag_name']
    if version_key(version) <= version_key(pin['version']):
        return None
    assets = [asset for asset in release['assets'] if asset['name'] == 'Xray-linux-64.zip']
    if len(assets) != 1 or assets[0].get('state') != 'uploaded':
        raise ValueError('Expected one uploaded Xray-linux-64.zip asset')
    digest = assets[0].get('digest')
    if not isinstance(digest, str) or not digest.startswith('sha256:') or not DIGEST.fullmatch(digest[7:]):
        raise ValueError('Xray-linux-64.zip: missing or invalid SHA256 digest')
    return {'version': version, 'sha256': digest[7:]}


def replace_pin(source, pin):
    read_pin(source)
    source = re.sub(r"^VERSION = '[^']+'$", f"VERSION = '{pin['version']}'", source, flags=re.M)
    return re.sub(r"^SHA256 = '[^']+'$", f"SHA256 = '{pin['sha256']}'", source, flags=re.M)


def previous_pin(source, previous):
    old = read_pin(previous)
    new = read_pin(source)
    return old if version_key(old['version']) < version_key(new['version']) else None


def main():
    source = PIN.read_text()
    if sys.argv[1:] == ['bump']:
        pin = candidate(source, json.load(sys.stdin))
        if pin:
            PIN.write_text(replace_pin(source, pin))
            print(pin['version'])
    elif sys.argv[1:] == ['current']:
        print(json.dumps(read_pin(source)))
    elif sys.argv[1:] == ['previous']:
        pin = previous_pin(source, sys.stdin.read())
        if pin:
            print(json.dumps(pin))
    else:
        raise SystemExit('Usage: xray_pin.py bump|current|previous')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError) as error:
        sys.exit(f'Xray pin: {error}')

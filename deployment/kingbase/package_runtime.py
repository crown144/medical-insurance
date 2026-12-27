"""Build the two offline files for the existing Kingbase audit stack."""
import argparse
import json
import gzip
import lzma
import tempfile
from pathlib import Path

import package_full_release as bundle


def package(output, portal):
    bundle.FRONT = portal.resolve()
    assets = bundle.frontend_files()
    bundle.validate_feedback_portal(assets)
    if not any(b'/rule-issues/export/' in data for name, data in assets.items() if name.endswith('.js')):
        raise RuntimeError('Missing audit export UI')
    files = bundle.knowledge_files(bundle.AUDIT_FEEDBACK_APP_FILES)
    files.update(assets)
    for name in ('update_existing.py', 'prepare_audit_feedback.py', 'repair_portal.py'):
        files['deployment/kingbase/' + name] = (bundle.TOOLS / name).read_bytes()
    files['README.md'] = (bundle.TOOLS / 'runtime.md').read_bytes()
    template = (bundle.TOOLS / 'runtime_install.sh').read_text()
    manifest = bundle.manifest_for(files)
    version = 'yibao-' + bundle.digest((manifest + template).encode())[:12]
    info = json.dumps({'release': version, 'runtime_only': True, 'database_schema_changes': False,
                       'frontend_base': '/yibao/', 'frontend_api': '/yibao-api',
                       'backend_image': 'yibao:kingbase-test'}, indent=2).encode() + b'\n'
    for prefix in ('', 'frontend-dist/', str(bundle.APP) + '/'):
        files[prefix + 'DEPLOY_VERSION.json'] = info
    files['SHA256SUMS'] = bundle.manifest_for(files).encode()
    output.mkdir(parents=True, exist_ok=True)
    installer = output / 'deploy-yibao.sh'
    archive = output / (version + '.tar.xz')
    if any(output.iterdir()):
        raise RuntimeError('Choose an empty release directory')
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory) / 'payload.tar.gz'
        bundle.write_archive(temp, version, files)
        archive.write_bytes(lzma.compress(gzip.decompress(temp.read_bytes())))
    installer.write_text(template.replace('@@VERSION@@', version)
                         .replace('@@ARCHIVE@@', bundle.digest(archive.read_bytes()))
                         .replace('@@MANIFEST@@', bundle.digest(files['SHA256SUMS'])))
    installer.chmod(0o755)
    print(archive, installer, sep='\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--portal', type=Path, default=bundle.FRONT)
    args = parser.parse_args()
    package(args.output, args.portal)

"""Build a per-user, unsigned NSIS candidate from verified runtime archives."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
PYTHON_SHA = '9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38'
PILLOW_SHA = '9dda0788a9932776a75d8bcc020076edc308ce2508b51f6739a45e3158b3fc42'


def digest(file):
    with file.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def extract(archive, expected, target):
    if digest(archive) != expected:
        raise ValueError(f'Checksum mismatch for {archive.name}')
    target.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as zipped:
        for member in zipped.infolist():
            path = PurePosixPath(member.filename)
            if path.is_absolute() or any(part in ('.', '..') or ':' in part or '\\' in part for part in path.parts):
                raise ValueError('Unsafe runtime archive path')
        zipped.extractall(target)


def stage_source(target):
    listed = subprocess.check_output(['git','ls-files','-z','--cached','--others','--exclude-standard'],cwd=ROOT)
    for name in sorted(set(listed.decode('utf-8').split('\0'))):
        path = PurePosixPath(name)
        if not path.parts or (path.parts[0] not in ('config','localbot','sniper','desktop','experiments') and name!='data/synthetic-seed42.csv'):
            continue
        if len(path.parts) < 2 or 'tests' in path.parts or (path.parts[0]=='desktop' and len(path.parts)>2):
            continue
        if path.parts[0]=='desktop' and name.endswith(('package-lock.json','.md')):
            continue
        source = ROOT / path
        if not source.is_file() or not source.resolve().is_relative_to(ROOT):
            raise ValueError(f'Missing or external source {name}')
        destination = target / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    shutil.copyfile(ROOT/'packaging/windows/Launch.cmd', target/'Launch.cmd')
    for name in ('LICENSE', 'THIRD_PARTY_NOTICES.md'):
        shutil.copyfile(ROOT/name, target/name)
    for path in sorted((ROOT/'docs').glob('USER_GUIDE_*.md')):
        dest=target/'docs'/path.name
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(path,dest)


def nsis_manifest(payload):
    manifest = {name.relative_to(payload).as_posix():digest(name) for name in sorted(payload.rglob('*')) if name.is_file()}
    (payload/'payload-sha256.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    files = [name for name in sorted(payload.rglob('*')) if name.is_file()]
    install, uninstall, directories = [], [], set()
    for name in files:
        relative = name.relative_to(payload)
        dest = '$INSTDIR' if relative.parent==Path('.') else '$INSTDIR\\'+str(relative.parent)
        install.extend([f'SetOutPath "{dest}"',f'File "{name}"'])
        uninstall.append(f'Delete "{dest}\\{relative.name}"')
        directories.update(relative.parents)
    uninstall.extend(f'RMDir "$INSTDIR\\{directory}"' for directory in sorted(
        directories-{Path('.')},key=lambda item:(len(item.parts),str(item)),reverse=True))
    for name,lines in [('install-files.nsh',install),('uninstall-files.nsh',uninstall)]:
        (payload/name).write_text('\n'.join(lines)+'\n',encoding='utf-8-sig')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('makensis','python','electron','pillow','output'):
        parser.add_argument('--'+arg,type=Path,required=True)
    parser.add_argument('--electron-sha256',required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix='sniper-build-') as directory:
        payload = Path(directory)
        stage_source(payload)
        extract(args.python,PYTHON_SHA,payload/'python')
        extract(args.pillow,PILLOW_SHA,payload/'python/site-packages')
        (payload/'python/python313._pth').write_text('python313.zip\n.\n..\nsite-packages\n',encoding='ascii')
        runtime=payload/'desktop/runtime'
        extract(args.electron,args.electron_sha256,runtime)
        expected=json.loads((payload/'desktop/package.json').read_text(encoding='utf-8'))['devDependencies']['electron']
        if (runtime/'version').read_text(encoding='utf-8').strip()!=expected:
            raise ValueError('Electron version differs from the desktop pin')
        subprocess.run([str(payload/'python/python.exe'),'-B','-c',
            "from localbot import server; from localbot.signal_presentation import pillow_image_status; "
            "from pathlib import Path; assert Path('data/synthetic-seed42.csv').is_file(); assert pillow_image_status()=='available'"],
            cwd=payload,check=True,timeout=15)
        nsis_manifest(payload)
        staged=payload/output.name
        subprocess.run([str(args.makensis.resolve()),'/V2',f'/DPayload={payload}',f'/DOutput={staged}',
                        str(ROOT/'packaging/windows/setup.nsi')],check=True)
        pending=output.with_suffix('.pending')
        shutil.copyfile(staged,pending)
        pending.replace(output)
    print(json.dumps({'installer':str(output),'sha256':digest(output),'electron':expected,'python':'3.13.17'}))


if __name__=='__main__':
    main()

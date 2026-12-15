"""Install the pinned Windows runtime once. No downloads on normal launches."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERSION = '43.4.0'
ARCHIVE = f'electron-v{VERSION}-win32-x64.zip'
SHA256 = 'ef0709cfa719739acce73de6f9b684304baf38c6454376638a70d34a7cecffe0'
HOME = ROOT / '.tmp/carrot_desktop'
RUNTIME = HOME / f'electron-{VERSION}'


def verified(path):
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
        return digest.hexdigest() == SHA256


def prepare():
    exe = RUNTIME / 'electron.exe'
    if exe.is_file():
        return exe
    HOME.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(HOME).free < 10 * 1024**3:
        raise OSError('安装桌面组件需要项目盘至少有 10 GiB 可用空间')
    cache = Path(os.environ['LOCALAPPDATA']) / 'electron/Cache'
    # This installer exclusively owns the staging directory until the atomic rename.
    with tempfile.TemporaryDirectory(dir=HOME, prefix='install-') as stage:
        work = Path(stage).resolve()
        if work.parent != HOME.resolve():
            raise OSError('桌面组件临时目录异常')
        archive = next((p for p in cache.glob('*/' + ARCHIVE) if verified(p)), None)
        if not archive:
            archive = work / ARCHIVE
            with urlopen(f'https://github.com/electron/electron/releases/download/v{VERSION}/{ARCHIVE}',
                         timeout=60) as response, archive.open('wb') as out:
                shutil.copyfileobj(response, out)
            if not verified(archive):
                raise OSError('桌面组件校验失败，已停止安装')
        build = work / 'runtime'
        with ZipFile(archive) as package:
            package.extractall(build)
        if not (build / exe.name).is_file():
            raise OSError('桌面组件缺失')
        try:
            build.rename(RUNTIME)
        except FileExistsError:
            if not exe.is_file():
                raise
    return exe


if __name__ == '__main__':
    import argparse
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(prepare())

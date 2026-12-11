#!/usr/bin/env python3
"""Build the owner root chain of this board inside the build tree.

With CONFIG_XNU_VERIFIED_ROOT_PROBE on, the kernel links the UFS driver with its block device
classes, and those import the verified root: the key, the signed hash tables of both root
images and the XNU crypto bridge (libVerifiedRootProbe.a). The root audit of the kernel asks
the read-only block transport whether a volume is authenticated, and that is the verified
VirtioMmioBlock bundle. The reference board builds both by hand before a build; this entry is
the same chain as one kernel archive step, so a clean cloud runner can build a root image:

  1. extract the OS and the Cryptex1,SystemOS members of the IPSW, checked against the pins
     of the OS profile (unixnu ipsw fetch);
  2. stage both where the policy builders of the base repository read them;
  3. make the owner key and the host verifier (kits/VerifiedRoot/tests/check.py). The key is
     made here, in the tree: every build signs with a key of its own and the private key
     leaves with the build tree. The kernel carries the public anchor and the signed tables;
  4. attach the OS image read-only at .cache/firmware/target-volumes/os-mount;
  5. sign and verify every block of both images (build-owner-os-policy.py and
     build-owner-systemos-policy.py);
  6. collect both policies into libVerifiedRootProbe.a (build-verified-root-probe.py);
  7. build the verified VirtioMmioBlock bundle (build-arm-driver.py). Its IOStorageFamily
     bindings are the archive entry that follows this one.

Nothing is written to a device and no Apple image is modified: the policies sign the images
as they are, and the kernel verifies the flashed copies against them block by block.
"""
import hashlib
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The OS profile's IPSW, named as its manifest names the two root images. sha256 is the
# [ipsw.sha256] pin of the profile; image is the digest and bytes the length of the raw disk.
BUILD = '21H461'
MEMBERS = {
    'OS': dict(name='044-76040-038.dmg',
               sha256='3f99b859c9728379110b66657c7b15285bcb1925ad8b5726542e2cdcf8b1028d',
               image='e5634d04a8ac35f024845f583394e0a35deb26a04cb0c00286a8674e25a9a4f2',
               volume='04769D26-2CA0-4825-B443-E2E5F88300F2', bytes=6077580800),
    'Cryptex1,SystemOS': dict(name='044-76034-038.dmg',
                              sha256='b4908cde41d23e6bc05e6af51a2c9eeb00cf0f863a6a18b1600c96a3fd70414f',
                              image='b4908cde41d23e6bc05e6af51a2c9eeb00cf0f863a6a18b1600c96a3fd70414f',
                              volume='8846FE78-2910-4297-AF97-D59BB6F8FC16', bytes=3303014400),
}
POLICIES = {'OS': 'verified-root-os', 'Cryptex1,SystemOS': 'verified-root-systemos'}
ARCHIVES = {'XNU_VERIFIED_ROOT_ARCHIVE': 'verified-root-os-xnu-bundle/libVerifiedRootProbe.a',
            'XNU_NATIVE_VIRTIO_BLOCK_ARCHIVE': 'virtio-mmio-block-verified-bundle/libVirtioMmioBlock.a'}


def require(value, message):
    if not value:
        raise SystemExit(message)


def run(command, cwd=None, env=None):
    subprocess.run([str(part) for part in command], cwd=cwd, env=env, check=True)


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def repository():
    """The UniXNU checkout: the nearest parent of the tree that holds the command."""
    for parent in ROOT.parents:
        if (parent / 'components.toml').is_file() and (parent / 'unixnu').is_file():
            return parent
    raise SystemExit('the UniXNU repository was not found above the build tree')


def same(first, second):
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def attachments(source):
    """Whole-disk devices of the attachments of SOURCE; a run that was interrupted leaves one behind."""
    devices = []
    for image in plistlib.loads(subprocess.check_output(['hdiutil', 'info', '-plist']))['images']:
        if not image.get('image-path') or Path(image['image-path']).resolve() != source.resolve():
            continue
        entities = image.get('system-entities', [])
        whole = [entry['dev-entry'] for entry in entities if entry.get('content-hint') == 'GUID_partition_scheme']
        devices += whole or [entry['dev-entry'] for entry in entities if 'dev-entry' in entry]
    return sorted(set(devices))


def detach(source):
    for device in attachments(source):
        subprocess.run(['hdiutil', 'detach', device], capture_output=True)


def extract(repo, device):
    """Both members in the IPSW cache of the checkout, each checked against its pin."""
    run([sys.executable, repo / 'unixnu', 'ipsw', 'fetch', '-D', device, *MEMBERS], cwd=repo)
    cache = Path(os.environ.get('UNIXNU_OUT') or repo / 'out') / 'ipsw' / BUILD
    paths = {}
    for component, member in MEMBERS.items():
        path = cache / member['name']
        require(path.is_file(), f'{path} is missing after the extraction')
        try:
            sidecar = json.loads(path.with_suffix(path.suffix + '.json').read_text())
        except (OSError, ValueError):
            sidecar = {}
        # The extraction records the digest it verified; without that record the file is read again.
        pinned = sidecar.get('sha256') == member['sha256'] and sidecar.get('size') == path.stat().st_size
        require(pinned or sha256(path) == member['sha256'], f'{path.name} differs from the pin of the OS profile')
        paths[component] = path
    return paths


def stage(paths, volumes):
    """Put both members where the policy builders read them: a hard link, or a copy across file systems."""
    volumes.mkdir(parents=True, exist_ok=True)
    staged = {}
    for component, member in MEMBERS.items():
        source, target = paths[component], volumes / member['name']
        if target.exists() and not (same(target, source) or sha256(target) == member['sha256']):
            target.unlink()
        if not target.exists():
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)
        staged[component] = target
    return staged


def openssl_prefix():
    """An OpenSSL 3 of this machine: what kits/VerifiedRoot/tests/check.py builds its verifier against."""
    candidates = []
    brew = shutil.which('brew')
    if brew:
        for formula in ('openssl@3', 'openssl'):
            result = subprocess.run([brew, '--prefix', formula], capture_output=True, text=True)
            if result.returncode == 0:
                candidates.append(Path(result.stdout.strip()))
    candidates += [Path(name) for name in ('/opt/homebrew/opt/openssl@3', '/usr/local/opt/openssl@3',
                                           '/opt/homebrew/opt/openssl', '/usr/local/opt/openssl')]
    for candidate in candidates:
        # core_names.h is an OpenSSL 3 header; macOS itself ships LibreSSL, which has none.
        if (candidate / 'include/openssl/core_names.h').is_file() and (candidate / 'lib/libcrypto.dylib').is_file():
            return candidate
    # A hosted runner may lack it. A developer machine is never changed: install openssl@3 there.
    if os.environ.get('CI') != 'true' or not brew:
        raise SystemExit('openssl@3 is not installed: brew install openssl@3 (the host verifier of the '
                         'verified root links it)')
    run([brew, 'install', 'openssl@3'])
    return Path(subprocess.check_output([brew, '--prefix', 'openssl@3'], text=True).strip())


def export_headers():
    """Make the include directory the kernel's compile records name, which no step of this build makes.

    The probe builder replays the command line of bsd_init.o.json and compiles with -Werror. XNU's
    makedefs/MakeInc.def puts -I$(OBJROOT)/EXPORT_HDRS/<component> on the command line of the
    kernel's C files, so that line names build/xnu/ios-obj/EXPORT_HDRS/libsa. The first kernel pass
    leaves the record behind and no such directory (run 48681815929); build-xnu-4k-baseline.sh makes
    the one under build/xnu/obj by hand, for the header export. clang then stops at the missing
    directory. The three probe sources include XNU's own headers only, none of libsa, so an empty
    directory is all the flag needs.
    """
    (ROOT / 'build/xnu/ios-obj/EXPORT_HDRS/libsa').mkdir(parents=True, exist_ok=True)


def check_report():
    """Both policies describe exactly the unchanged images of the profile, and the bundle carries both."""
    out = ROOT / 'build'
    for component, member in MEMBERS.items():
        report = json.loads((out / POLICIES[component] / 'verification.json').read_text())
        # The block count is rounded up: the OS image ends with a block of 1536 bytes (1483785 blocks
        # of 6077580800 bytes), the SystemOS image is a whole number of blocks.
        expected = dict(image_sha256=member['image'], volume_uuid=member['volume'], blocks_verified=-(-member['bytes'] // 4096),
                        real_c_signature_and_block_verification=True, original_image_modified=False, host_media_writable=False)
        differ = [f'{key}: {report.get(key)!r} is not {value!r}' for key, value in expected.items() if report.get(key) != value]
        require(not differ, f'the {component} policy does not describe the unchanged original image: ' + '; '.join(differ))
    inputs = json.loads((out / 'verified-root-os-xnu-bundle/inputs.json').read_text())
    require(inputs['policy_bundle'] and not inputs['negative_volume_uuid'] and not inputs['duplicate_os_policy'] and
            [record['image_bytes'] for record in inputs['policy_records']] == [m['bytes'] for m in MEMBERS.values()],
            'the verified root archive does not carry exactly the OS and the SystemOS policy')
    for variable, name in ARCHIVES.items():
        archive = out / name
        require(archive.is_file(), f'{archive} was not built')
        # The kernel links the archives the defconfig names; those are these two.
        selected = os.environ.get(variable)
        require(selected and Path(selected).resolve() == archive.resolve(), f'{variable} does not name {archive}')
    report = dict(trusted_key_sha256=inputs['trusted_key_sha256'],
                  owner_key='made for this build; the private key stays in build/verified-root-host/keys and is not published',
                  policies={name: dict(image_bytes=record['image_bytes'], manifest_sha256=record['manifest_sha256'])
                            for name, record in zip(MEMBERS, inputs['policy_records'])},
                  archive_sha256={name: sha256(out / name) for name in ARCHIVES.values()},
                  original_images_modified=False, device_written=False)
    (out / 'owner-root.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


def main():
    if os.environ.get('XNU_VERIFIED_ROOT_PROBE', '0') != '1':
        print('owner root not linked: CONFIG_XNU_VERIFIED_ROOT_PROBE is off')
        return
    require(platform.system() == 'Darwin', 'the owner root chain attaches the OS image with macOS hdiutil')
    require(os.environ.get('UNIXNU_DEVICE'), 'UNIXNU_DEVICE does not name the device repository')
    repo, device = repository(), Path(os.environ['UNIXNU_DEVICE']).resolve()
    staged = stage(extract(repo, device), device / '.cache/firmware/target-volumes')
    prefix = openssl_prefix()
    # The kit signs and verifies with the openssl command of PATH as well as with the library
    # it builds: give it the OpenSSL 3 of that library, where the prefix has the command. macOS
    # itself puts LibreSSL there.
    env = dict(os.environ)
    if (prefix / 'bin/openssl').is_file():
        env['PATH'] = os.pathsep.join([str(prefix / 'bin'), env.get('PATH', '')])
    run([sys.executable, ROOT / 'kits/VerifiedRoot/tests/check.py', '--output', 'build/verified-root-host',
         '--openssl-prefix', prefix], cwd=ROOT, env=env)
    # build-owner-os-policy.py accepts exactly one read-only attachment of the OS image.
    mount = staged['OS'].parent / 'os-mount'
    mount.mkdir(parents=True, exist_ok=True)
    detach(staged['OS'])
    run(['hdiutil', 'attach', '-readonly', '-nobrowse', '-owners', 'off', '-mountpoint', mount, staged['OS']])
    try:
        run([sys.executable, ROOT / 'scripts/build-owner-os-policy.py'], cwd=ROOT, env=env)
        run([sys.executable, ROOT / 'scripts/build-owner-systemos-policy.py'], cwd=ROOT, env=env)
        export_headers()
        run([sys.executable, ROOT / 'scripts/build-verified-root-probe.py', '--component', 'os', '--include-systemos'], cwd=ROOT,
            env=env)
    finally:
        detach(staged['OS'])
    run([sys.executable, ROOT / 'scripts/build-arm-driver.py', 'VirtioMmioBlock', '--verified-root',
         '--verified-root-bundle'], cwd=ROOT)
    check_report()


if __name__ == '__main__':
    main()

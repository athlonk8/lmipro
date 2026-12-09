#!/usr/bin/env python3
"""Recompile the ShengUfs driver of this tree as a probe-only transport.

component:ShengUfs has just run build-arm-driver.py ShengUfs: it compiled
drivers/ShengUfs/NativeUfs.cpp with the recipe's flags, archived the object as
build/sheng-ufs/libShengUfs.a and wrote the exact compiler command to
build/sheng-ufs/compile-command.json. This step replays that command with
-DNATIVE_UFS_PROBE_ONLY=1 added and replaces the object in the archive.

With that define the driver keeps its probes (native-ufs-probe) and loses its block
device classes. Three things follow. The kernel it is linked into cannot publish a
root device: native-ufs-root and native-ufs-whole-userdata-root have nothing to
start. The driver imports none of the original IOStorageFamily symbols, which are
prelinked and exported by nothing, so no binding step is needed. And it does not
refer to the verified-root key and crypto table that only the owner root archive
defines.

The source is not changed: it stays the commit feeds.toml pins, and its SHA-256 is
compared with the hash below. The identity the driver's match accepts cannot be
looked up in the object: the compiler folds the comparison of qcom,sm8250-ufshc
with the node's compatible property into immediate constants, so the string is
not in the object (run 48259111921). The probe-only configuration leaves helpers
that only the block device classes call, so the unused-function and
unused-variable warnings, which the recipe turns into errors, are switched off
for this one object. Stdlib only.
"""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from kernel_target import check_object

DEFINE = '-DNATIVE_UFS_PROBE_ONLY=1'
# What a probe-only object must not import: the prelinked storage family, and the
# key and crypto table of the owner root archive.
FAMILY = ('IOBlockStorageDevice', 'IOMedia', 'IOStorage', 'vr_xnu_crypto', 'verified_root_key',
          'native_verified_block_root_authorized')
# What it must still carry: the reports of the probes this board boots with.
PROBES = (b'NATIVE_UFS raw probe', b'NATIVE_UFS inspect')
# Class names that exist only in the block device classes.
DEVICES = (b'NativeUfsBlock', b'NativeUfsWholeUserdataBlock')
# SHA-256 of NativeUfs.cpp at FFT-infra/NativeUfs-alioth d6bd2073, the commit feeds.toml pins.
# A new pin changes this hash in the same commit.
PINNED_SOURCE_SHA256 = '70956993d0d07af2bf590a4b7df5c22682d9b167338b6b1d3064a8907f7913eb'

out = ROOT / 'build/sheng-ufs'
command_path = out / 'compile-command.json'
if not command_path.is_file():
    raise SystemExit(f'{command_path} not found; component:ShengUfs runs before this step')
command = json.loads(command_path.read_text())
source = ROOT / 'drivers/ShengUfs/NativeUfs.cpp'
try:
    object_path = Path(command[command.index('-o') + 1])
except ValueError:
    raise SystemExit(f'{command_path}: no object output')
if str(source) not in command or object_path.resolve() != (out / 'NativeUfs.o').resolve():
    raise SystemExit(f'{command_path}: not the ShengUfs recipe of this tree')
source_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
if source_sha256 != PINNED_SOURCE_SHA256:
    raise SystemExit(f'{source} is not the file of FFT-infra/NativeUfs-alioth d6bd2073 that feeds.toml '
                     f'names: sha256 {source_sha256}; move the pin and PINNED_SOURCE_SHA256 together')
recipe = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
record = json.loads(recipe.read_text().strip().rstrip(','))
full = [DEFINE, '-Wno-unused-function', '-Wno-unused-variable', '-Wno-unused-const-variable']
result = subprocess.run(command + full, cwd=record['directory'], stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True)
(out / 'probe-only.log').write_text(result.stdout)
if result.returncode:
    raise SystemExit(result.stdout[-3500:])
data = object_path.read_bytes()
check_object(data, 'NativeUfs')

# External undefined symbols of a relocatable object: LC_SYMTAB (0x2), then nlist_64 entries.
offset, symtab = 32, None
for _ in range(struct.unpack_from('<I', data, 16)[0]):
    directive, size = struct.unpack_from('<II', data, offset)
    if directive == 0x2:
        symtab = struct.unpack_from('<4I', data, offset + 8)
    offset += size
if symtab is None:
    raise SystemExit('NativeUfs.o: no symbol table')
symoff, count, stroff, _ = symtab
undefined = set()
for index in range(count):
    strx, kind, _, _, _ = struct.unpack_from('<IBBHQ', data, symoff + index * 16)
    if kind == 1:
        undefined.add(data[stroff + strx:data.index(b'\0', stroff + strx)].decode())
imported = sorted(name for name in undefined if any(part in name for part in FAMILY))
missing = [text.decode() for text in PROBES if text not in data]
present = [text.decode() for text in DEVICES if text in data]
if imported or missing or present:
    raise SystemExit(f'The recompiled object is not the probe-only driver of the pinned fork: '
                     f'imports={imported} missing={missing} devices={present}')

archive = out / 'libShengUfs.a'
archive.unlink(missing_ok=True)
subprocess.run(['xcrun', 'ar', 'rcs', archive, object_path], check=True)
(out / 'probe-only.json').write_text(json.dumps(dict(
    component='NativeUfs', archive=archive.name, source=str(source),
    source_sha256=source_sha256, source_reference='FFT-infra/NativeUfs-alioth d6bd207347cb9c870452ff7d2e6ae488b9b13feb',
    added=full, object_sha256=hashlib.sha256(data).hexdigest(),
    archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
    imports=len(undefined), storage_family_imports=[], block_devices=False,
    source_modified=False, original_images_modified=False, actual_io_qualified=False),
    indent=2) + '\n')
print(f'PASS: NativeUfs recompiled as a probe-only transport; {len(undefined)} imports, '
      f'none of IOStorageFamily or the verified root')

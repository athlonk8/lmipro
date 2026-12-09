#!/usr/bin/env python3
"""Build the opt-in, guarded sheng original-PMGR integration instrument.

It is build-sheng-platform-power.py of UniXNU-sheng with these changes. The source is the board
kit's copy of ShengPlatformPower.cpp. With a reference kernel (the flag-off candidate of the
two-stage build, or the previous prelinked kernel of this build directory) the contract audit
runs on it and the two inherited AON slots are read from it; without one, as on a fresh tree,
the bridge is built from the audited constants and the checks wait for the shipped kernel.
"""
import hashlib
import os
import json
from pathlib import Path
import struct
import subprocess
import sys

if os.environ.get('XNU_SHENG_PMGR', '0') != '1':
    print('PMGR integration disabled for the reference build')
    raise SystemExit(0)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/sheng-platform-power'
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT / 'kits/XnuPrelink'))
from native_prelink import macho, backed_offset, exports


def run(command, **kwargs):
    return subprocess.check_output([str(v) for v in command], timeout=90, **kwargs)


def require(value, message):
    if not value:
        raise SystemExit(message)


# The reference is the prelinked kernel the contract audit runs on and the one the two
# inherited AON slots are read from: the flag-off candidate where the two-stage build left
# it, else the previous prelinked kernel of this build directory (the alioth rule).
references = [ROOT / 'build/pmgr-reference/lmipro-reference.macho', ROOT.parent / 'kernel/kernel.macho']
reference = next((path for path in references if path.is_file() and path.with_suffix('.json').is_file()), None)
ORIGINAL_KERNELCACHE_SHA256 = 'f18b4df865405f2a287b84977d7aca745e056d656d9fc9df1662970ce2969de7'
# Slots 320 (read) and 321 (write) of the base provider table at 0xfffffff005ce26d8. The audit
# requires exactly these two addresses of every candidate built from this OS profile's
# kernelcache, so they do not depend on which kernel is the reference.
AON_SLOTS = {320: 0xfffffff004a20fbc, 321: 0xfffffff004a20fc4}
if reference is None:
    # A fresh tree has no earlier kernel, and the cloud workflow of this board builds the
    # kernel once from an empty checkout, so this is the normal case there. The bridge is
    # built from the two audited constants. The native-slot check below and the contract
    # audit are then made on the shipped kernel, after the prelink: the candidate side of
    # audit-amfi-pmgr-contract.py and the provider table, against kernel.macho itself.
    print('PMGR bridge: no reference kernel on this tree; inherited AON slots from the audited contract')
else:
    # The audit reads the original kernelcache from .cache/firmware; take it from the IPSW
    # cache of the driver. The cache sits at out/ipsw/<build>/, but how many directories
    # separate it from the tree depends on the layout, so walk up to out/ instead of
    # assuming a depth.
    original = ROOT / '.cache/firmware/kernelcache.macho/kernelcache.release.ipad7.decompressed'
    if original.is_symlink():
        original.unlink()
    if not original.exists():
        cache_roots = [parent for parent in ROOT.parents if (parent / 'ipsw').is_dir()]
        require(cache_roots, 'The original kernelcache is not in the IPSW cache; run "unixnu ipsw fetch"')
        cached = [path for path in cache_roots[0].glob('ipsw/*/kernelcache.decompressed')
                  if hashlib.sha256(path.read_bytes()).hexdigest() == ORIGINAL_KERNELCACHE_SHA256]
        require(cached, 'The original kernelcache is not in the IPSW cache; run "unixnu ipsw fetch"')
        original.parent.mkdir(parents=True, exist_ok=True)
        original.symlink_to(cached[0])
    print(run(['python3', ROOT / 'scripts/audit-amfi-pmgr-contract.py', '--candidate', reference], text=True), end='')
header = '''// Generated exact storage/slot ABI; private fields stay opaque.
#pragma once
#include <IOKit/IOPMGR.h>
class ApplePMGR : public IOPMGR {
 OSDeclareAbstractStructors(ApplePMGR)
 unsigned char originalPrivate[0x4b8a8-sizeof(IOPMGR)];
public:
'''
guards = ''
for i in range(177, 340):
    if i == 320:
        header += ' virtual uint32_t readAon();\n'
    elif i == 321:
        header += ' virtual void writeAon(uint64_t);\n'
    else:
        header += f' virtual void opaque{i}() = 0;\n'
        guards += f' void opaque{i}() override {{ unavailable({i}); }}\n'
header += '};\nstatic_assert(sizeof(ApplePMGR)==0x4b8a8,"Original provider storage");\n'
(OUT / 'OriginalPMGRABI.h').write_text(header)
(OUT / 'GuardedPMGRSlots.inc').write_text(guards)
source = ROOT / 'kits/lmipro/ShengPlatformPower.cpp'
obj = OUT / 'ShengPlatformPower.o'
record = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
command, i = [], 0
arguments = record['arguments']
while i < len(arguments):
    arg = arguments[i]
    if arg == record['file']:
        command.append(source)
    elif arg == '-o':
        command += ['-o', obj]
        i += 1
    elif arg == '-Xclang' and arguments[i + 1].startswith('-W'):
        i += 1
    elif not arg.startswith('-W'):
        command.append(arg)
    i += 1
command += ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-c99-designator',
            '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
            '-Wno-unnecessary-virtual-specifier', '-I', OUT, '-I', ROOT / '.cache/xnu-work/osfmk']
run(command, cwd=record['directory'])
raw = obj.read_bytes()
info = macho(raw)
require(info['kind'] == 1, 'Require actual ARM64 subtype-0 Mach-O object')
build_version = [struct.unpack_from('<2I', raw, at + 8) for cmd, at, _ in info['commands'] if cmd == 0x32]
require(build_version == [(2, 0x110000)], 'Require iOS17 build target')
sym_at = next(at for cmd, at, _ in info['commands'] if cmd == 2)
at, count, strings, _ = struct.unpack_from('<4I', raw, sym_at + 8)
symbols = []
for i in range(count):
    ix, kind, _, _, address = struct.unpack_from('<IBBHQ', raw, at + i * 16)
    symbols.append((raw[strings + ix:raw.index(b'\0', strings + ix)].decode(), address, kind))
vtable = next(va for name, va, _ in symbols if name == '__ZTV18ShengPlatformPower')
relocations = {}
for segment in info['segments']:
    for section in segment['sections']:
        if section['va'] <= vtable < section['va'] + section['size']:
            at, count = struct.unpack_from('<2I', raw, section['command_offset'] + 56)
            for i in range(count):
                offset, bits = struct.unpack_from('<2I', raw, at + i * 8)
                if bits >> 27 & 1 and bits >> 28 == 0 and bits >> 25 & 3 == 3:
                    relocations[section['va'] + offset] = symbols[bits & 0xffffff][0]
entries = [relocations.get(vtable + 16 + i * 8) for i in range(340)]
require(all(entries) and vtable + 16 + 340 * 8 not in relocations, 'Exact 340-entry provider table')
if reference is not None:
    candidate = reference.read_bytes()
    meta = macho(candidate)
    native_names = {n: va for va, names in exports(candidate, meta).items() for n in names}

    def ptr(va):
        return struct.unpack_from('<Q', candidate, backed_offset(meta['segments'], va, 8, len(candidate)))[0]


bindings = {'__ZN9ApplePMGRC2EPK11OSMetaClass': 0xfffffff0049f003c,
            '__ZN9ApplePMGRD2Ev': 0xfffffff0049f019c,
            '__ZN9ApplePMGR10gMetaClassE': 0xfffffff006adf490}
for slot, name in enumerate(entries):
    if slot in (0, 1, 7) or 168 <= slot < 340 and slot not in (320, 321):
        require('18ShengPlatformPower' in name, f'Own guard/lifecycle required at slot {slot}')
    elif slot in (320, 321):
        require('9ApplePMGR' in name, 'Only actual original AON implementations inherited')
        if reference is not None:
            require(ptr(0xfffffff005ce26d8 + slot * 8) == AON_SLOTS[slot],
                    f'Inherited AON slot {slot} differs from the audited contract')
        bindings[name] = AON_SLOTS[slot]
    elif reference is not None:
        require(native_names.get(name) == ptr(native_names['__ZTV6IOPMGR'] + 16 + slot * 8),
                f'Native IOPMGR/IOService entry differs at {slot}')
# Without a reference the native slots are not checked here. The shipped kernel is: there the
# provider table has to hold, at every native slot, the entry of the kernel's own IOPMGR table.
undefined = {n for n, _, k in symbols if k == 1 and 'ApplePMGR' in n}
require(undefined == set(bindings), 'All and only audited original base imports')
bindings.update({'_sheng_original_pmgr_nub_create': 0xfffffff004a22568,
                 '_sheng_original_pmgr_nub_read': 0xfffffff004a24adc,
                 '_sheng_original_pmgr_nub_write': 0xfffffff004a230ec})
asm = OUT / 'original-bindings.S'
asm.write_text(''.join(f'.globl {name}\n.set {name}, {va:#x}\n' for name, va in bindings.items()))
sdk = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
run(['xcrun', 'clang', '-target', 'arm64-apple-ios17.0', '-isysroot', sdk, '-c', asm, '-o', OUT / 'original-bindings.o'])
late = OUT / 'ShengPlatformPower.late.o'
run(['llvm-objcopy', '--remove-section=__DATA,__mod_init_func',
     '--globalize-symbol=__GLOBAL__sub_I_ShengPlatformPower.cpp', obj, late])


def text_section(blob):
    section = next(s for seg in macho(blob)['segments'] for s in seg['sections'] if s['name'] == '__text')
    return blob[section['fileoff']:section['fileoff'] + section['size']]


require(text_section(raw) == text_section(late.read_bytes()), 'Late registration cannot change instructions')
archive = OUT / 'libShengPlatformPower.a'
archive.unlink(missing_ok=True)
run(['xcrun', 'ar', 'rcs', archive, late, OUT / 'original-bindings.o'])
report = {'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
          'archive_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
          'bindings': {name: hex(va) for name, va in bindings.items()}, 'virtual_entries': 340,
          'reference': str(reference) if reference else None,
          'contract_audit': 'run on the reference' if reference else 'not run: no reference kernel on this tree',
          'mode': 'opt-in lifecycle/publication/refusal instrument; not a functional power backend',
          'runtime_qualified': False, 'original_executable_modified': False}
(OUT / 'build-report.json').write_text(json.dumps(report, indent=2) + '\n')
print('PASS: ordinary ARM64/iOS17 build; exact original bindings; unimplemented power slots stop' +
      ('; native bindings and contract checked on the reference' if reference else
       '; native bindings are to be checked on the shipped kernel'))


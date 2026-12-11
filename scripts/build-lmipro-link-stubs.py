#!/usr/bin/env python3
"""Archive the no-op link stubs of the board package for the kernel link (CONFIG_XNU_EXTRA_LD_ARCHIVES).

The one C file of this step is compiled with the command of an XNU C file of this build, the
same record the verified root probe of the base repository replays, so the object is an
ordinary ARM64 kernel object of this OS profile. Every name the object defines is listed in
the report: a stub is a name the link needs and no selected component defines, and a stub
that outlives its need hides a real definition that arrives later.
"""
import hashlib
import json
import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
source = ROOT / 'kits/lmipro/LmiproLinkStubs.c'
out = ROOT / 'build/link-stubs'
out.mkdir(parents=True, exist_ok=True)
obj = out / 'LmiproLinkStubs.o'
record = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json')
                    .read_text().strip().rstrip(','))
# The record names build/xnu/ios-obj/EXPORT_HDRS/libsa among its include directories (XNU's
# makedefs/MakeInc.def puts -I$(OBJROOT)/EXPORT_HDRS/<component> on every kernel compile line), and
# nothing makes that directory on a new tree. This file includes nothing, so an empty one is all the
# flag needs; without it clang stops under -Werror, as the probe builder of run 48681815929 did.
(ROOT / 'build/xnu/ios-obj/EXPORT_HDRS/libsa').mkdir(parents=True, exist_ok=True)
arguments, command, index = record['arguments'], [], 0
while index < len(arguments):
    value = arguments[index]
    if value == record['file']:
        command.append(str(source))
    elif value == '-o':
        command += ['-o', str(obj)]
        index += 1
    elif value in ('-MF', '-MJ', '-MT', '-MD', '-MMD', '-MP'):
        # The record writes a dependency file for its own object; this step writes none.
        if value in ('-MF', '-MJ', '-MT'):
            index += 1
    else:
        command.append(value)
    index += 1
command += ['-Werror']
subprocess.run(command, cwd=record['directory'], check=True)
data = obj.read_bytes()
if struct.unpack_from('<4I', data) != (0xfeedfacf, 0x100000c, 0, 1):
    raise SystemExit('The link stubs must remain an ordinary ARM64 object')
symbols = subprocess.check_output(['xcrun', 'nm', '--defined-only', str(obj)], text=True).split()
if '_boot_progress_poll' not in symbols:
    raise SystemExit('The board package no longer defines boot_progress_poll')
archive = out / 'libLinkStubs.a'
archive.unlink(missing_ok=True)
subprocess.run(['xcrun', 'ar', 'rcs', str(archive), str(obj)], check=True)
report = dict(source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
              object_sha256=hashlib.sha256(data).hexdigest(),
              archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
              defined=[name for name in symbols if name.startswith('_')], compiler_record=record['file'])
(out / 'build-report.json').write_text(json.dumps(report, indent=2) + '\n')
print('PASS:', archive, 'defines', ' '.join(report['defined']))

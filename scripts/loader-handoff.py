#!/usr/bin/env python3
"""Draw the loader's hand-off facts below the colour bands.

DarwinEnter paints the top 1/16 of the frame buffer green after ExitBootServices,
and the kernel's entry probe takes the next two bands. Both cover the firmware
log that holds the hand-off address, the exception level and SCTLR_EL1/TCR_EL1.
The first handset boot showed the green band and the last two log lines under
it, and nothing else.

This is a [firmware] preflight of `unixnu build firmware`, so it runs once the
build tree exists: DarwinBoot is a submodule of UniXNU and the tree links its
checkout, which is the source the firmware volume is compiled from. The edit is
idempotent, tolerates LF or CRLF, and fails loudly when the pinned source has
moved.
"""
import sys
from pathlib import Path

OLD = (
    '  Print (L"DARWINBOOT: inputs validated; exiting boot services\\n");\n'
)
NEW = OLD + (
    '\n'
    '  //\n'
    "  // lmi: the hand-off facts once more in the loader's own large type. DarwinEnter\n"
    '  // paints the top 1/16 of the frame buffer green and the kernel entry probe the\n'
    '  // next two, which covers the firmware log that holds the lines below. DiagDraw\n'
    '  // starts a quarter of the way down the panel.\n'
    '  //\n'
    '  {\n'
    '    CHAR16  Line[96];\n'
    '\n'
    '    UnicodeSPrint (Line, sizeof (Line), L"ENTRY %lx", Address + Kernel.Entry - Kernel.Base);\n'
    '    DiagDraw (Line, 0);\n'
    '    UnicodeSPrint (Line, sizeof (Line), L"RANGE %lx + %lx", Address, (Excluded != NULL) ? HeadSize : WindowSize);\n'
    '    DiagDraw (Line, 1);\n'
    '    UnicodeSPrint (Line, sizeof (Line), L"SCTLR %lx  EL%lu", READ_SYSREG (sctlr_el1), DarwinCurrentEl () >> 2);\n'
    '    DiagDraw (Line, 2);\n'
    '    UnicodeSPrint (Line, sizeof (Line), L"TCR %lx", READ_SYSREG (tcr_el1));\n'
    '    DiagDraw (Line, 3);\n'
    '    UnicodeSPrint (Line, sizeof (Line), L"VIDEO %lx %lux%lu", Video[0], Video[3], Video[4]);\n'
    '    DiagDraw (Line, 4);\n'
    '  }\n'
)


def main():
    # The build copies this file to <tree>/scripts/, so the tree is its grandparent.
    tree = Path(__file__).resolve().parents[1]
    path = tree / 'drivers/DarwinBoot/DarwinBootPkg/Driver/DarwinBoot.c'
    if not path.is_file():
        sys.exit(f'loader hand-off: {path} is missing')
    text = path.read_text(encoding='utf-8')
    newline = '\r\n' if '\r\n' in text else '\n'
    old, new = OLD.replace('\n', newline), NEW.replace('\n', newline)
    if new in text:
        print(f'loader hand-off: already applied ({path})')
        return 0
    if text.count(old) != 1:
        sys.exit('loader hand-off: the inputs-validated line is not in DarwinBoot.c exactly once; the pinned source moved')
    path.write_text(text.replace(old, new), encoding='utf-8')
    print(f'loader hand-off: applied ({path})')
    return 0


if __name__ == '__main__':
    sys.exit(main())

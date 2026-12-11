// SPDX-License-Identifier: BSD-2-Clause-Patent
// No-op definitions of names the patched XNU and the selected drivers reference while the
// component that owns the real definition is not linked. The kernel link is static: a weak
// import still has to resolve, and nothing else on this board defines these names yet.

// ShengUfs imports this as a weak import and calls it from its root path between blocks, behind
// a test of its address: the boot progress layer of the reference board answers it. This board leaves
// CONFIG_XNU_BOOT_PROGRESS off and links no such layer, so the name resolves to a no-op here.
// Weak, so a build that links the real layer keeps that definition.
__attribute__((weak)) void boot_progress_poll(void);
__attribute__((weak)) void boot_progress_poll(void)
{
}

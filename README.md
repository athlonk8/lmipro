# UniXNU-lmipro

Device repository for the Xiaomi Redmi K30 Pro / K30 Pro Zoom Edition
(`lmi` / `lmipro`, Qualcomm SM8250 / kona).

| Repository | Contents |
| --- | --- |
| [UniXNU](https://github.com/UniXNU/UniXNU) | Build tools, component catalog, ARM64 and OS profiles |
| [UniXNU-sm8250-common](https://github.com/FFT-infra/UniXNU-sm8250-common) | SM8250 resources, DTSI, config fragment, SMP patches |
| [uefi-lmipro](https://github.com/yang232138/uefi-lmipro) | Mu-Silicium board overlay with UniXNU integration |
| [uefi-lmi](https://github.com/yang232138/uefi-lmi) | The lmi overlay that `build-uefi` builds: lmiPkg, the vendor DXE set and the boot image packing |

## State

Structure plus green cloud builds. `board.toml`, the SoC pin, the board device tree
and the defconfig are in place, and `build-uefi` in `uefi-lmi` builds the firmware
volume and a boot image with a payload. On an unlocked, unrooted handset the images of
three runs were accepted by `fastboot boot`. The second payload image (8 GiB DRAM
declared, entry probe installed) ran XNU from its entry to `bsd_init`, where the
unchanged AMFI stopped it with `AMFI: No PMGR?`. The third adds the original PMGR
stand-in (`CONFIG_XNU_SHENG_PMGR`, boot-arg `sheng-pmgr=2`): AMFI passed and the
kernel went on to the root device wait, where iOS panics with
`Failed to mount root device`, because the board has no storage driver yet. One
observation boot read the UFS handoff: the bootloader leaves the host controller
clocked and enabled, and the SMMU has no mapping for its two streams. The DRAM range
in `dts/lmipro.dts` is declared from inference, not read from the handset; the
userdata geometry is still unread. `porting.toml` carries the per-area record.

## Inputs

| Item | Value |
| --- | --- |
| SoC | SM8250 (kona), 4x Cortex-A55 + 4x Cortex-A77 |
| Donor | `iPad7,1`, iPadOS `17.7.11`, build `21H461`, `j120ap` |
| Display | 6.67-inch 1080x2400 AMOLED, 60 Hz; reserve at `0x9c000000` + 36 MiB |
| Touch | FocalTech FT3518; transport (I2C or SPI) not read yet |
| Wi-Fi | QCA6390 |
| Userdata | REQUIRED: first and last LBA of the `userdata` GPT entry |
| Firmware config / DSC | `lmi` / `Platforms/Xiaomi/lmiPkg/lmi.dsc` |
| Firmware volume | `Build/lmiPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd` |

## Build

Run from the UniXNU checkout:

```sh
./unixnu defconfig lmipro_defconfig -D ../UniXNU-lmipro
./unixnu fetch -D ../UniXNU-lmipro
./unixnu status --json -D ../UniXNU-lmipro
./unixnu tree -D ../UniXNU-lmipro
```

The porting record check runs here as well:

```sh
python3 scripts/porting-record.py check --device ../UniXNU-lmipro
```

Read [porting](https://unixnu.com/porting/) and the
[bring-up order](https://unixnu.com/porting/bring-up) before the first build.

## Required before the first build

1. Read `memory` from the handset's live device tree and confirm the range in
   `dts/lmipro.dts`, which is inferred from the alioth record (8 GiB, same SoC).
2. Fill `[userdata] first_lba` / `last_lba` from the handset GPT.
3. Create `uefi-lmipro`, add `UniXNURamDiskDxe`, DiskIoDxe and FAT support, and
   confirm the firmware volume path.
4. Confirm the `boot_a`/`boot_b` size before choosing `[payload] size_mib`.
5. Record the firmware files and their SHA-256 values in `proprietary-files.txt`.

## Layout

| Path | Contents |
| --- | --- |
| `board.toml` | Board selection, userdata geometry, firmware, payload and ADT inputs |
| `feeds.toml` | SoC source pin |
| `dts/lmipro.dts` | Board memory, reserved regions, cluster types and enabled peripherals |
| `configs/lmipro_defconfig` | Device kernel configuration on top of the arch, SoC and OS fragments |
| `patches/xnu/series` | Board XNU patches in application order |
| `scripts/loader-handoff.py` | `[firmware]` preflight: the loader draws its hand-off facts below the colour bands |
| `scripts/build-lmipro-platform-power.py` | `[kernel]` recipe: the guarded original PMGR provider archive that `CONFIG_XNU_SHENG_PMGR` needs |
| `scripts/build-lmipro-ufs-handoff.py` | `[kernel]` recipe: appends the read-only UFS handoff observer to that archive |
| `porting.toml` | Porting record rendered by the documentation site |
| `proprietary-files.txt` | Firmware inputs and hashes |
| `package/` | Board kernel sources, appears as `kits/lmipro` (`ShengPlatformPower.cpp`, `LmiproUfsHandoff.cpp`) |

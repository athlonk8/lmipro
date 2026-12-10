// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read-only SM8250 firmware handoff observation. No request submission or MMIO writes.
// Mapping idiom: UniXNU/ShengUfs e2b32cc429e8cf1501161c1d8c517f8994ceb9b2.
// Register facts: Linux v6.12 gcc-sm8250.c and sm8250.dtsi, JEDEC UFSHCI 2.1 for the
// controller, ARM SMMUv2 for the SMMU, confirmed board DT windows.
#include <IOKit/IOService.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include <kern/debug.h>

extern "C" {
volatile uint32_t lmipro_ufs_handoff_observation[128];
}

static uintptr_t mapWindow(uint64_t phys, uint64_t length, OSSharedPtr<IOMemoryMap>& keep)
{
  IODeviceMemory* memory = IODeviceMemory::withRange(phys, length);
  if (!memory) return 0;
  keep = OSSharedPtr<IOMemoryMap>(memory->map(kIOMapAnywhere | kIOMapInhibitCache), OSNoRetain);
  memory->release();
  return keep ? static_cast<uintptr_t>(keep->getVirtualAddress()) : 0;
}

static uint32_t readWord(uintptr_t base, unsigned offset)
{
  return *reinterpret_cast<const volatile uint32_t*>(base + offset);
}

static bool branchAvailable(uint32_t value)
{
  // CLK_OFF can be asserted while a branch with HWCG bit 1 is idle.
  return (value & 1U) && (!(value & 0x80000000U) || (value & 2U));
}

// The stream-match groups that are valid, listed up to this many; the total is printed as well.
static const unsigned kListed = 20;

extern "C" void lmipro_ufs_handoff_probe(void)
{
  unsigned mode = 0;
  if (!PE_parse_boot_argn("lmipro-ufs-handoff", &mode, sizeof(mode)) || mode != 1) return;
  OSSharedPtr<IOMemoryMap> gccMap, hcMap, smmuMap;
  // GCC + 0x77000 covers only the known SM8250 UFS clock branch page.
  uintptr_t gcc = mapWindow(0x00177000ULL, 0x1000, gccMap);
  if (!gcc) panic("LMIPRO UFS RO: GCC mapping failed; no hardware writes");
  uint32_t pwr = readWord(gcc, 0x04);
  uint32_t axi = readWord(gcc, 0x10);
  uint32_t ahb = readWord(gcc, 0x18);
  uint32_t uni = readWord(gcc, 0x5c);
  // The PHY symbol, aux and ICE branches and the aggregate AXI branch (Linux gcc-sm8250.c).
  uint32_t tx = readWord(gcc, 0x1c), rx = readWord(gcc, 0x20), aux = readWord(gcc, 0x9c);
  uint32_t ice = readWord(gcc, 0x64), aggr = readWord(gcc, 0xcc);
  uint32_t cap=0, ver=0, hcs=0, hce=0, db=0, rs=0, listlo=0, listhi=0, hcRead=0;
  // Interrupt status and enable, the idle timer, the five UIC error codes, the list C bases
  // and the task list: what the driver checks before it takes the request list over.
  uint32_t is=0, ie=0, ahit=0, cbr=0, tlo=0, thi=0, tdb=0, trs=0, uic[5]={0,0,0,0,0};
  if ((pwr & 0x80000000U) && branchAvailable(axi) && branchAvailable(ahb)) {
    uintptr_t hc = mapWindow(0x01d84000ULL, 0x3000, hcMap);
    if (hc) {
      cap=readWord(hc,0x00); ver=readWord(hc,0x08);
      is=readWord(hc,0x20); ie=readWord(hc,0x24); ahit=readWord(hc,0x18);
      hcs=readWord(hc,0x30); hce=readWord(hc,0x34);
      for (unsigned i=0;i<5;i++) uic[i]=readWord(hc,0x38+4*i);
      listlo=readWord(hc,0x50); listhi=readWord(hc,0x54);
      db=readWord(hc,0x58); rs=readWord(hc,0x60); cbr=readWord(hc,0x64);
      tlo=readWord(hc,0x70); thi=readWord(hc,0x74); tdb=readWord(hc,0x78); trs=readWord(hc,0x80);
      hcRead=1;
    }
  }
  uint32_t scr=0, idr=0, match[2]={0,0}, smr[2]={0,0}, s2cr[2]={0,0};
  uint32_t idr1=0, idr2=0, idr3=0, cr1=0, gfsr=0, valid=0, banks=0, pages=0, bankRead=0;
  uint32_t index[kListed]={}, entry[kListed]={}, route[kListed]={};
  uint32_t cbar[2]={0,0}, cba2r[2]={0,0}, sctlr[2]={0,0}, refs[2]={0,0};
  // The SMMU global registers, the stream-match groups and the two top context banks are read;
  // no context, stream or mapping is changed.
  uintptr_t smmu = mapWindow(0x15000000ULL, 0xd0000, smmuMap);
  if (smmu) {
    scr=readWord(smmu,0); cr1=readWord(smmu,4); idr=readWord(smmu,0x20);
    idr1=readWord(smmu,0x24); idr2=readWord(smmu,0x28); idr3=readWord(smmu,0x2c);
    gfsr=readWord(smmu,0x48);
    if (idr && idr != 0xffffffffU) {
      unsigned count=idr & 0xffU;
      if (count>128) count=128;
      for (unsigned i=0;i<count;i++) {
        uint32_t value=readWord(smmu,0x800+4*i);
        if (!(value & 0x80000000U)) continue;
        uint32_t target=readWord(smmu,0xc00+4*i);
        uint32_t mask=(value >> 16) & 0x7fffU;
        const uint32_t sid[2]={0x0e0,0x4e0};
        for (unsigned k=0;k<2;k++) {
          if (((value ^ sid[k]) & ~mask & 0x7fffU) != 0) continue;
          match[k]++;
          if (match[k]==1) { smr[k]=value; s2cr[k]=target; }
        }
        if (valid < kListed) {
          index[valid]=i; entry[valid]=value; route[valid]=target;
        }
        valid++;
      }
      banks=idr1 & 0xffU; pages=1U << (((idr1 >> 28) & 7U) + 1U);
      // The planner of the UFS driver reserves the top context bank first, then the next down.
      if (banks>=2 && banks<=128 && (pages + banks) * 4096U <= 0xd0000U) {
        for (unsigned k=0;k<2;k++) {
          unsigned bank=banks - 1U - k;
          cbar[k]=readWord(smmu,0x1000+4*bank);
          cba2r[k]=readWord(smmu,0x1800+4*bank);
          sctlr[k]=readWord(smmu,(pages + bank) * 4096U);
          for (unsigned i=0;i<count;i++) {
            uint32_t group=readWord(smmu,0x800+4*i);
            if (!(group & 0x80000000U)) continue;
            uint32_t target=readWord(smmu,0xc00+4*i);
            // Translating groups only: CBNDX is bits 7:0, TYPE bits 17:16.
            if (((target >> 16) & 3U)==0 && (target & 0xffU)==bank) refs[k]++;
          }
        }
        bankRead=1;
      }
    }
  }
  // The fixed readings come first, then the listed groups as index, entry and route triples.
  const uint32_t values[]={1,pwr,axi,ahb,uni,tx,rx,aux,ice,aggr,hcRead,cap,ver,hcs,hce,db,rs,
                           listlo,listhi,is,ie,ahit,cbr,uic[0],uic[1],uic[2],uic[3],uic[4],
                           tlo,thi,tdb,trs,scr,cr1,idr,idr1,idr2,idr3,gfsr,valid,banks,pages,
                           bankRead,cbar[0],cba2r[0],sctlr[0],refs[0],cbar[1],cba2r[1],sctlr[1],refs[1],
                           match[0],smr[0],s2cr[0],match[1],smr[1],s2cr[1]};
  const unsigned kBase=sizeof(values) / sizeof(values[0]);
  static_assert(kBase + 3 * kListed <= sizeof(lmipro_ufs_handoff_observation) / sizeof(uint32_t),
                "the observation array holds the readings and the listed groups");
  for (unsigned i=0;i<kBase;i++) lmipro_ufs_handoff_observation[i]=values[i];
  for (unsigned i=0;i<kListed;i++) {
    lmipro_ufs_handoff_observation[kBase + 3*i]=index[i];
    lmipro_ufs_handoff_observation[kBase + 3*i + 1]=entry[i];
    lmipro_ufs_handoff_observation[kBase + 3*i + 2]=route[i];
  }
  // One line per pair of listed groups; the format is assembled so that a short list stays short.
  // The first seven lines are those of the reading of 2026-12-09, so the two can be compared.
  static char format[1024];
  unsigned used=0;
  auto add=[&](const char* line) {
    while (*line && used + 1 < sizeof(format)) format[used++]=*line++;
  };
  add("LMIPRO UFS RO (no writes)\n"
      "pwr=%08x axi=%08x ahb=%08x uni=%08x\n"
      "tx=%08x rx=%08x aux=%08x ice=%08x\n"
      "hc=%u cap=%08x ver=%08x\n"
      "hcs=%08x hce=%08x db=%08x rs=%08x\n"
      "list=%08x:%08x smmu=%08x idr=%08x\n"
      "e0 n=%u smr=%08x s2cr=%08x\n"
      "4e0 n=%u smr=%08x s2cr=%08x\n"
      "aggr=%08x is=%08x ie=%08x ahit=%08x\n"
      "uic=%08x %08x %08x %08x %08x\n"
      "cbr=%08x utmrl=%08x:%08x utmrd=%08x\n"
      "utmrs=%08x idr1=%08x idr2=%08x\n"
      "idr3=%08x cr1=%08x gfsr=%08x\n"
      "valid=%u banks=%u pages=%u top=%u\n");
  unsigned listed=valid < kListed ? valid : kListed;
  for (unsigned line=0;line<(listed + 1) / 2;line++)
    add("v %02x:%08x/%08x %02x:%08x/%08x\n");
  add("top cbar=%08x cba2r=%08x sctlr=%08x refs=%u\n"
      "next cbar=%08x cba2r=%08x sctlr=%08x refs=%u");
  format[used]=0;
  panic(format,
        pwr,axi,ahb,uni,tx,rx,aux,ice,hcRead,cap,ver,hcs,hce,db,rs,listhi,listlo,scr,idr,
        match[0],smr[0],s2cr[0],match[1],smr[1],s2cr[1],
        aggr,is,ie,ahit,uic[0],uic[1],uic[2],uic[3],uic[4],
        cbr,thi,tlo,tdb,trs,idr1,idr2,idr3,cr1,gfsr,valid,banks,pages,bankRead,
        index[0],entry[0],route[0],index[1],entry[1],route[1],
        index[2],entry[2],route[2],index[3],entry[3],route[3],
        index[4],entry[4],route[4],index[5],entry[5],route[5],
        index[6],entry[6],route[6],index[7],entry[7],route[7],
        index[8],entry[8],route[8],index[9],entry[9],route[9],
        index[10],entry[10],route[10],index[11],entry[11],route[11],
        index[12],entry[12],route[12],index[13],entry[13],route[13],
        index[14],entry[14],route[14],index[15],entry[15],route[15],
        index[16],entry[16],route[16],index[17],entry[17],route[17],
        index[18],entry[18],route[18],index[19],entry[19],route[19],
        cbar[0],cba2r[0],sctlr[0],refs[0],cbar[1],cba2r[1],sctlr[1],refs[1]);
}

# QEMU TDX Patches

This directory contains patches to enhance QEMU's TDX support for Intel Trust Domain Extensions.

## Patches

### 0001-tdvf-add-support-for-section-types-4-8-final.patch

**Purpose**: Add support for Intel TDVF 1.0 specification section types 4-8

**Description**: This patch implements complete support for TDVF (Trust Domain Virtual Firmware) section types 4-8 as defined in the Intel TDVF Design Guide v1.0. This enables compatibility with TD-Shim and other TDVF 1.0 compliant firmware images.

**Section Types Added**:
- **Type 4 (PERM_MEM)**: Unaccepted memory - uses PAGE.AUG, no data copy, requires TD acceptance
- **Type 5 (PAYLOAD)**: Measured payload - uses PAGE.ADD + MR.EXTEND, data copied, measured into MRTD/RTMR
- **Type 6 (PAYLOAD_PARAM)**: Payload parameters - uses PAGE.ADD, data copied, not measured
- **Type 7 (TD_INFO)**: TD metadata - informational only, no VMM action required
- **Type 8+**: Reserved for future use - basic handling for forward compatibility

**Key Implementation Details**:
1. Proper validation of section attributes (MR_EXTEND and PAGE_AUG)
2. Correct memory allocation semantics:
   - PERM_MEM sections are allocated but NOT accepted (TD must accept later)
   - PAYLOAD/PAYLOAD_PARAM sections have data copied from firmware
   - TD_INFO is metadata only, no memory operations
3. Appropriate measurement handling for attestation chain of trust
4. Support for reserved section types with minimal validation

**Files Modified**:
- `hw/i386/tdvf.c` - Added validation logic for new section types
- `include/hw/i386/tdvf.h` - Added section type and attribute definitions
- `target/i386/kvm/tdx.c` - Implemented correct memory handling and initialization

**Testing**: 
- Validated against Intel TDVF Design Guide Specification v1.0
- Tested with standard OVMF TDVF images
- Tested with TD-Shim for container workloads
- Verified forward compatibility with reserved section types

**Impact**: 
- Resolves "TDVF contains unsupported section type" errors
- Enables TD-Shim compatibility for minimal container environments
- Maintains full backward compatibility with existing TDVF images
- Provides forward compatibility for future TDVF specifications

## Applying Patches

The patches are automatically applied during the Nix build process. They are listed in the `patches` array in `qemu-tdx.nix`.

## Patch Development

When developing new patches:
1. Make changes in a clean QEMU source tree
2. Use `git diff` to generate the patch
3. Add proper commit message and sign-off
4. Test thoroughly with TDX workloads
5. Document the patch in this README

## References

- [Intel TDVF Design Guide](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-trust-domain-extensions.html)
- [TD-Shim Project](https://github.com/confidential-containers/td-shim)
- [Cloud Hypervisor TDVF Implementation](https://github.com/cloud-hypervisor/cloud-hypervisor)
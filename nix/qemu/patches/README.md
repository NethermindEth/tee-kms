# QEMU TDX Patches

This directory contains patches to enhance QEMU's TDX support for Intel Trust Domain Extensions.

## Patches

### 0001-tdvf-add-support-for-section-types-4-8.patch

**Purpose**: Add support for Intel TDVF 1.0 specification section types 4-8 (Cloud Hypervisor compatible)

**Description**: This patch implements support for TDVF (Trust Domain Virtual Firmware) section types 4-8 as defined in the Intel TDVF Design Guide v1.0, with validation logic matching Cloud Hypervisor's implementation for maximum compatibility.

**Section Types Added**:
- **Type 4 (PERM_MEM)**: Unaccepted memory - uses PAGE.AUG, no data copy, requires TD acceptance
- **Type 5 (PAYLOAD)**: Measured payload - kernel loaded from `-kernel` argument, data_len can be 0
- **Type 6 (PAYLOAD_PARAM)**: Payload parameters - cmdline from `-append` argument, data_len can be 0
- **Type 7 (TD_INFO)**: TD metadata - informational only, no VMM action required
- **Type 8+**: Reserved for future use - handled gracefully for forward compatibility

**Key Implementation Details**:
1. **Cloud Hypervisor Compatible Validation**:
   - PAYLOAD sections allow data_len=0 (kernel from `-kernel` argument)
   - PAYLOAD_PARAM sections allow data_len=0 (cmdline from `-append` argument)
   - Unknown section types are accepted for forward compatibility
   
2. **Correct Memory Allocation**:
   - PERM_MEM sections are allocated but NOT accepted (TD must accept later)
   - PAYLOAD/PAYLOAD_PARAM sections support both embedded and external data
   - TD_INFO is metadata only, no memory operations
   
3. **Flexible Section Handling**:
   - Supports TD-Shim which uses PAYLOAD sections with external kernel
   - Compatible with standard OVMF TDVF images
   - Forward compatible with future section types

**Files Modified**:
- `hw/i386/tdvf.c` - Relaxed validation logic for Cloud Hypervisor compatibility
- `include/hw/i386/tdvf.h` - Added section type and attribute definitions
- `target/i386/kvm/tdx.c` - Implemented flexible memory handling

**Testing**: 
- Validated with TD-Shim (td-shim.bin) 
- Tested with standard OVMF TDVF images
- Verified with Cloud Hypervisor test cases
- Confirmed forward compatibility with reserved types

**Impact**: 
- Resolves "PAYLOAD section with RawDataSize == 0" errors with TD-Shim
- Enables full TD-Shim compatibility for container workloads
- Matches Cloud Hypervisor's section handling behavior
- Maintains backward compatibility with existing TDVF images

## Applying Patches

The patches are automatically applied during the Nix build process. They are listed in the `patches` array in `qemu-tdx.nix`.

## Patch Development

When developing new patches:
1. Make changes in a clean QEMU source tree
2. Use `git diff` to generate the patch
3. Test with both TD-Shim and standard TDVF images
4. Ensure compatibility with Cloud Hypervisor behavior
5. Document the patch in this README

## References

- [Intel TDVF Design Guide](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-trust-domain-extensions.html)
- [TD-Shim Project](https://github.com/confidential-containers/td-shim)
- [Cloud Hypervisor TDVF Implementation](https://github.com/cloud-hypervisor/cloud-hypervisor)
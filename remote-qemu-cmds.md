## TDX Guest with Tools

qemu-system-x86_64 -machine q35,kernel-irqchip=split,confidential-guest-support=tdx0,memory-backend=mem0 -object tdx-guest,id=tdx0 -object memory-backend-ram,id=mem0,size=16G,prealloc=on -cpu host -smp 8 -bios result/OVMF_DEBUG.fd -drive file=boot.img,format=raw,if=virtio -drive file=tools.img,format=raw,if=virtio -enable-kvm -nographic

## TDX Guest No Tools

qemu-system-x86_64 -machine q35,kernel-irqchip=split,confidential-guest-support=tdx0,memory-backend=mem0 -object '{"qom-type":"tdx-guest","id":"tdx0","quote-generation-socket":{"type":"unix","path":"/var/run/tdx-qgs/qgs.socket"}}' -object memory-backend-ram,id=mem0,size=16G,prealloc=on -cpu host -smp 8 -bios result/OVMF_DEBUG.fd -drive file=boot.img,format=raw,if=virtio -enable-kvm -nographic

## Nixos Guest with NUMA Pinning

numactl --cpunodebind=0 --membind=0 qemu-system-x86_64 -cpu host -smp 8,sockets=1,cores=8,threads=1 -m 16G -object tdx-guest,id=tdx0 -machine q35,kernel-irqchip=split,confidential-guest-support=tdx0  -bios result/OVMF_DEBUG.fd -drive file=boot.img,format=raw,if=virtio -enable-kvm -nographic

## Nixos Guest with Numa Pinning & NO TDX

numactl --cpunodebind=0 --membind=0 qemu-system-x86_64 -cpu host -smp 8,sockets=1,cores=8,threads=1 -m 16G -machine q35,kernel-irqchip=split  -bios result/OVMF_DEBUG.fd -drive file=boot.img,format=raw,if=virtio -enable-kvm -nographic

## Stress-ng Debian Equivalent Command

stress-ng --cpu 4 --io 2 --vm 2 --vm-bytes 1G --vm-method cache-lines --vm-method cache-stripe --vm-method checkerboard --vm-method flip --vm-method fwdrev --vm-method galpat-0 --vm-method galpat-1 --vm-method gray --vm-method grayflip --vm-method rowhammer --vm-method incdec --vm-method inc-nybble --vm-method lfsr32 --vm-method rand-set --vm-method rand-sum --vm-method read64 --vm-method ror --vm-method swap --vm-method move-inv --vm-method modulo-x --vm-method mscan --vm-method wrrd128nt --vm-method prime-0 --vm-method prime-1 --vm-method prime-gray-0 --vm-method prime-gray-1 --vm-method prime-incdec --vm-method walk-0d --vm-method walk-1d --vm-method walk-0a --vm-method walk-1a --vm-method write64 --vm-method write64nt --vm-method write1024v --vm-method zero-one --timeout 30s --metrics-brief

## TSM Report Verification

```bash

cd /sys/kernel/config/tsm/report

mkdir test_report
dd if=/dev/zero of=inblob bs=64 count=1
echo 1 > generation

# Wait until generation returns 1
cat generation

hexdump -C outblob

```

#!/usr/bin/env bash
set -euo pipefail
INTER_S=${INTER_S:-120}
HERE=$(dirname "$0")
idle() { echo "[idle ${1}s] $(date -Iseconds)"; sleep "$1"; }

"$HERE/run_cell.sh" C00 idle host "sleep 300"; idle "$INTER_S"

for L in 25 50 75 100; do
  "$HERE/run_cell.sh" "C_VM_CPU_$L"  cpu vm01  \
    "stress-ng --cpu 0 --cpu-method matrixprod --cpu-load $L --timeout 300s --metrics-brief"
  idle "$INTER_S"
done
for L in 25 50 75 100; do
  "$HERE/run_cell.sh" "C_LXC_CPU_$L" cpu lxc01 \
    "stress-ng --cpu 0 --cpu-method matrixprod --cpu-load $L --timeout 300s --metrics-brief"
  idle "$INTER_S"
done

for B in 256M 1G; do
  "$HERE/run_cell.sh" "C_VM_MEM_$B"  mem vm01  \
    "stress-ng --vm 2 --vm-bytes $B --timeout 300s --metrics-brief"; idle "$INTER_S"
  "$HERE/run_cell.sh" "C_LXC_MEM_$B" mem lxc01 \
    "stress-ng --vm 2 --vm-bytes $B --timeout 300s --metrics-brief"; idle "$INTER_S"
done

for G in vm01 lxc01; do
  for IO in "randread:1" "randread:16" "randwrite:16"; do
    RW=${IO%:*}; QD=${IO#*:}
    "$HERE/run_cell.sh" "C_${G}_DISK_${RW}_${QD}" disk "$G" \
      "fio --name=$RW --size=512M --bs=4k --rw=$RW --iodepth=$QD --runtime=300 \
       --time_based --direct=1 --ioengine=libaio --group_reporting"
    idle "$INTER_S"
  done
done

ssh ubuntu@192.168.1.215 "nohup iperf3 -s -p 5202 -1 >/dev/null 2>&1 &"; sleep 2
"$HERE/run_cell.sh" C_NET_P1 net lxc01 "iperf3 -c 192.168.1.215 -p 5202 -t 300 -P 1"
idle "$INTER_S"
ssh ubuntu@192.168.1.215 "nohup iperf3 -s -p 5202 -1 >/dev/null 2>&1 &"; sleep 2
"$HERE/run_cell.sh" C_NET_P4 net lxc01 "iperf3 -c 192.168.1.215 -p 5202 -t 300 -P 4"
idle "$INTER_S"

"$HERE/run_cell.sh" C_VM_COMBO  combo vm01  \
  "stress-ng --cpu 0 --cpu-load 75 --timeout 300s --metrics-brief & \
   fio --name=randread --size=512M --bs=4k --rw=randread --iodepth=16 --runtime=300 \
       --time_based --direct=1 --ioengine=libaio --group_reporting; wait"
idle "$INTER_S"
"$HERE/run_cell.sh" C_LXC_COMBO combo lxc01 \
  "stress-ng --cpu 0 --cpu-load 75 --timeout 300s --metrics-brief & \
   sleep 1; iperf3 -c 192.168.1.215 -p 5202 -t 295 -P 4; wait"
idle "$INTER_S"
echo "Pass complete at $(date -Iseconds)"

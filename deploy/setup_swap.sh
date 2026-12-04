#!/usr/bin/env bash
set -euo pipefail

SWAP_FILE="/swapfile"
SWAP_SIZE="1G"

if swapon --show | grep -q "$SWAP_FILE"; then
    echo "Swapfile $SWAP_FILE is already active."
else
    if [ ! -f "$SWAP_FILE" ]; then
        sudo fallocate -l "$SWAP_SIZE" "$SWAP_FILE"
        sudo chmod 600 "$SWAP_FILE"
        sudo mkswap "$SWAP_FILE"
    fi
    sudo swapon "$SWAP_FILE"
fi

if ! grep -q "^$SWAP_FILE " /etc/fstab; then
    echo "$SWAP_FILE none swap sw 0 0" | sudo tee -a /etc/fstab >/dev/null
fi

echo "vm.swappiness=10" | sudo tee /etc/sysctl.d/99-swappiness.conf >/dev/null
sudo sysctl -p /etc/sysctl.d/99-swappiness.conf

free -h
swapon --show

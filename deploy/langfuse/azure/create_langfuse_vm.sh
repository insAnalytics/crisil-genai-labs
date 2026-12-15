#!/usr/bin/env bash
# Create ONE Linux VM on Azure for the class's shared Langfuse server.
# Run in Crisil's Azure subscription (the NIIT lab subscription does not allow virtual machines).
# Needs: Azure CLI, `az login`, rights to create a resource group, VM, public IP and network security group.
#
#   DNS_LABEL=crisil-langfuse-<something-unique> ADMIN_CIDR=<your-public-ip>/32 bash create_langfuse_vm.sh
#
# Optional: LOCATION (default centralindia), RG, VM, SIZE (default Standard_D4s_v5: 4 vCPU, 16 GiB, Langfuse's
# minimum), CLIENT_CIDR (who may open the web UI; default Internet, narrow it to Crisil's egress range if you can),
# SHUTDOWN_UTC (daily auto-shutdown, HHMM in UTC; default 1400 = 19:30 IST).
set -euo pipefail
: "${DNS_LABEL:?set DNS_LABEL, e.g. crisil-langfuse-x1 (becomes <label>.<region>.cloudapp.azure.com)}"
: "${ADMIN_CIDR:?set ADMIN_CIDR to your own public IP, e.g. 203.0.113.7/32 (SSH is allowed only from there)}"
LOCATION=${LOCATION:-centralindia}
RG=${RG:-rg-langfuse-training}
VM=${VM:-langfuse-training}
SIZE=${SIZE:-Standard_D4s_v5}
CLIENT_CIDR=${CLIENT_CIDR:-Internet}
SHUTDOWN_UTC=${SHUTDOWN_UTC:-1400}
HERE=$(cd "$(dirname "$0")" && pwd)

echo "1/4 resource group $RG in $LOCATION"
az group create -n "$RG" -l "$LOCATION" --tags purpose=genai-training owner=trainer -o none

echo "2/4 VM $VM ($SIZE, Ubuntu 24.04, 128 GB disk, Docker installed by cloud-init)"
az vm create -g "$RG" -n "$VM" --image Canonical:ubuntu-24_04-lts:server:latest --size "$SIZE" --os-disk-size-gb 128 \
  --admin-username azureuser --generate-ssh-keys \
  --public-ip-sku Standard --public-ip-address-dns-name "$DNS_LABEL" \
  --nsg-rule NONE --custom-data "$HERE/cloud-init.yaml" -o none

echo "3/4 network rules: SSH from $ADMIN_CIDR only; HTTP/HTTPS (80, 443) from $CLIENT_CIDR"
NSG=$(az network nsg list -g "$RG" --query "[0].name" -o tsv)
az network nsg rule create -g "$RG" --nsg-name "$NSG" -n allow-ssh-admin --priority 100 \
  --direction Inbound --access Allow --protocol Tcp --destination-port-ranges 22 \
  --source-address-prefixes "$ADMIN_CIDR" -o none
az network nsg rule create -g "$RG" --nsg-name "$NSG" -n allow-web --priority 110 \
  --direction Inbound --access Allow --protocol Tcp --destination-port-ranges 80 443 \
  --source-address-prefixes "$CLIENT_CIDR" -o none

echo "4/4 daily auto-shutdown at $SHUTDOWN_UTC UTC (start it again with: az vm start -g $RG -n $VM)"
az vm auto-shutdown -g "$RG" -n "$VM" --time "$SHUTDOWN_UTC" -o none

FQDN=$(az vm show -d -g "$RG" -n "$VM" --query fqdns -o tsv)
cat <<MSG

Done. Server name: $FQDN
Next (deploy/langfuse/README.md, section 0):
  ssh azureuser@$FQDN
  git clone --depth 1 --branch v4.97.0 https://github.com/langfuse/langfuse.git langfuse-server && cd langfuse-server
  copy docker-compose.override.yml and Caddyfile from this folder into langfuse-server/
  create .env (README section 2) with NEXTAUTH_URL=https://$FQDN and LANGFUSE_HOST=$FQDN
  docker compose up -d
Participants then set LANGFUSE_BASE_URL=https://$FQDN
Delete everything after the course:  az group delete -n $RG --yes
MSG

#!/usr/bin/env bash
# OPTIONAL: create the lab resources with the Azure CLI instead of clicking through the portal.
# The portal steps in 00_Start_Here/03_Azure_Setup_Step_by_Step.md do the same thing.
# Only services, SKUs and regions allowed by the lab policy are used.
#
# Usage (macOS/Linux, or Git Bash on Windows):
#   az login
#   bash infra/create_lab_resources.sh <resource-group> <short-unique-prefix> [region]
# Example:
#   bash infra/create_lab_resources.sh rg-genai-lab-ayan ayanlab eastus2
set -euo pipefail

RG="${1:?resource group}"
PREFIX="${2:?short unique prefix, lowercase letters and digits}"
LOCATION="${3:-eastus2}"            # the trainer's instruction: always East US 2 for model deployments
AI_NAME="${PREFIX}-foundry"
SA_NAME="${PREFIX}docs$RANDOM"      # storage names: 3-24 lowercase letters/digits, globally unique
KV_NAME="${PREFIX}-kv-$RANDOM"

echo "== Resource group (skipped if the lab already gave you one)"
az group show -n "$RG" >/dev/null 2>&1 || az group create -n "$RG" -l "$LOCATION" -o none

echo "== Foundry resource: kind AIServices, SKU S0"
az cognitiveservices account create -n "$AI_NAME" -g "$RG" -l "$LOCATION" \
  --kind AIServices --sku S0 --custom-domain "$AI_NAME" --yes -o none

echo "== Model deployments (capacity is in thousands of tokens per minute; lower it if quota is short)"
az cognitiveservices account deployment create -n "$AI_NAME" -g "$RG" \
  --deployment-name gpt-5-mini --model-name gpt-5-mini --model-version "2025-08-07" \
  --model-format OpenAI --sku-name GlobalStandard --sku-capacity 30 -o none
az cognitiveservices account deployment create -n "$AI_NAME" -g "$RG" \
  --deployment-name text-embedding-3-small --model-name text-embedding-3-small --model-version "1" \
  --model-format OpenAI --sku-name Standard --sku-capacity 30 -o none

echo "== Optional: storage account (Standard_LRS) and Key Vault (standard)"
az storage account create -n "$SA_NAME" -g "$RG" -l "$LOCATION" --sku Standard_LRS -o none || echo "storage skipped"
az keyvault create -n "$KV_NAME" -g "$RG" -l "$LOCATION" --sku standard -o none || echo "key vault skipped"

ENDPOINT=$(az cognitiveservices account show -n "$AI_NAME" -g "$RG" --query properties.endpoint -o tsv)
KEY=$(az cognitiveservices account keys list -n "$AI_NAME" -g "$RG" --query key1 -o tsv)

cat <<EOF

Done. Put these lines in your .env file (the key is shown once here; do not share it):

AZURE_OPENAI_ENDPOINT=${ENDPOINT}
AZURE_OPENAI_API_KEY=${KEY}
AZURE_OPENAI_API_VERSION=2024-02-15-preview
AZURE_OPENAI_MODEL=gpt-5-mini
AZURE_OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small
AZURE_KEY_VAULT_URL=https://${KV_NAME}.vault.azure.net/

Storage account: ${SA_NAME}  (connection string: portal > storage account > Access keys)
If a command failed with 'RequestDisallowedByPolicy', the lab policy blocked that SKU or region.
EOF

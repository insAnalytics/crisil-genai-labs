"""MODULE 6 - Demo 4 (optional): secrets in Key Vault and keyless sign-in with Entra ID.

Needs:  pip install -r requirements-optional.txt
        az login   (Azure CLI), or sign in through the VS Code Azure extension
        AZURE_KEY_VAULT_URL in .env, and a secret named 'azure-openai-api-key' in the vault
        (setup steps: GenAI_Mastery_Course/01_Modules/M6_Security_Governance.md, Lab 6.4)

STEP 1  Read the API key from Key Vault instead of .env (the value is never printed)
STEP 2  Call the model with that key
STEP 3  Try keyless access (Entra ID token instead of a key); explain the result

Run:  python m6_security/demo4_keyvault_and_entra.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings

S = get_settings()
try:
    from azure.identity import DefaultAzureCredential
    from azure.keyvault.secrets import SecretClient
except ImportError:
    raise SystemExit("Install the optional packages first:  pip install -r requirements-optional.txt")

if not S.key_vault_url or "<" in S.key_vault_url:
    raise SystemExit("Set AZURE_KEY_VAULT_URL in .env (e.g. https://<vault-name>.vault.azure.net/)")

credential = DefaultAzureCredential()

print("\nSTEP 1 - Read secret 'azure-openai-api-key' from Key Vault")
try:
    secret = SecretClient(vault_url=S.key_vault_url, credential=credential).get_secret("azure-openai-api-key")
    key = secret.value
    print(f"  got secret version {secret.properties.version[:8]}.., {len(key)} characters (value not printed)")
    print("  same as .env:", key == S.api_key)
except Exception as e:
    raise SystemExit(f"  could not read the secret: {type(e).__name__}: {str(e)[:300]}\n"
                     "  Check: you ran 'az login'; your account has 'Get' secret permission (access policy) or the "
                     "'Key Vault Secrets User' role; the secret name is exactly azure-openai-api-key.")

print("\nSTEP 2 - Call the model with the key from Key Vault")
from openai import AzureOpenAI
from common.llm import make_client
# gpt-5-mini is a reasoning model: max_completion_tokens (room to think + answer) instead of max_tokens
LIMIT = ({"max_completion_tokens": 600, "reasoning_effort": "minimal"} if S.is_reasoning() else {"max_tokens": 5})
client = make_client(key)          # same client rules as the gateway (classic api-version path or v1)
r = client.chat.completions.create(model=S.chat_deployment, **LIMIT,
                                   messages=[{"role": "user", "content": "Reply with: OK"}])
print("  model:", r.choices[0].message.content)

print("\nSTEP 3 - Keyless: an Entra ID token instead of any key")
from azure.identity import get_bearer_token_provider
token_provider = get_bearer_token_provider(credential, "https://cognitiveservices.azure.com/.default")
try:
    if S.use_v1:
        from openai import OpenAI
        keyless = OpenAI(base_url=S.v1_url(S.endpoint), api_key=token_provider)
    else:
        keyless = AzureOpenAI(azure_endpoint=S.endpoint, azure_ad_token_provider=token_provider,
                              api_version=S.effective_api_version)
    r = keyless.chat.completions.create(model=S.chat_deployment, **LIMIT,
                                        messages=[{"role": "user", "content": "Reply with: OK"}])
    print("  keyless call worked:", r.choices[0].message.content)
    print("  You can set AZURE_AUTH_MODE=entra in .env and delete the key from .env.")
except Exception as e:
    print(f"  keyless call failed: {type(e).__name__}: {str(e)[:200]}")
    print("  Usual cause: your account lacks the role 'Cognitive Services OpenAI User' on the resource.")
    print("  In the lab you may not be allowed to assign roles; on Crisil's tenant this is the recommended setup,")
    print("  with a managed identity for apps (App Service) instead of a person's account.")

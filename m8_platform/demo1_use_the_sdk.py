"""MODULE 8 - Demo 1: another team consumes the capabilities through the SDK.

First start the API in a second terminal (from the repository folder):
    python -m uvicorn m8_platform.service.app:app --port 8000
Then run:
    python m8_platform/demo1_use_the_sdk.py
    python m8_platform/demo1_use_the_sdk.py --base-url https://<your-app>.azurewebsites.net   (after deploying)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings
from m8_platform.sdk.crisil_genai_client import CrisilGenAIClient, CrisilGenAIError

p = argparse.ArgumentParser()
p.add_argument("--base-url", default="http://127.0.0.1:8000")
args = p.parse_args()

client = CrisilGenAIClient(args.base_url, api_key=get_settings().service_api_key)
try:
    print("\nSTEP 1 - health:", client.health())
except Exception as e:
    raise SystemExit(f"Cannot reach {args.base_url}: {e}\nStart the API first (see the top of this file).")

print("\nSTEP 2 - ask")
a = client.ask("What corporate guarantee has Aranya Steel given, and what is its downgrade trigger for group support?")
print("  ", a.answer, "\n   citations:", a.citations, "| request id:", a.request_id)

print("\nSTEP 3 - ratios (computed in code by the service)")
print("  ", client.ratios("Nirmaan Highways", "FY2026")["ratios"])

print("\nSTEP 4 - graph")
try:
    g = client.graph("Aranya Renewable Power", "exposure_if_default")
    print(f"   (graph used by the service: {g['graph']})")
    for item in g["result"][:4]:
        print("   ", item["entity"], "-", item["role"])
except CrisilGenAIError as e:
    print("  ", e)
    print("   The service's graph (indexes/graph.json from Module 3) does not contain this entity.")
    print("   Check the extraction (m5_eval/demo3_kg_extraction_eval.py) or delete indexes/graph.json to use the reference graph.")

print("\nSTEP 5 - a wrong key is rejected with a clear error")
try:
    CrisilGenAIClient(args.base_url, api_key="wrong").ratios("Aranya")
except CrisilGenAIError as e:
    print("  ", e)
print("\nThe consuming team wrote no HTTP code, prompts or retrieval logic: that is the point of a capability.")

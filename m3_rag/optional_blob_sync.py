"""MODULE 3 - Optional: keep the source documents in an Azure Storage account (Standard_LRS).

In production, documents land in Blob Storage (from exchange feeds, analysts, etc.) and the ingestion
job reads them from there. This script:
  upload    data/docs/* -> container 'filings'
  download  container 'filings' -> data/docs/  (then run demo1_ingest.py: only changed files are re-embedded)

Needs: pip install azure-storage-blob
       AZURE_STORAGE_CONNECTION_STRING in .env
       (Azure portal > your storage account > Security + networking > Access keys > Connection string)

Run:  python m3_rag/optional_blob_sync.py upload
      python m3_rag/optional_blob_sync.py list
      python m3_rag/optional_blob_sync.py download
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings

S = get_settings()
DOCS = S.data_dir / "docs"
CONTAINER = "filings"

try:
    from azure.storage.blob import BlobServiceClient
except ImportError:
    raise SystemExit("pip install azure-storage-blob   (or: pip install -r requirements-optional.txt)")

conn = os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")
if not conn or "<" in conn:
    raise SystemExit("Set AZURE_STORAGE_CONNECTION_STRING in .env")
service = BlobServiceClient.from_connection_string(conn)
container = service.get_container_client(CONTAINER)
if not container.exists():
    container.create_container()
    print(f"created container '{CONTAINER}'")

action = sys.argv[1] if len(sys.argv) > 1 else "list"
if action == "upload":
    for f in sorted(DOCS.iterdir()):
        if f.is_file():
            with open(f, "rb") as data:
                container.upload_blob(name=f.name, data=data, overwrite=True)
            print("uploaded", f.name)
elif action == "download":
    for blob in container.list_blobs():
        (DOCS / blob.name).write_bytes(container.download_blob(blob.name).readall())
        print("downloaded", blob.name)
    print("Now run: python m3_rag/demo1_ingest.py")
else:
    for blob in container.list_blobs():
        print(f"{blob.name:45s} {blob.size:>9,d} bytes  modified {blob.last_modified:%Y-%m-%d %H:%M}")
print("Portal: storage account > Data storage > Containers > filings")

import logging
import os
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import fastapi
import uvicorn
from fastapi import HTTPException
from huggingface_hub import snapshot_download
from pydantic import BaseModel

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

app = fastapi.FastAPI()


class DownloadRequest(BaseModel):
    model_id: str
    local_dir: str
    token: Optional[str] = None
    source_type: str = "huggingface"


def _download_azure_blob(
    uri: str, target_dir: str, token: Optional[str] = None
) -> None:
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobServiceClient

    parsed = urlsplit(uri)
    if parsed.scheme.lower() != "az" or not parsed.netloc:
        raise ValueError(
            f"Invalid Azure Blob URI {uri!r}; expected az://<container>/<prefix>"
        )
    container_name = parsed.netloc
    prefix = parsed.path.lstrip("/").rstrip("/")
    prefix_with_slash = f"{prefix}/" if prefix else ""

    if token and ("AccountName=" in token or "BlobEndpoint=" in token):
        client = BlobServiceClient.from_connection_string(token)
    elif conn_str := os.environ.get("AZURE_STORAGE_CONNECTION_STRING"):
        client = BlobServiceClient.from_connection_string(conn_str)
    else:
        account_name = os.environ.get("AZURE_STORAGE_ACCOUNT_NAME")
        if not account_name:
            raise ValueError(
                "AZURE_STORAGE_ACCOUNT_NAME or AZURE_STORAGE_CONNECTION_STRING "
                "must be set for Azure Blob downloads"
            )
        suffix = os.environ.get(
            "AZURE_STORAGE_ENDPOINT_SUFFIX", "blob.core.windows.net"
        )
        account_url = f"https://{account_name}.{suffix}"
        sas = token or os.environ.get("AZURE_STORAGE_SAS_TOKEN")
        if sas:
            client = BlobServiceClient(
                account_url=account_url, credential=sas.lstrip("?")
            )
        else:
            client = BlobServiceClient(
                account_url=account_url, credential=DefaultAzureCredential()
            )

    container_client = client.get_container_client(container_name)
    target_real = os.path.realpath(target_dir)
    downloaded = 0
    for blob in container_client.list_blobs(name_starts_with=prefix_with_slash):
        if blob.name.endswith("/"):
            continue
        rel = blob.name[len(prefix_with_slash) :].lstrip("/")
        if not rel:
            continue
        dest = os.path.realpath(os.path.join(target_real, rel))
        if os.path.commonpath([target_real, dest]) != target_real:
            raise ValueError(
                f"Refusing to write blob outside target directory: {blob.name!r}"
            )
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(
                container_client.get_blob_client(blob.name).download_blob().readall()
            )
        downloaded += 1

    if downloaded == 0:
        raise ValueError(f"No blobs found under {uri!r}")


@app.post("/model/download")
async def download(request: DownloadRequest):
    try:
        DOWNLOAD_BASE_DIR = os.path.abspath(
            os.environ.get("LORA_DOWNLOAD_BASE_DIR", "/data/lora-adapters")
        )

        target_dir = os.path.abspath(os.path.join(DOWNLOAD_BASE_DIR, request.local_dir))
        model_id = request.model_id
        if not target_dir.startswith(DOWNLOAD_BASE_DIR):
            raise HTTPException(status_code=400, detail="Invalid 'local_dir' provided.")

        logger.info(f"Downloading {model_id} ({request.source_type}) to {target_dir}")
        os.makedirs(target_dir, exist_ok=True)
        if request.source_type == "azure" or model_id.lower().startswith("az://"):
            _download_azure_blob(model_id, target_dir, token=request.token)
        else:
            snapshot_download(model_id, local_dir=target_dir, token=request.token)
        return {
            "message": f"Successfully downloaded {model_id} to {target_dir}",
            "path": target_dir,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)

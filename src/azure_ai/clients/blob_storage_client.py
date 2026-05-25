import os
from datetime import datetime
from typing import List

from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

from config.azure_config import azure_config


class AzureBlobStorageClient:
    '''Client for Azure Blob Storage operations (backups and context files).'''

    def __init__(self, container_name: str = 'pbip-backups'):
        self.container_name = container_name
        self.blob_service_client = self._build_service_client()
        self._ensure_container_exists()

    def _build_service_client(self) -> BlobServiceClient:
        if azure_config.blob_connection_string:
            return BlobServiceClient.from_connection_string(azure_config.blob_connection_string)
        if azure_config.storage_account_url:
            return BlobServiceClient(
                account_url=azure_config.storage_account_url,
                credential=DefaultAzureCredential(),
            )
        raise ValueError('Azure Blob Storage is not configured.')

    def _ensure_container_exists(self) -> None:
        try:
            self.blob_service_client.create_container(self.container_name)
        except Exception:
            pass

    def upload_file(self, local_path: str, blob_name: str) -> str:
        if not os.path.exists(local_path):
            raise FileNotFoundError(f'File not found: {local_path}')

        container_client = self.blob_service_client.get_container_client(self.container_name)
        with open(local_path, 'rb') as data:
            container_client.upload_blob(blob_name, data, overwrite=True)
        return self.get_blob_url(blob_name)

    def upload_backup(self, local_path: str, blob_name: str) -> str:
        return self.upload_file(local_path, blob_name)

    def download_backup(self, blob_name: str, local_path: str) -> None:
        container_client = self.blob_service_client.get_container_client(self.container_name)
        blob_client = container_client.get_blob_client(blob_name)
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, 'wb') as file_stream:
            download_stream = blob_client.download_blob()
            file_stream.write(download_stream.readall())

    def list_backups(self, prefix: str = '') -> List[dict]:
        container_client = self.blob_service_client.get_container_client(self.container_name)
        blobs = container_client.list_blobs(name_starts_with=prefix)
        return [
            {
                'name': blob.name,
                'size': blob.size,
                'created': blob.creation_time.isoformat() if blob.creation_time else None,
                'modified': blob.last_modified.isoformat() if blob.last_modified else None,
            }
            for blob in blobs
        ]

    def delete_backup(self, blob_name: str) -> None:
        container_client = self.blob_service_client.get_container_client(self.container_name)
        container_client.delete_blob(blob_name)

    def create_timestamped_backup(self, local_path: str, prefix: str = 'backup') -> str:
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = os.path.basename(local_path)
        blob_name = f'{prefix}/{timestamp}_{filename}'
        self.upload_file(local_path, blob_name)
        return blob_name

    def get_blob_url(self, blob_name: str) -> str:
        account_name = self.blob_service_client.account_name
        return f'https://{account_name}.blob.core.windows.net/{self.container_name}/{blob_name}'


def get_blob_storage_client(container_name: str = 'pbip-backups') -> AzureBlobStorageClient:
    return AzureBlobStorageClient(container_name)

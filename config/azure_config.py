from typing import Optional

from config.settings import settings


class AzureConfig:
    '''Azure service configuration.'''

    def __init__(self):
        self.subscription_id = settings.azure_subscription_id
        self.resource_group = settings.azure_resource_group
        self.ai_project_name = settings.azure_ai_project_name
        self.ai_project_endpoint = settings.azure_ai_project_endpoint
        self.ai_model_deployment = settings.azure_ai_model_deployment
        self.storage_account = settings.azure_storage_account
        self.storage_key = settings.azure_storage_key

    @property
    def is_storage_configured(self) -> bool:
        return bool(self.storage_account)

    @property
    def is_foundry_configured(self) -> bool:
        return bool(self.ai_project_endpoint and self.ai_model_deployment)

    @property
    def is_configured(self) -> bool:
        return self.is_storage_configured and self.is_foundry_configured

    @property
    def blob_connection_string(self) -> Optional[str]:
        if not self.storage_account or not self.storage_key:
            return None
        return (
            'DefaultEndpointsProtocol=https;'
            f'AccountName={self.storage_account};'
            f'AccountKey={self.storage_key};'
            'EndpointSuffix=core.windows.net'
        )

    @property
    def storage_account_url(self) -> Optional[str]:
        if not self.storage_account:
            return None
        return f'https://{self.storage_account}.blob.core.windows.net'


azure_config = AzureConfig()

targetScope = 'subscription'

@minLength(1)
@maxLength(64)
@description('Name of the environment (e.g., dev, staging, prod)')
param environmentName string

@minLength(1)
@description('Primary location for all resources')
param location string

@description('Name of the Azure AI Foundry project')
param aiProjectName string = ''

// Tags for all resources
var tags = {
  'azd-env-name': environmentName
}

var resourceToken = toLower(uniqueString(subscription().id, environmentName, location))

// Resource Group
resource rg 'Microsoft.Resources/resourceGroups@2021-04-01' = {
  name: 'rg-${environmentName}'
  location: location
  tags: tags
}

// Container Registry for remote builds
module containerRegistry 'modules/container-registry.bicep' = {
  name: 'containerRegistry'
  scope: rg
  params: {
    name: 'acr${resourceToken}'
    location: location
    tags: tags
  }
}

// Container Apps Environment and App
module containerApp 'modules/container-app.bicep' = {
  name: 'containerApp'
  scope: rg
  params: {
    name: 'coassist-work-api'
    location: location
    tags: tags
    resourceToken: resourceToken
    aiProjectName: aiProjectName
    containerRegistryName: containerRegistry.outputs.name
  }
  dependsOn: [containerRegistry]
}

// Outputs
output AZURE_LOCATION string = location
output AZURE_TENANT_ID string = tenant().tenantId
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = containerRegistry.outputs.loginServer
output SERVICE_API_ENDPOINT string = containerApp.outputs.fqdn
output SERVICE_API_NAME string = containerApp.outputs.name

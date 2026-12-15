targetScope = 'resourceGroup'

@description('Name of the separate Premium Azure Databricks workspace.')
param workspaceName string

@description('Azure region for the Databricks workspace.')
param location string = 'eastus2'

var managedResourceGroupName = 'rg-${workspaceName}-${uniqueString(resourceGroup().id, workspaceName)}'

resource workspace 'Microsoft.Databricks/workspaces@2024-05-01' = {
  name: workspaceName
  location: location
  sku: {
    name: 'premium'
  }
  properties: {
    managedResourceGroupId: subscriptionResourceId('Microsoft.Resources/resourceGroups', managedResourceGroupName)
    defaultCatalog: {
      initialType: 'UnityCatalog'
    }
    parameters: {
      enableNoPublicIp: {
        value: true
      }
    }
  }
}

output workspaceId string = workspace.id
output workspaceHost string = 'https://${workspace.properties.workspaceUrl}'

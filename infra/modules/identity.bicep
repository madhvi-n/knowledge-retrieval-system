// The one identity every app uses to reach storage, search, the queue, the registry and Key Vault.
// Nothing in the apps holds a key for these services.
param name string
param location string

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: name
  location: location
}

output id string = identity.id
output principalId string = identity.properties.principalId
output clientId string = identity.properties.clientId

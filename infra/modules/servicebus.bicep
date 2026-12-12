// A wake-up queue for the worker and the signal Container Apps scales the worker on.
// Jobs themselves live in Postgres; see db/queue_servicebus.py.
param name string
param location string
param principalId string

var dataOwner = '090c5cfd-751d-490a-894a-3ce6f1109419'

resource namespace 'Microsoft.ServiceBus/namespaces@2022-10-01-preview' = {
  name: name
  location: location
  sku: { name: 'Standard', tier: 'Standard' }
  properties: {
    disableLocalAuth: true
    minimumTlsVersion: '1.2'
  }
}

resource queue 'Microsoft.ServiceBus/namespaces/queues@2022-10-01-preview' = {
  parent: namespace
  name: 'ingest'
  properties: {
    lockDuration: 'PT1M'
    defaultMessageTimeToLive: 'PT1H' // a stale wake-up is worthless; the job is still in Postgres
    maxDeliveryCount: 3
  }
}

resource access 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: namespace
  name: guid(namespace.id, principalId, dataOwner)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', dataOwner)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

output id string = namespace.id
output namespaceFqdn string = '${namespace.name}.servicebus.windows.net'
output queueName string = queue.name

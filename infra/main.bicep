// Retriv on Azure: Container Apps for the API, worker and web app; managed Postgres, Redis, Blob Storage,
// Service Bus, AI Search and Key Vault; one managed identity for access. Deploy into an empty resource group:
//   az deployment group create -g <rg> -f infra/main.bicep -p infra/parameters/staging.bicepparam \
//     -p postgresAdminPassword=<password> images='{"api":"...","worker":"...","web":"..."}'
targetScope = 'resourceGroup'

@allowed(['staging', 'prod'])
param environment string
param prefix string = 'retriv'
param location string = resourceGroup().location
param images object
@secure()
param postgresAdminPassword string
param postgresAdminLogin string = 'retrivadmin'
param otlpEndpoint string = ''
param allowedOrigins string
param allowedHosts string
param searchSku string = 'basic'
param modelEnv array = []
param providerKeys array = []
param appVersion string = 'unknown'
@description('Who is told when an alert fires. Leave empty to create no alerts.')
param alertEmail string = ''

var name = '${prefix}-${environment}'
var unique = uniqueString(resourceGroup().id)
// Storage and registry names allow only lowercase letters and digits.
var flat = toLower('${prefix}${environment}')

module identity 'modules/identity.bicep' = {
  name: 'identity'
  params: { name: '${name}-identity', location: location }
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: { name: '${name}-logs', location: location }
}

module registry 'modules/registry.bicep' = {
  name: 'registry'
  params: { name: take('${flat}${unique}', 50), location: location, principalId: identity.outputs.principalId }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: { name: take('${flat}${unique}', 24), location: location, principalId: identity.outputs.principalId }
}

module bus 'modules/servicebus.bicep' = {
  name: 'servicebus'
  params: { name: '${name}-${take(unique, 6)}', location: location, principalId: identity.outputs.principalId }
}

module search 'modules/search.bicep' = {
  name: 'search'
  params: { name: '${name}-${take(unique, 6)}', location: location, principalId: identity.outputs.principalId, sku: searchSku }
}

module postgres 'modules/postgres.bicep' = {
  name: 'postgres'
  params: {
    name: '${name}-${take(unique, 6)}'
    location: location
    adminLogin: postgresAdminLogin
    adminPassword: postgresAdminPassword
  }
}

module redis 'modules/redis.bicep' = {
  name: 'redis'
  params: { name: '${name}-${take(unique, 6)}', location: location }
}

module vault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    name: take('${name}-${unique}', 24)
    location: location
    principalId: identity.outputs.principalId
    databaseUrl: 'postgresql+psycopg://${postgresAdminLogin}:${uriComponent(postgresAdminPassword)}@${postgres.outputs.host}:5432/${postgres.outputs.databaseName}?sslmode=require'
    redisUrl: redis.outputs.url
  }
}

module apps 'modules/containerapps.bicep' = {
  name: 'apps'
  params: {
    prefix: name
    location: location
    logCustomerId: monitoring.outputs.customerId
    logSharedKey: monitoring.outputs.sharedKey
    identityId: identity.outputs.id
    identityClientId: identity.outputs.clientId
    registryServer: registry.outputs.loginServer
    images: images
    keyVaultUri: vault.outputs.uri
    storageAccountUrl: storage.outputs.accountUrl
    storageContainer: storage.outputs.container
    searchEndpoint: search.outputs.endpoint
    serviceBusNamespace: bus.outputs.namespaceFqdn
    queueName: bus.outputs.queueName
    otlpEndpoint: otlpEndpoint
    allowedOrigins: allowedOrigins
    allowedHosts: allowedHosts
    appEnv: 'production'
    appVersion: appVersion
    modelEnv: modelEnv
    providerKeys: providerKeys
  }
}

module alerts 'modules/alerts.bicep' = if (!empty(alertEmail)) {
  name: 'alerts'
  params: {
    prefix: name
    email: alertEmail
    apiId: apps.outputs.apiId
    workerId: apps.outputs.workerId
    postgresId: postgres.outputs.id
    serviceBusId: bus.outputs.id
    redisId: redis.outputs.id
  }
}

output webUrl string = apps.outputs.webUrl
output registryServer string = registry.outputs.loginServer
output registryName string = registry.outputs.name
output keyVaultName string = vault.outputs.name
output apiAppName string = apps.outputs.apiName
output workerAppName string = apps.outputs.workerName
output webAppName string = apps.outputs.webName
output identityPrincipalId string = identity.outputs.principalId

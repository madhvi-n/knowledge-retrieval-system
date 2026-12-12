// The environment and the three apps. Revisions are kept side by side ("Multiple" mode), so a rollback is
// moving traffic back to the previous revision (.github/workflows/rollback.yml), not redeploying.
param prefix string
param location string
param logCustomerId string
@secure()
param logSharedKey string
param identityId string
param identityClientId string
param registryServer string
param images object // { api, worker, web } full image references, ideally by digest
param keyVaultUri string
param storageAccountUrl string
param storageContainer string
param searchEndpoint string
param serviceBusNamespace string
param queueName string
param otlpEndpoint string
param allowedOrigins string
param allowedHosts string
param appEnv string = 'production'
param appVersion string = 'unknown'
param modelEnv array = [] // [{ name, value }] for providers and models, e.g. ANSWER_PROVIDER
param providerKeys array = [] // [{ secret, env }] Key Vault secrets exposed as environment variables
param apiMaxReplicas int = 5
param workerMaxReplicas int = 5

var secretNames = concat(['database-url', 'redis-url', 'secret-key', 'totp-encryption-key'], map(providerKeys, k => k.secret))
var secrets = [for name in secretNames: {
  name: name
  keyVaultUrl: '${keyVaultUri}secrets/${name}'
  identity: identityId
}]
var providerEnv = [for k in providerKeys: { name: k.env, secretRef: k.secret }]

var common = concat([
  { name: 'APP_ENV', value: appEnv }
  { name: 'APP_VERSION', value: appVersion }
  { name: 'DATABASE_URL', secretRef: 'database-url' }
  { name: 'REDIS_URL', secretRef: 'redis-url' }
  { name: 'SECRET_KEY', secretRef: 'secret-key' }
  { name: 'TOTP_ENCRYPTION_KEY', secretRef: 'totp-encryption-key' }
  { name: 'AZURE_CLIENT_ID', value: identityClientId } // tells the Azure libraries which identity to use
  { name: 'SEARCH_BACKEND', value: 'azure_search' }
  { name: 'AZURE_SEARCH_ENDPOINT', value: searchEndpoint }
  { name: 'FILE_STORE', value: 'azure_blob' }
  { name: 'AZURE_STORAGE_ACCOUNT_URL', value: storageAccountUrl }
  { name: 'AZURE_STORAGE_CONTAINER', value: storageContainer }
  { name: 'JOB_QUEUE', value: 'servicebus' }
  { name: 'SERVICEBUS_NAMESPACE', value: serviceBusNamespace }
  { name: 'SERVICEBUS_QUEUE', value: queueName }
  { name: 'OTEL_EXPORTER_OTLP_ENDPOINT', value: otlpEndpoint }
  { name: 'ALLOWED_ORIGINS', value: allowedOrigins }
  { name: 'ALLOWED_HOSTS', value: allowedHosts }
], modelEnv, providerEnv)

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-env'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: { customerId: logCustomerId, sharedKey: logSharedKey }
    }
  }
}

var identityBlock = { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
var registries = [{ server: registryServer, identity: identityId }]

resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${prefix}-api'
  location: location
  identity: identityBlock
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      activeRevisionsMode: 'Multiple'
      secrets: secrets
      registries: registries
      ingress: {
        external: false // only the web app reaches the API
        targetPort: 8000
        transport: 'auto'
        allowInsecure: true // inside the environment only; the public side is HTTPS
        traffic: [{ latestRevision: true, weight: 100 }]
      }
    }
    template: {
      containers: [{
        name: 'api'
        image: images.api
        command: ['sh', '-c', 'python -m db.migrate && uvicorn api.main:app --host 0.0.0.0 --port 8000 --proxy-headers']
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: common
        probes: [
          { type: 'Liveness', httpGet: { path: '/api/health', port: 8000 }, periodSeconds: 20 }
          { type: 'Readiness', httpGet: { path: '/api/health', port: 8000 }, periodSeconds: 10 }
        ]
      }]
      scale: {
        minReplicas: 1
        maxReplicas: apiMaxReplicas
        rules: [{ name: 'http', http: { metadata: { concurrentRequests: '30' } } }]
      }
    }
  }
}

// The preview API is needed for scaling on the queue with a managed identity (no connection string exists).
resource worker 'Microsoft.App/containerApps@2024-10-02-preview' = {
  name: '${prefix}-worker'
  location: location
  identity: identityBlock
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      activeRevisionsMode: 'Multiple'
      secrets: secrets
      registries: registries
    }
    template: {
      containers: [{
        name: 'worker'
        image: images.worker
        command: ['python', '-m', 'worker.main']
        resources: { cpu: json('1.0'), memory: '2Gi' } // parsing and embedding are the heavy part
        env: common
      }]
      scale: {
        minReplicas: 1 // always one, so a wake-up message is never the only thing that starts it
        maxReplicas: workerMaxReplicas
        rules: [{
          name: 'queue'
          custom: {
            type: 'azure-servicebus'
            metadata: { queueName: queueName, namespace: serviceBusNamespace, messageCount: '5' }
            identity: identityId
          }
        }]
      }
    }
  }
}

resource web 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${prefix}-web'
  location: location
  identity: identityBlock
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      activeRevisionsMode: 'Multiple'
      registries: registries
      ingress: {
        external: true
        targetPort: 80
        transport: 'auto'
        allowInsecure: false
        traffic: [{ latestRevision: true, weight: 100 }]
      }
    }
    template: {
      containers: [{
        name: 'web'
        image: images.web
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: [{ name: 'API_UPSTREAM', value: 'http://${api.name}' }]
        probes: [{ type: 'Readiness', httpGet: { path: '/', port: 80 }, periodSeconds: 10 }]
      }]
      scale: { minReplicas: 1, maxReplicas: 3, rules: [{ name: 'http', http: { metadata: { concurrentRequests: '100' } } }] }
    }
  }
}

output webUrl string = 'https://${web.properties.configuration.ingress.fqdn}'
output apiId string = api.id
output workerId string = worker.id
output apiName string = api.name
output workerName string = worker.name
output webName string = web.name

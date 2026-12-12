using '../main.bicep'

param environment = 'prod'
param images = json(readEnvironmentVariable('IMAGES_JSON', '{"api":"mcr.microsoft.com/k8se/quickstart:latest","worker":"mcr.microsoft.com/k8se/quickstart:latest","web":"mcr.microsoft.com/k8se/quickstart:latest"}'))
param appVersion = readEnvironmentVariable('APP_VERSION', 'dev')
param postgresAdminPassword = readEnvironmentVariable('POSTGRES_ADMIN_PASSWORD', '') // set by the pipeline, never stored here
param allowedOrigins = readEnvironmentVariable('WEB_ORIGIN', 'https://example.invalid')
param allowedHosts = readEnvironmentVariable('WEB_HOST', 'example.invalid')
param searchSku = 'standard'
param modelEnv = [
  { name: 'EMBEDDING_PROVIDER', value: 'huggingface' }
  { name: 'ANSWER_PROVIDER', value: 'anthropic' }
]
param providerKeys = [
  { secret: 'anthropic-api-key', env: 'ANTHROPIC_API_KEY' }
]
param alertEmail = readEnvironmentVariable('ALERT_EMAIL', '')

// What pages the on-call person. Each rule is explained, with what to do, in docs/runbook.md.
// Traces and metrics sent over OTLP (answer time, abstention rate, ingestion failures, cost) get their alerts in
// the OTLP backend, not here: see the runbook.
param prefix string
param email string
param apiId string
param workerId string
param postgresId string
param serviceBusId string
param redisId string

resource oncall 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: '${prefix}-oncall'
  location: 'global'
  properties: {
    groupShortName: 'retriv'
    enabled: true
    emailReceivers: [{ name: 'oncall', emailAddress: email, useCommonAlertSchema: true }]
  }
}

var rules = [
  {
    name: 'api-5xx'
    description: 'The API is answering with server errors.'
    scope: apiId
    namespace: 'Microsoft.App/containerapps'
    metric: 'Requests'
    aggregation: 'Total'
    operator: 'GreaterThan'
    threshold: 5
    dimension: { name: 'statusCodeCategory', operator: 'Include', values: ['5xx'] }
    severity: 1
  }
  {
    name: 'api-restarts'
    description: 'The API container keeps restarting.'
    scope: apiId
    namespace: 'Microsoft.App/containerapps'
    metric: 'RestartCount'
    aggregation: 'Total'
    operator: 'GreaterThan'
    threshold: 3
    dimension: null
    severity: 1
  }
  {
    name: 'worker-restarts'
    description: 'The worker keeps restarting, so documents are not being processed.'
    scope: workerId
    namespace: 'Microsoft.App/containerapps'
    metric: 'RestartCount'
    aggregation: 'Total'
    operator: 'GreaterThan'
    threshold: 3
    dimension: null
    severity: 2
  }
  {
    name: 'queue-backlog'
    description: 'Wake-up messages are piling up: the worker is not keeping up or is down.'
    scope: serviceBusId
    namespace: 'Microsoft.ServiceBus/namespaces'
    metric: 'ActiveMessages'
    aggregation: 'Average'
    operator: 'GreaterThan'
    threshold: 50
    dimension: null
    severity: 2
  }
  {
    name: 'postgres-cpu'
    description: 'The database is under sustained CPU pressure.'
    scope: postgresId
    namespace: 'Microsoft.DBforPostgreSQL/flexibleServers'
    metric: 'cpu_percent'
    aggregation: 'Average'
    operator: 'GreaterThan'
    threshold: 85
    dimension: null
    severity: 2
  }
  {
    name: 'postgres-storage'
    description: 'The database disk is nearly full.'
    scope: postgresId
    namespace: 'Microsoft.DBforPostgreSQL/flexibleServers'
    metric: 'storage_percent'
    aggregation: 'Average'
    operator: 'GreaterThan'
    threshold: 85
    dimension: null
    severity: 1
  }
  {
    name: 'redis-memory'
    description: 'The cache is nearly out of memory.'
    scope: redisId
    namespace: 'Microsoft.Cache/redis'
    metric: 'usedmemorypercentage'
    aggregation: 'Maximum'
    operator: 'GreaterThan'
    threshold: 90
    dimension: null
    severity: 3
  }
]

resource alert 'Microsoft.Insights/metricAlerts@2018-03-01' = [for rule in rules: {
  name: '${prefix}-${rule.name}'
  location: 'global'
  properties: {
    description: rule.description
    severity: rule.severity
    enabled: true
    scopes: [rule.scope]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: rule.name
          metricNamespace: rule.namespace
          metricName: rule.metric
          operator: rule.operator
          threshold: rule.threshold
          timeAggregation: rule.aggregation
          criterionType: 'StaticThresholdCriterion'
          dimensions: rule.dimension == null ? [] : [rule.dimension!]
        }
      ]
    }
    actions: [{ actionGroupId: oncall.id }]
  }
}]

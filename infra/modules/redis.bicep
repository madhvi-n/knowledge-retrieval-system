param name string
param location string

resource redis 'Microsoft.Cache/redis@2023-08-01' = {
  name: name
  location: location
  properties: {
    sku: { name: 'Basic', family: 'C', capacity: 0 }
    enableNonSslPort: false
    minimumTlsVersion: '1.2'
  }
}

output id string = redis.id
output host string = redis.properties.hostName
#disable-next-line outputs-should-not-contain-secrets
output url string = 'rediss://:${redis.listKeys().primaryKey}@${redis.properties.hostName}:6380/0'

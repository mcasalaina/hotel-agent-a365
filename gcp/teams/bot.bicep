// Declarative alternative to create_bot.sh + set_endpoint.sh for the Azure Bot registration of the
// Google Cloud hotel Teams bot. It reuses the Agent 365 bot module, which creates the F0 global
// SingleTenant bot and the Teams channel. Deploy it only once the Cloud Run relay URL exists:
//
//   az deployment group create -g <rg> -f gcp/teams/bot.bicep \
//     -p botAppId=<bot app id> tenantId=<tenant id> relayUrl=https://<relay>.run.app
//
// The Entra app and the OAuth connection (which needs the client secret) stay script-managed:
// create_bot.sh and configure_oauth.sh.

@description('Azure Bot Service resource name.')
param botName string = 'hotel-gcp-guest-services-bot'

@description('Client ID of the "Hotel Guest Services GCP Bot" Entra app.')
param botAppId string

@description('Microsoft Entra tenant ID.')
param tenantId string

@description('Cloud Run URL of hotel-teams-relay, without a path.')
param relayUrl string

module bot '../../infra/agent365/bot-service.bicep' = {
  name: 'hotel-gcp-bot'
  params: {
    botName: botName
    displayName: 'Hotel Guest Services (Google Cloud)'
    blueprintClientId: botAppId
    tenantId: tenantId
    endpoint: '${relayUrl}/api/messages'
    botServiceSku: 'F0'
  }
}

output botServiceArmId string = bot.outputs.botServiceArmId
output messagingEndpoint string = bot.outputs.messagingEndpoint

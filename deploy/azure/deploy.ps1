[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ResourceGroup,

    [string]$Location = "westeurope",

    [string]$NamePrefix = "tgai",

    [ValidateSet("prod", "test")]
    [string]$EnvironmentName = "prod",

    [Parameter(Mandatory = $true)]
    [string]$BotToken,

    [Parameter(Mandatory = $true)]
    [string]$MySqlAdminPassword,

    [Parameter(Mandatory = $true)]
    [string]$DeepSeekGrouperKey,

    [Parameter(Mandatory = $true)]
    [string]$DeepSeekGeneratorKey,

    [string]$ExpectedBotUsername = "newsshifterbot",

    [string]$MySqlDatabase = "tgai",

    [int]$RedisDatabase = 1,

    [string]$OperatorChatId = "",

    [string]$ProxyUrl = "",

    [string]$ImageTag = (Get-Date -Format "yyyyMMddHHmm"),

    [int]$MigrationWaitSeconds = 180
)

$ErrorActionPreference = "Stop"

function Assert-CommandSucceeded {
    param([string]$Description)
    if ($LASTEXITCODE -ne 0) {
        throw "Azure CLI command failed: $Description"
    }
}

if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw "Azure CLI (az) is not installed. Install it and run az login first."
}

if ($MySqlAdminPassword.Length -lt 12) {
    throw "MySqlAdminPassword must be at least 12 characters."
}

az account show --only-show-errors | Out-Null
Assert-CommandSucceeded "az login / subscription"

az extension add --upgrade --name containerapp --only-show-errors | Out-Null
Assert-CommandSucceeded "install containerapp extension"

$suffix = Get-Random -Minimum 1000 -Maximum 9999
$acrName = (("acr{0}{1}{2}" -f $NamePrefix, $EnvironmentName, $suffix).ToLower() -replace "[^a-z0-9]", "")
$acrName = $acrName.Substring(0, [Math]::Min(50, $acrName.Length))
$workspaceName = "log-$NamePrefix-$EnvironmentName"
$mysqlName = "mysql-$NamePrefix-$EnvironmentName-$suffix"
$redisName = "redis-$NamePrefix-$EnvironmentName-$suffix"
$environmentName = "cae-$NamePrefix-$EnvironmentName"
$botAppName = "ca-$NamePrefix-bot"
$workerAppName = "ca-$NamePrefix-worker"
$migrationJobName = "job-$NamePrefix-migrate"
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$mysqlAdminUser = "tgaiadmin"

Write-Host "Resource group: $ResourceGroup"
Write-Host "Location:       $Location"
Write-Host "ACR:            $acrName"
Write-Host "MySQL:          $mysqlName"
Write-Host "Redis:          $redisName"
Write-Host "ACA env:        $environmentName"

Write-Host "`n[1/7] Creating resource group..."
az group create --name $ResourceGroup --location $Location --only-show-errors | Out-Null
Assert-CommandSucceeded "create resource group"

Write-Host "`n[2/7] Creating Log Analytics and ACR..."
$workspaceId = az monitor log-analytics workspace create `
    --resource-group $ResourceGroup `
    --workspace-name $workspaceName `
    --location $Location `
    --query customerId -o tsv `
    --only-show-errors
Assert-CommandSucceeded "create Log Analytics workspace"

$workspaceKey = az monitor log-analytics workspace get-shared-keys `
    --resource-group $ResourceGroup `
    --workspace-name $workspaceName `
    --query primarySharedKey -o tsv `
    --only-show-errors
Assert-CommandSucceeded "get Log Analytics key"

az acr create `
    --resource-group $ResourceGroup `
    --name $acrName `
    --location $Location `
    --sku Basic `
    --admin-enabled `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create ACR"

Write-Host "`n[3/7] Building image in ACR..."
az acr build `
    --registry $acrName `
    --image "tgai:$ImageTag" `
    --file "$repoRoot\Dockerfile" `
    $repoRoot `
    --only-show-errors
Assert-CommandSucceeded "az acr build"

$acrLoginServer = az acr show --name $acrName --query loginServer -o tsv --only-show-errors
$acrUsername = $acrName
$acrPassword = az acr credential show --name $acrName --query passwords[0].value -o tsv --only-show-errors

Write-Host "`n[4/7] Creating managed MySQL and Redis..."
az mysql flexible-server create `
    --resource-group $ResourceGroup `
    --name $mysqlName `
    --location $Location `
    --admin-user $mysqlAdminUser `
    --admin-password $MySqlAdminPassword `
    --tier Burstable `
    --sku-name Standard_B1ms `
    --storage-size 32 `
    --version 8.0 `
    --public-access 0.0.0.0 `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create MySQL Flexible Server"

az mysql flexible-server db create `
    --resource-group $ResourceGroup `
    --server-name $mysqlName `
    --database-name $MySqlDatabase `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create MySQL database"

az mysql flexible-server firewall-rule create `
    --resource-group $ResourceGroup `
    --name AllowAzureServices `
    --server-name $mysqlName `
    --start-ip-address 0.0.0.0 `
    --end-ip-address 0.0.0.0 `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "allow Azure services to MySQL"

az redis create `
    --resource-group $ResourceGroup `
    --name $redisName `
    --location $Location `
    --sku Standard `
    --vm-size c1 `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create Azure Cache for Redis"

$mysqlHost = az mysql flexible-server show `
    --resource-group $ResourceGroup `
    --name $mysqlName `
    --query fullyQualifiedDomainName -o tsv `
    --only-show-errors
Assert-CommandSucceeded "get MySQL host"

$redisHost = az redis show `
    --resource-group $ResourceGroup `
    --name $redisName `
    --query hostName -o tsv `
    --only-show-errors
Assert-CommandSucceeded "get Redis host"

$redisKey = az redis list-keys `
    --resource-group $ResourceGroup `
    --name $redisName `
    --query primaryKey -o tsv `
    --only-show-errors
Assert-CommandSucceeded "get Redis key"

$mysqlDsn = "mysql+aiomysql://{0}:{1}@{2}:3306/{3}" -f `
    $mysqlAdminUser, `
    [uri]::EscapeDataString($MySqlAdminPassword), `
    $mysqlHost, `
    $MySqlDatabase
$redisUrl = "rediss://:{0}@{1}:6380/{2}" -f `
    [uri]::EscapeDataString($redisKey), `
    $redisHost, `
    $RedisDatabase

Write-Host "`n[5/7] Creating Container Apps environment..."
az containerapp env create `
    --resource-group $ResourceGroup `
    --name $environmentName `
    --location $Location `
    --logs-destination log-analytics `
    --logs-workspace-id $workspaceId `
    --logs-workspace-key $workspaceKey `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create Container Apps environment"

$secrets = @(
    "bot-token=$BotToken",
    "mysql-dsn=$mysqlDsn",
    "redis-url=$redisUrl",
    "deepseek-grouper-api-key=$DeepSeekGrouperKey",
    "deepseek-generator-api-key=$DeepSeekGeneratorKey"
)
if ($ProxyUrl) {
    $secrets += "proxy-url=$ProxyUrl"
}

$envVars = @(
    "BOT_TOKEN=secretref:bot-token",
    "MYSQL_DSN=secretref:mysql-dsn",
    "REDIS_URL=secretref:redis-url",
    "DEEPSEEK_GROUPER_API_KEY=secretref:deepseek-grouper-api-key",
    "DEEPSEEK_GENERATOR_API_KEY=secretref:deepseek-generator-api-key",
    "DEEPSEEK_GROUPER_BASE_URL=https://api.deepseek.com",
    "DEEPSEEK_GENERATOR_BASE_URL=https://api.deepseek.com",
    "DEEPSEEK_GROUPER_MODEL=deepseek-chat",
    "DEEPSEEK_GENERATOR_MODEL=deepseek-chat",
    "APP_ENV=$EnvironmentName",
    "EXPECTED_BOT_USERNAME=$ExpectedBotUsername",
    "EXPECTED_MYSQL_DATABASE=$MySqlDatabase",
    "EXPECTED_REDIS_DB=$RedisDatabase",
    "MYSQL_SSL=true",
    "MYSQL_SSL_VERIFY_CERT=true",
    "MYSQL_SSL_VERIFY_IDENTITY=true"
)
if ($OperatorChatId) {
    $envVars += "OPERATOR_CHAT_ID=$OperatorChatId"
}
if ($ProxyUrl) {
    $envVars += "PROXY_URL=secretref:proxy-url"
}

$registryArgs = @(
    "--registry-server", $acrLoginServer,
    "--registry-username", $acrUsername,
    "--registry-password", $acrPassword
)

Write-Host "`n[6/7] Creating and running migration job..."
az containerapp job create `
    --resource-group $ResourceGroup `
    --name $migrationJobName `
    --environment $environmentName `
    --image "$acrLoginServer/tgai:$ImageTag" `
    --trigger-type Manual `
    --replica-timeout 1800 `
    --replica-retry-limit 1 `
    --parallelism 1 `
    --replica-completion-count 1 `
    --secrets $secrets `
    --env-vars $envVars `
    --command "/app/scripts/run_migrate.sh" `
    @registryArgs `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create migration job"

az containerapp job start `
    --resource-group $ResourceGroup `
    --name $migrationJobName `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "start migration job"

Write-Host "Waiting $MigrationWaitSeconds seconds for migration job..."
Start-Sleep -Seconds $MigrationWaitSeconds

Write-Host "`n[7/7] Creating bot and worker Container Apps..."
az containerapp create `
    --resource-group $ResourceGroup `
    --name $botAppName `
    --environment $environmentName `
    --image "$acrLoginServer/tgai:$ImageTag" `
    --min-replicas 1 `
    --max-replicas 1 `
    --cpu 0.5 `
    --memory 1.0Gi `
    --secrets $secrets `
    --env-vars $envVars `
    --command "/app/scripts/run_bot.sh" `
    @registryArgs `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create bot container app"

az containerapp create `
    --resource-group $ResourceGroup `
    --name $workerAppName `
    --environment $environmentName `
    --image "$acrLoginServer/tgai:$ImageTag" `
    --min-replicas 1 `
    --max-replicas 1 `
    --cpu 0.5 `
    --memory 1.0Gi `
    --secrets $secrets `
    --env-vars $envVars `
    --command "/app/scripts/run_worker.sh" `
    @registryArgs `
    --only-show-errors | Out-Null
Assert-CommandSucceeded "create worker container app"

Write-Host "`nDeployment complete."
Write-Host "Bot app:    $botAppName"
Write-Host "Worker app: $workerAppName"
Write-Host "Job:        $migrationJobName"
Write-Host "Image:      $acrLoginServer/tgai:$ImageTag"
Write-Host ""
Write-Host "Check logs:"
Write-Host "  az containerapp logs show -g $ResourceGroup -n $botAppName --follow"
Write-Host "  az containerapp logs show -g $ResourceGroup -n $workerAppName --follow"
Write-Host ""
Write-Host "If migration failed, inspect the job:"
Write-Host "  az containerapp job execution list -g $ResourceGroup -n $migrationJobName -o table"

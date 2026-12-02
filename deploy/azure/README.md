# Azure Container Apps deployment

This is the first deployment path for NewsShifter on Azure.

## What the script creates

- Resource group.
- Log Analytics workspace.
- Azure Container Registry and the `tgai` image.
- Azure Database for MySQL Flexible Server (`tgai` database).
- Azure Cache for Redis with TLS.
- Azure Container Apps environment.
- One-off migration job: `alembic upgrade head` + `python -m scripts.seed_data`.
- `ca-<prefix>-bot` Container App, one replica, no ingress.
- `ca-<prefix>-worker` Container App, one replica, no ingress.

The script uses the CLI instead of Bicep because it can be run incrementally and inspected step by step. Private endpoints/VNet hardening is a separate follow-up; the first version uses managed services with public endpoints protected by TLS and passwords.

## Prerequisites

- Azure CLI installed and logged in:
  ```powershell
  az login
  az account show
  ```
- Permission to create resource groups, ACR, MySQL, Redis and Container Apps.
- The repository root is the parent of `deploy/azure`.
- Docker is not required locally: the image is built by `az acr build`.

## Deploy test environment first

Choose names that do not collide with production:

```powershell
Set-Location E:\TgAI_deploy

.\deploy\azure\deploy.ps1 `
  -ResourceGroup rg-tgai-test `
  -EnvironmentName test `
  -NamePrefix tgaitest `
  -ExpectedBotUsername SVEGAKs_bot `
  -MySqlDatabase tgai_testbot `
  -RedisDatabase 2 `
  -BotToken "<test bot token>" `
  -MySqlAdminPassword "<strong mysql password>" `
  -DeepSeekGrouperKey "<grouper key>" `
  -DeepSeekGeneratorKey "<generator key>"
```

## Deploy production

```powershell
Set-Location E:\TgAI_deploy

.\deploy\azure\deploy.ps1 `
  -ResourceGroup rg-tgai-prod `
  -EnvironmentName prod `
  -NamePrefix tgai `
  -ExpectedBotUsername newsshifterbot `
  -MySqlDatabase tgai `
  -RedisDatabase 1 `
  -BotToken "<production bot token>" `
  -MySqlAdminPassword "<strong mysql password>" `
  -DeepSeekGrouperKey "<grouper key>" `
  -DeepSeekGeneratorKey "<generator key>" `
  -OperatorChatId "<operator chat id>"
```

Add `-ProxyUrl` only if the Azure region cannot reach Telegram directly.

## Important: do not run two pollers

The bot must always run as exactly one process. The script sets `minReplicas=1` and `maxReplicas=1`. The application also has a Redis polling lock. Do not create a second bot Container App or run the local production bot against the same token.

## Data migration and cutover

The script deploys an empty database. To move existing production data:

1. Stop the local production bot and worker.
2. Add a temporary firewall rule for your current IP:
   ```powershell
   $myIp = (Invoke-RestMethod https://api.ipify.org)
   az mysql flexible-server firewall-rule create `
     -g rg-tgai-prod `
     -n <mysql-server-name> `
     --name AllowOperatorIP `
     --start-ip-address $myIp `
     --end-ip-address $myIp
   ```
3. Dump the local database:
   ```powershell
   docker exec tgai-mysql sh -c "mysqldump -utgai -p<password> --single-transaction --routines --triggers tgai > /tmp/tgai.sql"
   docker cp tgai-mysql:/tmp/tgai.sql E:\backups\tgai_before_azure.sql
   ```
4. Restore into Azure MySQL (use `mysql:8.0` client, SSL required):
   ```powershell
   Get-Content E:\backups\tgai_before_azure.sql -Raw |
     docker run --rm -i `
       -e MYSQL_PWD="<mysql password>" `
       mysql:8.0 `
       mysql --ssl-mode=REQUIRED -h <mysql-host> -u tgaiadmin tgai
   ```
5.  Scale Azure apps down before restore if they were already created:
   ```powershell
   az containerapp update -g rg-tgai-prod -n ca-tgai-bot --min-replicas 0 --max-replicas 0
   az containerapp update -g rg-tgai-prod -n ca-tgai-worker --min-replicas 0 --max-replicas 0
   ```
6. Run the migration job again:
   ```powershell
   az containerapp job start -g rg-tgai-prod -n job-tgai-migrate
   ```
7. Scale apps back to one replica:
   ```powershell
   az containerapp update -g rg-tgai-prod -n ca-tgai-bot --min-replicas 1 --max-replicas 1
   az containerapp update -g rg-tgai-prod -n ca-tgai-worker --min-replicas 1 --max-replicas 1
   ```
8. Remove the temporary firewall rule:
   ```powershell
   az mysql flexible-server firewall-rule delete `
     -g rg-tgai-prod `
     -n <mysql-server-name> `
     --name AllowOperatorIP
   ```

## Verification

```powershell
az containerapp logs show -g rg-tgai-prod -n ca-tgai-bot --follow
az containerapp logs show -g rg-tgai-prod -n ca-tgai-worker --follow
```

Expected bot log:

```text
Runtime identity: env=prod bot=@newsshifterbot db=tgai redis_db=1
Run polling for bot @newsshifterbot id=...
```

Expected worker log:

```text
Runtime identity: env=prod bot=@newsshifterbot db=tgai redis_db=1
Starting worker for ...
```

Check migration status:

```powershell
az containerapp job execution list -g rg-tgai-prod -n job-tgai-migrate -o table
```

## Rollback

1. Stop Azure apps:
   ```powershell
   az containerapp update -g rg-tgai-prod -n ca-tgai-bot --min-replicas 0 --max-replicas 0
   az containerapp update -g rg-tgai-prod -n ca-tgai-worker --min-replicas 0 --max-replicas 0
   ```
2. Start the local production bot and worker from `E:\TgAI`.
3. Restore the local MySQL backup if the Azure database was modified after the cutover.
4. Restore the local `.env` and `config.py` from `E:\backups` if necessary.

## Security notes

- MySQL and Redis passwords are passed as Container App secrets, not baked into the image.
- `.env` and `config.py` are excluded by `.dockerignore`.
- Bot and worker use no ingress.
- For a hardened production deployment, add:
  - VNet integration for the Container Apps environment;
  - private endpoints for MySQL and Redis;
  - Key Vault with managed identity;
  - ACR pull via managed identity;
  - NSG/firewall restrictions and Azure Monitor alerts.
- The first version uses public managed endpoints to keep the initial deployment short. Do not expose MySQL/Redis beyond the required Azure/TLS access.

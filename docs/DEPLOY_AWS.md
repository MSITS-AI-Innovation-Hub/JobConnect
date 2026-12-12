# Deploying JobConnect to AWS

This puts JobConnect on AWS so it runs without a developer laptop: the API, the website, the
database, and the stored resume files. Everything is in **us-east-1** and tagged
`Project=jobconnect`. Allow about two hours the first time; later updates take about 5
minutes.

> **Status (2026-11-16):** running in the MSU account. The API (image `df6719e`) was
> created on 2026-11-14 with steps 1-4; the database, secrets, resume bucket, website, and
> Google sign-in were added on 2026-11-16 with steps 5-11. The account had no default VPC,
> so step 2b was used. Only HTTPS (port 443) is open to the internet. Weekly emails are not
> set up on AWS. The AI resume reader (Claude Sonnet 4.5) works on AWS: the MSU block on
> it was gone when checked on 2026-11-16 (see `docs/BEDROCK_INTEGRATION.md`).

Addresses:
- Website: https://jobconnect.YOUR-AMPLIFY-APP-ID.amplifyapp.com
- API: https://YOUR-API-ADDRESS

## What gets created

| Service | What it does for us |
|---------|---------------------|
| Amazon ECR | Stores the container image (`jobconnect-api`) |
| ECS Express Mode on Fargate | Runs the API; creates a load balancer, HTTPS address, scaling |
| AWS Amplify Hosting | Serves the website (app and branch `jobconnect`) from a zip file |
| RDS for PostgreSQL | The database `jobconnect-db`: jobs, accounts, profiles, saved jobs |
| Amazon S3 | Resume files of signed-in users (`jobconnect-resumes-<ACCOUNT_ID>`) |
| SSM Parameter Store | Two secrets: the database URL and the session key |
| Amazon Bedrock | Nova embeddings for the meaning score, through the task's IAM role |
| IAM | Three roles and their policies (step 2) |
| Amazon CloudWatch | Container logs and the alarm Express Mode creates |
| AWS Budgets | Email alert on spending (`jobconnect-monthly`) |

What runs inside the container:
- Jobs are stored in the database. Since 2026-11-17 they are real MDES postings
  (`JOB_SOURCE=mdes`), loaded daily by a separate scheduled task (step 12). On start,
  `scripts/start.sh` syncs the collected file from S3 unless a sync ran in the last 6 hours.
  Before that, the service used the 36 synthetic sample jobs. The data stays in the database
  between deployments.
- The O*NET catalog is built into the image.
- Resumes uploaded without signing in are processed in memory and never stored.
- Signed-in users (Google sign-in) can save their profile and resume. The profile goes to the
  database; the file goes to the S3 bucket under `resumes/<user id>/`. Deleting the resume or
  the account deletes the file.
- There is no public sync or admin endpoint.

Estimated cost for one small task running all month:
- Fargate (0.5 vCPU, 1 GB): about $18
- Load balancer: about $17-22
- Public IPv4 addresses: about $8-11
- Logs, ECR and Bedrock: a few dollars
- RDS db.t4g.micro: about $12, plus about $2.30 for 20 GB of gp3 storage. Backups stay within
  the free allowance.
- Amplify hosting: under $1
- The daily MDES refresh task (0.5 vCPU for a few minutes a day): well under $1
- S3, KMS, and Parameter Store: pennies

That comes to roughly **$60-70 a month**. These are list prices; check the
[AWS Pricing Calculator](https://calculator.aws/), and see the budget in step 11.

## Not set up yet

- **Weekly job emails.** There is no Amazon SES setup and no schedule. Users can save the
  email setting, but nothing sends.
- **Database migrations.** Tables are created at startup, but new columns are not added
  automatically (see "Updating after code changes").

---

## One-time setup on the laptop

1. Install AWS CLI v2 (version 2.32 or later, for `aws login`):
   [installation guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html).
2. Sign in. Which command depends on how you open the AWS console.
   - **Normal console sign-in** (IAM user or root):

     ```bash
     aws login
     ```

   - **Single sign-on through an AWS access portal** (IAM Identity Center, common for
     university accounts): run this once to set it up, then `aws sso login` each day:

     ```bash
     aws configure sso
     ```

   Check it worked:

   ```bash
   aws sts get-caller-identity
   ```

   Never paste access keys into chat or commit them. The Bedrock API key in `.env` is only
   for local development and is not used on AWS.

3. Make a private folder outside the project for files that hold secrets or the account ID.
   Later steps use it:

   ```bash
   mkdir -m 700 ~/jobconnect-deploy
   ```

## Step 1: Push the image

```bash
sh scripts/push_image.sh
```

This creates the ECR repository the first time, builds the image, and prints the image URI,
for example `123456789012.dkr.ecr.us-east-1.amazonaws.com/jobconnect-api:df6719e`. Keep it
for step 3.

## Step 2: Create the IAM roles (once)

Run from the project root. Replace `123456789012` with your account ID (from
`aws sts get-caller-identity`) in the later steps.

**Task execution role.** ECS uses it to pull the image, write logs, and read the two secrets
(step 6):

```bash
aws iam create-role --role-name ecsTaskExecutionRole \
    --assume-role-policy-document file://deploy/ecs-tasks-trust-policy.json
aws iam attach-role-policy --role-name ecsTaskExecutionRole \
    --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
```

If `ecsTaskExecutionRole` already exists in the account, skip creating it and just make sure
the policy is attached.

**Infrastructure role.** Express Mode uses it to create the load balancer, certificate, and
scaling:

```bash
aws iam create-role --role-name ecsInfrastructureRoleForExpressServices \
    --assume-role-policy-document file://deploy/infrastructure-trust-policy.json
aws iam attach-role-policy --role-name ecsInfrastructureRoleForExpressServices \
    --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices
```

**Task role.** Our app uses it to call Bedrock and, from step 7, to read and write resume
files:

```bash
aws iam create-role --role-name jobconnect-task-role \
    --assume-role-policy-document file://deploy/ecs-tasks-trust-policy.json
aws iam put-role-policy --role-name jobconnect-task-role \
    --policy-name bedrock-nova-embeddings \
    --policy-document file://deploy/bedrock-invoke-policy.json
```

The AI resume reader needs one more policy (`bedrock-claude-resume-parser`); see
`docs/BEDROCK_INTEGRATION.md`.

The two policies for secrets and resume files are added in steps 6 and 7.

## Step 2b: Network (only if the account has no default VPC)

Check:

```bash
aws ec2 describe-vpcs --region us-east-1 --filters Name=isDefault,Values=true
```

If `Vpcs` is empty (as in the MSU account), create a small network used only by
JobConnect: a VPC tagged `jobconnect` with two public subnets (us-east-1a and us-east-1b) and
an internet gateway, all free.

```bash
sh deploy/create_network.sh
```

It prints two subnet IDs. Add them to the step 3 command as
`--network-configuration '{"subnets":["subnet-...","subnet-..."]}'`. With a default VPC,
leave that flag out. Step 5 uses the same two subnets for the database.

## Step 3: Create the service

This first version runs on its own SQLite file and without sign-in. Step 10 switches it to
the full setup. Fill in the image URI from step 1 and your account ID:

```bash
aws ecs create-express-gateway-service \
    --region us-east-1 \
    --service-name jobconnect-api \
    --execution-role-arn arn:aws:iam::123456789012:role/ecsTaskExecutionRole \
    --infrastructure-role-arn arn:aws:iam::123456789012:role/ecsInfrastructureRoleForExpressServices \
    --task-role-arn arn:aws:iam::123456789012:role/jobconnect-task-role \
    --primary-container '{"image":"<IMAGE_URI>","containerPort":8000,"environment":[{"name":"BEDROCK_REGION","value":"us-east-1"},{"name":"CORS_ALLOW_ORIGINS","value":"*"}]}' \
    --cpu 512 \
    --memory 1024 \
    --health-check-path "/health" \
    --scaling-target '{"minTaskCount":1,"maxTaskCount":2}' \
    --monitor-resources
```

What the less obvious flags are for:
- `containerPort 8000` and `/health` are needed. Express Mode defaults to port 80 and a
  different health check path.
- `maxTaskCount 2` caps cost. The default allows up to 20 tasks.
- `--cpu 512 --memory 1024` means 0.5 vCPU and 1 GB. The app uses about 190 MB. The CLI
  reference counts CPU in units (1024 = 1 vCPU) and memory in MiB. Without these flags you
  get 0.25 vCPU and 512 MiB, which also fits but leaves little headroom.
- `CORS_ALLOW_ORIGINS` is `*` only until the website exists. Step 10 sets it to the website
  address.

Creating the service returns right away. AWS then sets up the load balancer and starts the
app, which took about 7 minutes the first time. The address can answer `503` for a minute
or two after ECS reports "deployment completed", while routing switches over.

If the command fails:
- **Assume-role error right after step 2:** wait a minute (new roles take time to spread)
  and run it again.
- **AccessDenied mentioning `iam:PassRole`:** your user needs permission to pass the three
  roles to ECS. Ask the account administrator to allow `iam:PassRole` on those roles, as in
  the [infrastructure role page](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/infrastructure_IAM_role.html).

When it finishes it shows the service ARN and URL. To see them again later:

```bash
aws ecs describe-express-gateway-service --region us-east-1 --service-arn <SERVICE_ARN>
```

Note two values from that output for step 10: the log group under
`awsLogsConfiguration` (in the MSU account `/aws/ecs/default/jobconnect-api-XXXX`) and the
address under `ingressPaths` > `endpoint`.

The same service can be created in the ECS console instead (choose Express mode). Use the
same image, roles, port 8000, and health check path `/health`.

## Step 4: Check it works

Set `URL` to your service address. It is a generated name, not the service name:

```bash
URL=https://YOUR-API-ADDRESS
```

```bash
curl $URL/health
```

```bash
curl $URL/status
```

`/status` should show `"jobs_active": 35`, `"jobs_without_vectors": 0`, and
`"occupation_catalog_loaded": true`.

If `jobs_without_vectors` is 35, the task could not reach Bedrock when it started. To fix it:
1. Check the task role (step 2) and the startup lines in the logs (below).
2. Restart the task, because vectors are computed only at startup. A start that skips the
   sync still computes missing vectors. In the ECS console, open the service and force a new
   deployment. `/health` stays green either way, so it does not show this problem.

```bash
curl -F "file=@data/fixtures/sample_resume_nurse.txt" \
     $URL/recommendations
```

The matches should have a `semantic_similarity` number, not `null`, and `warnings` should be
empty.

## Step 5: Database (RDS PostgreSQL)

The database: PostgreSQL 17.11, `db.t4g.micro`, 20 GB gp3, single-AZ, encrypted, not publicly
accessible, deletion protection on, 7-day backups, Performance Insights off. Identifier
`jobconnect-db`, database `jobconnect`, master user `jobconnect_admin`.

It accepts connections on port 5432 only from the API tasks. Find the security group that
Express Mode created for them (named `default-jobconnect-api-<vpc>`) and its VPC:

```bash
aws ec2 describe-security-groups --region us-east-1 \
    --filters "Name=group-name,Values=default-jobconnect-api-*" \
    --query "SecurityGroups[].[GroupId,VpcId]" --output text
```

Create the database security group and allow only that group in:

```bash
aws ec2 create-security-group --region us-east-1 --group-name jobconnect-db \
    --description "JobConnect database" --vpc-id <VPC_ID> \
    --tag-specifications 'ResourceType=security-group,Tags=[{Key=Project,Value=jobconnect}]'
aws ec2 authorize-security-group-ingress --region us-east-1 --group-id <DB_SG_ID> \
    --protocol tcp --port 5432 --source-group <API_SG_ID>
```

Create the subnet group from the two subnets of step 2b. They are public subnets, but the
database gets no public address:

```bash
aws rds create-db-subnet-group --region us-east-1 \
    --db-subnet-group-name jobconnect-db-subnets \
    --db-subnet-group-description "JobConnect database" \
    --subnet-ids <SUBNET_A> <SUBNET_B> \
    --tags Key=Project,Value=jobconnect
```

Generate the master password into a private file, so it never appears on the command line or
the screen. It uses only letters, digits, `-` and `_`, which are safe in the database URL:

```bash
cd ~/jobconnect-deploy
umask 077
python3 -c 'import json, secrets
print(json.dumps({"MasterUserPassword": secrets.token_urlsafe(24)}))' > db-password.json
```

Create the database (about 10 minutes):

```bash
aws rds create-db-instance --region us-east-1 \
    --cli-input-json file://db-password.json \
    --db-instance-identifier jobconnect-db \
    --engine postgres --engine-version 17.11 \
    --db-instance-class db.t4g.micro \
    --allocated-storage 20 --storage-type gp3 \
    --no-multi-az --storage-encrypted --no-publicly-accessible \
    --deletion-protection --backup-retention-period 7 \
    --no-enable-performance-insights \
    --db-name jobconnect --master-username jobconnect_admin \
    --db-subnet-group-name jobconnect-db-subnets \
    --vpc-security-group-ids <DB_SG_ID> \
    --tags Key=Project,Value=jobconnect
aws rds wait db-instance-available --region us-east-1 --db-instance-identifier jobconnect-db
```

The app connects with this URL (step 6 stores it as a secret):

```
postgresql+psycopg://jobconnect_admin:<password>@<endpoint>:5432/jobconnect?sslmode=require
```

`psycopg` comes with the `[aws]` extra, which the image installs. The engine checks each
connection before use (`pool_pre_ping`), so a database restart does not fail the next
request.

## Step 6: Secrets (SSM Parameter Store)

Two SecureString parameters, encrypted with the AWS-managed key (free tier):
- `/jobconnect/database-url`: the URL from step 5, password included.
- `/jobconnect/session-secret`: a random key that signs sign-in sessions.

Values go in through a private file with `--cli-input-json`, never on the command line. Build
the database URL from the password file and the endpoint:

```bash
cd ~/jobconnect-deploy
umask 077
ENDPOINT=$(aws rds describe-db-instances --region us-east-1 \
    --db-instance-identifier jobconnect-db \
    --query "DBInstances[0].Endpoint.Address" --output text)
python3 - "$ENDPOINT" > database-url.json <<'EOF'
import json, sys
pw = json.load(open("db-password.json"))["MasterUserPassword"]
url = f"postgresql+psycopg://jobconnect_admin:{pw}@{sys.argv[1]}:5432/jobconnect?sslmode=require"
print(json.dumps({"Name": "/jobconnect/database-url", "Type": "SecureString", "Value": url,
                  "Tags": [{"Key": "Project", "Value": "jobconnect"}]}))
EOF
aws ssm put-parameter --region us-east-1 --cli-input-json file://database-url.json
```

```bash
python3 - > session-secret.json <<'EOF'
import json, secrets
print(json.dumps({"Name": "/jobconnect/session-secret", "Type": "SecureString",
                  "Value": secrets.token_urlsafe(48),
                  "Tags": [{"Key": "Project", "Value": "jobconnect"}]}))
EOF
aws ssm put-parameter --region us-east-1 --cli-input-json file://session-secret.json
rm db-password.json database-url.json session-secret.json
```

The values can be read back later with
`aws ssm get-parameter --with-decryption --name <NAME>`, so the files are not needed.

Let the execution role read them. The policy file has an `ACCOUNT_ID` placeholder; fill it
in a copy, not in the checked-in file:

```bash
sed "s/ACCOUNT_ID/123456789012/" deploy/app-secrets-policy.json \
    > ~/jobconnect-deploy/app-secrets-policy.json
aws iam put-role-policy --role-name ecsTaskExecutionRole \
    --policy-name jobconnect-app-secrets \
    --policy-document file://$HOME/jobconnect-deploy/app-secrets-policy.json
```

It allows `ssm:GetParameters` on `parameter/jobconnect/*` only.

## Step 7: Resume bucket (S3)

The bucket `jobconnect-resumes-<ACCOUNT_ID>`: all public access blocked, default encryption
SSE-KMS with the AWS-managed key and a bucket key, object ownership enforced. Versioning is
never turned on, so a deleted resume is really deleted.

```bash
BUCKET=jobconnect-resumes-123456789012
aws s3api create-bucket --region us-east-1 --bucket $BUCKET
aws s3api put-public-access-block --bucket $BUCKET \
    --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-encryption --bucket $BUCKET --server-side-encryption-configuration \
    '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"aws:kms"},
      "BucketKeyEnabled":true}]}'
aws s3api put-bucket-ownership-controls --bucket $BUCKET \
    --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-tagging --bucket $BUCKET \
    --tagging 'TagSet=[{Key=Project,Value=jobconnect}]'
```

Let the task role use it. The policy allows put, get, and delete on `resumes/*` and listing
only under that prefix. Fill the `RESUME_BUCKET` placeholder in a copy:

```bash
sed "s/RESUME_BUCKET/$BUCKET/" deploy/resume-files-policy.json \
    > ~/jobconnect-deploy/resume-files-policy.json
aws iam put-role-policy --role-name jobconnect-task-role \
    --policy-name jobconnect-resume-files \
    --policy-document file://$HOME/jobconnect-deploy/resume-files-policy.json
```

## Step 8: Website (Amplify Hosting)

The website is the `frontend/` folder, uploaded as a zip file. There is no Git connection, so
nothing deploys by itself.

Create the app and branch (once):

```bash
aws amplify create-app --region us-east-1 --name jobconnect --tags Project=jobconnect
aws amplify create-branch --region us-east-1 --app-id <APP_ID> --branch-name jobconnect
```

The site address is `https://jobconnect.<defaultDomain>`, with `defaultDomain` from the
`create-app` output. In the MSU account it is
https://jobconnect.YOUR-AMPLIFY-APP-ID.amplifyapp.com.

Before each upload, check two files:
- `frontend/config.js` uses the AWS API address automatically when the page is not on
  localhost. It must hold the step 3 address and the Google client ID (step 9).
- `frontend/index.html` has a Content-Security-Policy. Its `connect-src` must include the API
  address, or the browser blocks every API call.

Zip only the site files, with `index.html` at the top of the zip (not `tests/`, `serve.py`,
`README.md`, or `package.json`):

```bash
cd frontend
rm -f /tmp/jobconnect-site.zip
zip -r /tmp/jobconnect-site.zip index.html config.js styles.css logo.svg js samples
cd ..
```

Upload and publish it:

```bash
aws amplify create-deployment --region us-east-1 --app-id <APP_ID> --branch-name jobconnect
```

This returns a `jobId` and a `zipUploadUrl`. Upload the zip to that URL (keep the quotes),
then start the deployment:

```bash
curl -T /tmp/jobconnect-site.zip "<zipUploadUrl>"
aws amplify start-deployment --region us-east-1 --app-id <APP_ID> \
    --branch-name jobconnect --job-id <JOB_ID>
aws amplify get-job --region us-east-1 --app-id <APP_ID> \
    --branch-name jobconnect --job-id <JOB_ID>
```

`get-job` shows `SUCCEED` when the new version is live, usually within a minute.

## Step 9: Google sign-in

In Google Cloud Console, open the project's OAuth client ("Web application") under
**APIs & Services > Credentials** and add the website address to **Authorized JavaScript
origins** (no trailing slash). The client ID ends in `.apps.googleusercontent.com` and is not
a secret; it goes in `frontend/config.js` and in `GOOGLE_CLIENT_ID` (step 10). Never put the
client secret anywhere in this project.

Any new site address (for example a custom domain later) must be added both here and to
`CORS_ALLOW_ORIGINS`.

## Step 10: Switch the service to the full setup

Write the whole primary container to `~/jobconnect-deploy/primary-container.json`. It holds
the account ID, so keep it out of the project folder and out of Git:

```json
{
  "image": "123456789012.dkr.ecr.us-east-1.amazonaws.com/jobconnect-api:df6719e",
  "containerPort": 8000,
  "awsLogsConfiguration": {
    "logGroup": "/aws/ecs/default/jobconnect-api-XXXX",
    "logStreamPrefix": "ecs"
  },
  "environment": [
    {"name": "ACCOUNTS_ENABLED", "value": "true"},
    {"name": "AWS_REGION", "value": "us-east-1"},
    {"name": "BEDROCK_REGION", "value": "us-east-1"},
    {"name": "CORS_ALLOW_ORIGINS", "value": "https://jobconnect.YOUR-AMPLIFY-APP-ID.amplifyapp.com"},
    {"name": "GOOGLE_CLIENT_ID", "value": "<client id>.apps.googleusercontent.com"},
    {"name": "JOB_SOURCE", "value": "mdes"},
    {"name": "MDES_STORE_PATH", "value": "var/mdes/collected.jsonl"},
    {"name": "MDES_STORE_S3_URI",
     "value": "s3://jobconnect-resumes-123456789012/job-data/mdes/collected.jsonl"},
    {"name": "RESUME_PARSER_TYPE", "value": "bedrock_llm"},
    {"name": "RESUME_STORAGE", "value": "s3"},
    {"name": "RESUME_S3_BUCKET", "value": "jobconnect-resumes-123456789012"}
  ],
  "secrets": [
    {"name": "DATABASE_URL",
     "valueFrom": "arn:aws:ssm:us-east-1:123456789012:parameter/jobconnect/database-url"},
    {"name": "SESSION_SECRET",
     "valueFrom": "arn:aws:ssm:us-east-1:123456789012:parameter/jobconnect/session-secret"}
  ]
}
```

Notes:
- Use the log group from step 3; the suffix differs per service.
- `secrets` hold parameter ARNs, not values. ECS reads the values at task start with the
  execution role (step 6).
- `RESUME_PARSER_TYPE=bedrock_llm` turns on the AI reader. On AWS it currently falls back to
  the standard reader (see "Not set up yet"). Use `rule_based` to switch it off.

Save the current settings first, so you can roll back, then update:

```bash
cd ~/jobconnect-deploy
aws ecs describe-express-gateway-service --region us-east-1 --service-arn <SERVICE_ARN> \
    > service-before-$(date +%Y%m%d-%H%M).json
aws ecs update-express-gateway-service --region us-east-1 --service-arn <SERVICE_ARN> \
    --primary-container file://primary-container.json
```

The primary container is replaced as a whole. Always include every variable and both
secrets, not only the one that changed; anything left out is removed from the service.

On the first start against the empty database, the app creates the tables, loads the jobs,
and computes their vectors. Then check:
- `curl $URL/status` shows the same numbers as in step 4.
- On the website, sign in with Google, upload a fictional resume, and save it. The logs
  should show no errors, and the file should appear under `resumes/` in the bucket.

## Step 11: Budget alert

Set up on 2026-11-16 as **jobconnect-monthly**: a monthly cost budget of $80, with email
alerts at 85% and 100% of actual spending and at 100% of forecast spending, sent to the
project lead. To make one: **Billing and Cost Management > Budgets > Create budget**, and use
the "Monthly cost budget" template.

It started at $50 and was raised to $80 the same day, since the expected cost with the
database is about $60-70 a month. An alert now means spending above the plan.

## Step 12: Daily MDES refresh

Set up on 2026-11-17. A separate Fargate task collects the newest postings from the MDES job
search once a day and loads them into the database (see `docs/MDES_JOBS.md`). It uses the
API image with a different command, `python scripts/refresh_mdes.py`.

| Piece | Name |
|-------|------|
| Task definition | `jobconnect-mdes-refresh` (template `deploy/mdes-refresh-task.json`) |
| Schedule (EventBridge Scheduler) | `jobconnect-mdes-daily`, 3:00 AM Chicago time, up to 3 start retries |
| Scheduler role | `jobconnect-scheduler-role` (`deploy/scheduler-*.json`) |
| Task role policy | `jobconnect-job-data` on `jobconnect-task-role` (`deploy/job-data-policy.json`) |
| Collected file | `s3://jobconnect-resumes-<ACCOUNT_ID>/job-data/mdes/collected.jsonl` |
| Logs | `/aws/ecs/jobconnect-mdes-refresh`, kept 30 days |

How a run works:
1. Download the collected file from S3 into `var/mdes/` (inside the container).
2. Collect postings from the last 3 days that are not in the file yet, and drop postings
   older than 45 days.
3. Upload the file back to S3 if it changed, even if the collector stopped early.
4. Load the file into the database, retire the synthetic sample jobs, and compute Nova
   vectors for new jobs.

The task's role can read and write only `job-data/mdes/` in the bucket (plus a listing of
that prefix, so a missing file reads as "not found" rather than "access denied"). It runs in
the API's subnets and security group, so it can reach the database.

Create it (replace `ACCOUNT_ID` in the templates first; keep the filled copies out of Git):

```bash
aws iam put-role-policy --role-name jobconnect-task-role \
    --policy-name jobconnect-job-data --policy-document file://job-data-policy.json
aws logs create-log-group --region us-east-1 --log-group-name /aws/ecs/jobconnect-mdes-refresh
aws logs put-retention-policy --region us-east-1 \
    --log-group-name /aws/ecs/jobconnect-mdes-refresh --retention-in-days 30
aws iam create-role --role-name jobconnect-scheduler-role \
    --assume-role-policy-document file://scheduler-trust-policy.json
aws iam put-role-policy --role-name jobconnect-scheduler-role \
    --policy-name jobconnect-run-refresh-task --policy-document file://scheduler-run-task-policy.json
# IMAGE_URI = the image from step 1
aws ecs register-task-definition --region us-east-1 --cli-input-json file://mdes-refresh-task.json
```

The first full collection (30 days, about 2,000 to 3,000 jobs) takes hours, so it was run on
the laptop and the file uploaded once:

```bash
aws s3 cp data/mdes/collected.jsonl \
    s3://jobconnect-resumes-ACCOUNT_ID/job-data/mdes/collected.jsonl
```

Run the task by hand (for a test, or to refresh now):

```bash
aws ecs run-task --region us-east-1 --cluster default --launch-type FARGATE \
    --task-definition jobconnect-mdes-refresh \
    --network-configuration 'awsvpcConfiguration={subnets=[<SUBNET_1>,<SUBNET_2>],securityGroups=[<API_TASK_SG>],assignPublicIp=ENABLED}'
```

Turn the schedule on or off. `update-schedule` replaces the whole schedule, so pass the
target again (the same network settings as above):

```bash
aws scheduler get-schedule --region us-east-1 --name jobconnect-mdes-daily \
    --query Target > schedule-target.json
aws scheduler update-schedule --region us-east-1 --name jobconnect-mdes-daily \
    --schedule-expression 'cron(0 3 * * ? *)' \
    --schedule-expression-timezone America/Chicago \
    --flexible-time-window Mode=OFF --state ENABLED \
    --target file://schedule-target.json
```

After a code change to the collector, push a new image and register a new task definition
revision with it. The schedule names the task family without a revision, so it uses the
newest one.

The scheduler role needs three permissions (`deploy/scheduler-run-task-policy.json`):
- `ecs:RunTask` on the task family both with and without a revision. The schedule names the
  family alone, which a `:*` resource does not match.
- `ecs:TagResource` on tasks it starts, because the schedule tags each task
  (`Project=jobconnect`).
- `iam:PassRole` on the task's two roles.

The first scheduled run (2026-11-18, 3:00 AM) failed to start because the first two were
missing. The schedule had no retries and no dead-letter queue, so the run was dropped and
the error text was not kept. Only the Scheduler metrics in CloudWatch (`TargetErrorCount`,
`InvocationDroppedCount`) showed it. To check a schedule change, create a one-time
schedule with the same target a few minutes ahead, `at(YYYY-MM-DDTHH:MM:00)` with
`--action-after-completion DELETE`, and see that a task starts.

Check that a daily run worked: the log group should have a new stream for each day, and
`curl $URL/status` shows the new `data_as_of` time after a run that loaded jobs.

The API service uses `JOB_SOURCE=mdes` too (step 10), so a restart loads the same file from
S3 instead of the sample jobs.

---

## Updating after code changes

1. Run the tests, then commit.
2. **If the change adds a column to an existing table, change the database first.** Tables
   are created at startup with `create_all`, which adds missing tables but never adds
   columns to existing ones. Without a manual `ALTER TABLE` (or a migration tool such as
   Alembic), the new code fails against the old table. The database accepts connections only
   from the API tasks' security group, so plan how to run it before the first such change.
   New tables need nothing.
3. Push a new image:

   ```bash
   sh scripts/push_image.sh
   ```

4. Save the current settings, put the new image URI in `primary-container.json`, and update
   the service (the commands in step 10). Keep every variable and secret in the file.
5. To roll back, put the previous image (from the saved `service-before-*.json`) back in
   `primary-container.json` and run the update again.
6. Website changes: zip and deploy again as in step 8.

## Logs and errors

- Container output is in CloudWatch Logs, log group `/aws/ecs/default/jobconnect-api-XXXX`
  (stream prefix `ecs`). ECS console > the service > Logs shows it too.
- Request log lines look like
  `INFO jobconnect.api recommend status=ok ... jobs_searched=35 matches=5`. They never
  contain resume text, filenames, or parsed profiles.
- A Bedrock problem appears as `WARNING jobconnect.matching profile_embedding_failed`. Users
  still get results, ranked on skills and requirements, with a warning.
- Startup prints the job sync result (or `Skipped: ... within the 6h interval`) and any
  startup warnings.
- If a task stops right after starting, check that the execution role can read both
  parameters (step 6) and that the database is available.

## Shutting it down

**Every command in this section is irreversible.** Deleted data cannot be recovered except
from the final database snapshot.

Delete the service. This stops the tasks and removes the load balancer, target groups, its
security groups, and scaling policies; you would create it again from step 3. Delete it
before the database security group, which refers to the API's security group.

```bash
aws ecs delete-express-gateway-service --region us-east-1 --service-arn <SERVICE_ARN> \
    --monitor-resources
```

Delete the website:

```bash
aws amplify delete-app --region us-east-1 --app-id <APP_ID>
```

Delete the database. Deletion protection must be turned off first. Keeping a final snapshot
is recommended; it costs a little storage each month until you delete it.

```bash
aws rds modify-db-instance --region us-east-1 --db-instance-identifier jobconnect-db \
    --no-deletion-protection --apply-immediately
aws rds delete-db-instance --region us-east-1 --db-instance-identifier jobconnect-db \
    --final-db-snapshot-identifier jobconnect-db-final
aws rds wait db-instance-deleted --region us-east-1 --db-instance-identifier jobconnect-db
aws rds delete-db-subnet-group --region us-east-1 --db-subnet-group-name jobconnect-db-subnets
aws ec2 delete-security-group --region us-east-1 --group-id <DB_SG_ID>
```

Delete the resume files and the bucket:

```bash
aws s3 rb s3://jobconnect-resumes-123456789012 --force
```

Delete the secrets and the policies that read them:

```bash
aws ssm delete-parameters --region us-east-1 \
    --names /jobconnect/database-url /jobconnect/session-secret
aws iam delete-role-policy --role-name ecsTaskExecutionRole \
    --policy-name jobconnect-app-secrets
aws iam delete-role-policy --role-name jobconnect-task-role \
    --policy-name jobconnect-resume-files
```

Delete the daily MDES refresh (step 12):

```bash
aws scheduler delete-schedule --region us-east-1 --name jobconnect-mdes-daily
aws iam delete-role-policy --role-name jobconnect-scheduler-role \
    --policy-name jobconnect-run-refresh-task
aws iam delete-role --role-name jobconnect-scheduler-role
aws iam delete-role-policy --role-name jobconnect-task-role --policy-name jobconnect-job-data
aws logs delete-log-group --region us-east-1 --log-group-name /aws/ecs/jobconnect-mdes-refresh
```

Delete the budget:

```bash
aws budgets delete-budget --account-id 123456789012 --budget-name jobconnect-monthly
```

The ECR images, IAM roles, and the step 2b network stay and cost little or nothing. Delete
the repository in the ECR console if it is no longer needed. Remove the website address from
the Google OAuth client too.

## Sources

- [Create your first Express Mode service using the AWS CLI](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-getting-started.html)
- [Resources created by Express Mode](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-work.html)
- [create-express-gateway-service reference](https://docs.aws.amazon.com/cli/latest/reference/ecs/create-express-gateway-service.html)
- [delete-express-gateway-service reference](https://docs.aws.amazon.com/cli/latest/reference/ecs/delete-express-gateway-service.html)
- [Amazon ECS infrastructure IAM role](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/infrastructure_IAM_role.html)
- [aws login with console credentials](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html)

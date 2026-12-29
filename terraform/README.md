# Terraform Infrastructure as Code

This directory provisions the runtime environment for **CloudCase Autopilot** on Google Cloud.

## Files

- [versions.tf](versions.tf) — Terraform `>= 1.6.0` and `hashicorp/google ~> 6.0` provider pin.
- [variables.tf](variables.tf) — `project_id`, `region`, `service_name`, `container_image`, `model_fast`, `model_reasoning`.
- [main.tf](main.tf) — Core Google Cloud resources:
  - Enabled APIs (`run`, `aiplatform`, `artifactregistry`, `secretmanager`, `cloudsupport`, `cloudasset`, `monitoring`, `pubsub`, `cloudtasks`, `dlp`, `cloudtrace`, `logging`)
  - Dedicated least-privilege runtime service account (`roles/aiplatform.user`, `roles/cloudsupport.techSupportEditor`, `roles/cloudasset.viewer`, `roles/monitoring.viewer`, `roles/serviceusage.serviceUsageViewer`, `roles/cloudtrace.agent`, `roles/logging.logWriter`, `roles/dlp.user`, `roles/cloudtasks.enqueuer`)
  - Pub/Sub topic (`support-case-alerts`) + subscription (`ack_deadline_seconds = 600`) + Dead Letter Queue (`support-case-alerts-dlq`)
  - Cloud Tasks queue (`support-case-priority-recheck`) for delayed priority re-checks (`updateMask=priority`)
  - Secret Manager containers (`support-agent-gemini-api-key`, `support-agent-session-db-url`) with accessor bindings (values added out-of-band)
  - Artifact Registry Docker repository
  - Cloud Run v2 service (`INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`, `FORCE_TEST_CASE=true`, `SECRET_MANAGER_ENABLED=true`, `ENABLE_CLOUD_DLP=true`)
- [outputs.tf](outputs.tf) — Service URI, runtime service account email, Artifact Registry ID, and secret IDs.
- [terraform.tfvars.example](terraform.tfvars.example) — Placeholder variable template (copy to `terraform.tfvars`, ignored by Git).

## Usage

```bash
cp terraform.tfvars.example terraform.tfvars
# Edit project_id and container_image
terraform init
terraform fmt -check
terraform validate
terraform plan
terraform apply
```

Populate secret values out-of-band so credentials never enter Terraform state:

```bash
printf '%s' "$SESSION_DB_URL" | gcloud secrets versions add support-agent-session-db-url --data-file=-
```

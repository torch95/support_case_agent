# Required APIs for ADK runtime, Cloud Support v2, Pub/Sub, Cloud Tasks, DLP, and observability
locals {
  services = toset([
    "run.googleapis.com",
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudsupport.googleapis.com",
    "cloudasset.googleapis.com",
    "monitoring.googleapis.com",
    "pubsub.googleapis.com",
    "cloudtasks.googleapis.com",
    "dlp.googleapis.com",
    "cloudtrace.googleapis.com",
    "logging.googleapis.com",
  ])
}

resource "google_project_service" "enabled" {
  for_each           = local.services
  service            = each.value
  disable_on_destroy = false
}

# Least-privilege runtime service account (no JSON keys; use Workload Identity / ADC)
resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "CloudCase Autopilot ADK Agent Runtime"
}

resource "google_project_iam_member" "runtime_roles" {
  for_each = toset([
    "roles/aiplatform.user",
    "roles/cloudsupport.techSupportEditor",
    "roles/cloudasset.viewer",
    "roles/monitoring.viewer",
    "roles/serviceusage.serviceUsageViewer",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/dlp.user",
    "roles/cloudtasks.enqueuer",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# Pub/Sub alert ingestion topic with Dead Letter Queue (DLQ)
resource "google_pubsub_topic" "alerts_dlq" {
  name       = "support-case-alerts-dlq"
  depends_on = [google_project_service.enabled]
}

resource "google_pubsub_topic" "alerts" {
  name       = "support-case-alerts"
  depends_on = [google_project_service.enabled]
}

resource "google_pubsub_subscription" "alerts_push" {
  name                 = "support-case-alerts-sub"
  topic                = google_pubsub_topic.alerts.id
  ack_deadline_seconds = 600

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.alerts_dlq.id
    max_delivery_attempts = 5
  }
}

# Cloud Tasks queue for delayed priority re-checks (P2->P1 escalation / P1->P2 downgrade)
resource "google_cloud_tasks_queue" "priority_recheck" {
  name     = "support-case-priority-recheck"
  location = var.region

  rate_limits {
    max_dispatches_per_second = 5
  }

  retry_config {
    max_attempts = 1
  }

  depends_on = [google_project_service.enabled]
}

# Secret Manager containers (secret values are populated out-of-band, never in IaC state)
resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = "support-agent-gemini-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_iam_member" "gemini_api_key_accessor" {
  secret_id = google_secret_manager_secret.gemini_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_secret_manager_secret" "session_db_url" {
  secret_id = "support-agent-session-db-url"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_iam_member" "session_db_url_accessor" {
  secret_id = google_secret_manager_secret.session_db_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_artifact_registry_repository" "agent_repo" {
  location      = var.region
  repository_id = var.service_name
  format        = "DOCKER"
  description   = "Container images for CloudCase Autopilot ADK Agent."

  depends_on = [google_project_service.enabled]
}

resource "google_cloud_run_v2_service" "agent" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = google_service_account.agent_runtime.email
    timeout         = "900s"

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "SECRET_MANAGER_ENABLED"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = "true"
      }
      env {
        name  = "FORCE_TEST_CASE"
        value = "true"
      }
      env {
        name  = "MODEL_FAST"
        value = var.model_fast
      }
      env {
        name  = "MODEL_REASONING"
        value = var.model_reasoning
      }
      env {
        name  = "OTEL_SERVICE_NAME"
        value = var.service_name
      }
      env {
        name = "SESSION_DB_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_db_url.secret_id
            version = "latest"
          }
        }
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled,
    google_secret_manager_secret_iam_member.session_db_url_accessor,
  ]
}

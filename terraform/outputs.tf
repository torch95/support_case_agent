output "cloud_run_service_url" {
  description = "HTTPS endpoint for the deployed Cloud Run agent service."
  value       = google_cloud_run_v2_service.agent.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege service account used by the agent container."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry Docker repository ID."
  value       = google_artifact_registry_repository.agent_repo.id
}

output "secret_ids" {
  description = "Secret Manager secret IDs wired to the runtime."
  value = [
    google_secret_manager_secret.gemini_api_key.secret_id,
    google_secret_manager_secret.session_db_url.secret_id,
  ]
}

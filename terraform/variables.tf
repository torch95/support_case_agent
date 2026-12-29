variable "project_id" {
  description = "Target Google Cloud project ID for deploying CloudCase Autopilot."
  type        = string
}

variable "region" {
  description = "Primary deployment region (for example us-central1)."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service name for the ADK agent runtime."
  type        = string
  default     = "gcp-support-case-agent"
}

variable "container_image" {
  description = "Full Artifact Registry image URI for the built agent container."
  type        = string
}

variable "model_fast" {
  description = "Fast Gemini model used for triage, diagnostics, and policy review."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "model_reasoning" {
  description = "Reasoning Gemini model used for coordination and remediation planning."
  type        = string
  default     = "gemini-2.5-pro"
}

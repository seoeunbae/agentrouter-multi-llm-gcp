variable "project_id" {
  description = "The GCP project ID"
  type        = string
}

variable "region" {
  description = "The region to deploy resources to"
  type        = string
  default     = "asia-southeast1"
}

variable "model_armor_location" {
  description = "The location for Google Cloud Model Armor and SDP templates (co-located with GKE/LLM region)"
  type        = string
  default     = "asia-southeast1"
}

variable "model_armor_malicious_uri_filter" {
  description = "Enable the Model Armor Malicious URI filter. Not supported in every region (e.g. asia-southeast1 rejects it); set true only for a model_armor_location that supports it, such as us-central1."
  type        = bool
  default     = false
}

variable "deletion_protection" {
  description = "Enable deletion protection for GKE cluster and Cloud SQL instance (set true for production)"
  type        = bool
  default     = false
}

variable "phoenix_db_password" {
  description = "Optional password for the Arize Phoenix Cloud SQL user. When empty, a random password is generated."
  type        = string
  default     = ""
  sensitive   = true
}

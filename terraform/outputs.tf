output "ksa_name" {
  value       = "envoy-ai-ksa"
  description = "Gateway Kubernetes Service Account Name"
}

output "gsa_email" {
  value       = google_service_account.gateway_sa.email
  description = "Backward-compatible alias for Gateway Google Service Account Email"
}

output "gateway_gsa_email" {
  value       = google_service_account.gateway_sa.email
  description = "Google Service Account Email for Envoy AI Gateway (Vertex AI)"
}

output "model_armor_gsa_email" {
  value       = google_service_account.model_armor_sa.email
  description = "Google Service Account Email for Model Armor ExtProc"
}

output "vllm_gsa_email" {
  value       = google_service_account.vllm_sa.email
  description = "Google Service Account Email for vLLM Model Server (read-only GCS)"
}

output "loader_gsa_email" {
  value       = google_service_account.loader_sa.email
  description = "Google Service Account Email for Hugging Face Model Weight Loader"
}

output "phoenix_gsa_email" {
  value       = google_service_account.phoenix_sa.email
  description = "Google Service Account Email for Arize Phoenix (Cloud SQL client)"
}

output "benchmark_gsa_email" {
  value       = google_service_account.benchmark_sa.email
  description = "Google Service Account Email for E2E Benchmark Job (OIDC ID token only)"
}

output "gcs_bucket_name" {
  value       = google_storage_bucket.model_weights.name
  description = "GCS Bucket Name for Model Weights"
}

output "sql_connection_name" {
  value       = google_sql_database_instance.main.connection_name
  description = "Cloud SQL Instance Connection Name"
}

output "phoenix_db_password" {
  value       = local.phoenix_db_password
  description = "Generated or supplied Cloud SQL password for Arize Phoenix"
  sensitive   = true
}

output "project_id" {
  value       = var.project_id
  description = "GCP Project ID"
}

output "region" {
  value       = var.region
  description = "GCP Region"
}

output "model_armor_location" {
  value       = var.model_armor_location
  description = "Google Cloud Model Armor Regional Endpoint Location"
}

output "model_armor_template_id" {
  value       = local.model_armor_template_id
  description = "Google Cloud Model Armor Guardrail Template ID"
}

output "sdp_inspect_template_name" {
  value       = google_data_loss_prevention_inspect_template.ai_guardrail_inspect.id
  description = "Cloud DLP (Sensitive Data Protection) Inspect Template Resource Name"
}

output "sdp_deidentify_template_name" {
  value       = google_data_loss_prevention_deidentify_template.ai_guardrail_deid.id
  description = "Cloud DLP (Sensitive Data Protection) De-identify Template Resource Name"
}

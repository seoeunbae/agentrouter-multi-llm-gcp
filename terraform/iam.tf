# ============================================================================
# Least-Privilege Workload Service Accounts & GKE Workload Identity Bindings
# ============================================================================

# 1. Envoy AI Gateway SA (Vertex AI inference only)
resource "google_service_account" "gateway_sa" {
  account_id   = "envoy-ai-gateway-sa"
  display_name = "Envoy AI Gateway Vertex AI SA"
}

resource "google_project_iam_member" "gateway_vertex_ai_user" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.gateway_sa.email}"
}

resource "google_service_account_iam_binding" "gateway_wi" {
  service_account_id = google_service_account.gateway_sa.name
  role               = "roles/iam.workloadIdentityUser"

  members = [
    "serviceAccount:${var.project_id}.svc.id.goog[default/envoy-ai-ksa]",
    "serviceAccount:${var.project_id}.svc.id.goog[envoy-gateway-system/envoy-ai-ksa]",
    "serviceAccount:${var.project_id}.svc.id.goog[routing/envoy-ai-ksa]",
  ]
}

# 2. vLLM Serving SA (Read-only access to model weights bucket)
resource "google_service_account" "vllm_sa" {
  account_id   = "envoy-ai-vllm-sa"
  display_name = "vLLM Model Server Read-Only SA"
}

resource "google_storage_bucket_iam_member" "vllm_gcs_viewer" {
  bucket = google_storage_bucket.model_weights.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.vllm_sa.email}"
}

resource "google_service_account_iam_binding" "vllm_wi" {
  service_account_id = google_service_account.vllm_sa.name
  role               = "roles/iam.workloadIdentityUser"

  members = [
    "serviceAccount:${var.project_id}.svc.id.goog[vllm/vllm-server-ksa]",
  ]
}

# 3. Hugging Face Weight Loader SA (Write access scoped to model weights bucket)
resource "google_service_account" "loader_sa" {
  account_id   = "envoy-ai-loader-sa"
  display_name = "Hugging Face Model Weight Loader SA"
}

resource "google_storage_bucket_iam_member" "loader_gcs_admin" {
  bucket = google_storage_bucket.model_weights.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.loader_sa.email}"
}

resource "google_service_account_iam_binding" "loader_wi" {
  service_account_id = google_service_account.loader_sa.name
  role               = "roles/iam.workloadIdentityUser"

  members = [
    "serviceAccount:${var.project_id}.svc.id.goog[vllm/hf-loader-ksa]",
  ]
}

# 4. Arize Phoenix SA (Cloud SQL Client only)
resource "google_service_account" "phoenix_sa" {
  account_id   = "envoy-ai-phoenix-sa"
  display_name = "Arize Phoenix Observability SA"
}

resource "google_project_iam_member" "phoenix_sql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.phoenix_sa.email}"
}

resource "google_service_account_iam_binding" "phoenix_wi" {
  service_account_id = google_service_account.phoenix_sa.name
  role               = "roles/iam.workloadIdentityUser"

  members = [
    "serviceAccount:${var.project_id}.svc.id.goog[phoenix/phoenix-ksa]",
  ]
}

# 5. E2E Benchmark SA (Zero GCP IAM roles; used only for GKE metadata OIDC ID token)
resource "google_service_account" "benchmark_sa" {
  account_id   = "envoy-ai-benchmark-sa"
  display_name = "E2E Benchmark Workload Identity SA"
}

resource "google_service_account_iam_binding" "benchmark_wi" {
  service_account_id = google_service_account.benchmark_sa.name
  role               = "roles/iam.workloadIdentityUser"

  members = [
    "serviceAccount:${var.project_id}.svc.id.goog[default/e2e-benchmark-sa]",
  ]
}

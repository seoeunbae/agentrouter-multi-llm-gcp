# ============================================================================
# 08. Google Cloud Model Armor & Sensitive Data Protection (Cloud DLP)
# ============================================================================

# 0. Random suffix for Model Armor & SDP templates (decoupled from storage.tf)
resource "random_id" "model_armor_suffix" {
  byte_length = 4
}

# 1. Enable Required Google Cloud APIs (Model Armor & Cloud DLP)
resource "google_project_service" "model_armor_api" {
  project            = var.project_id
  service            = "modelarmor.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "dlp_api" {
  project            = var.project_id
  service            = "dlp.googleapis.com"
  disable_on_destroy = false
}

# 2. Dedicated Least-Privilege SA & Workload Identity Binding for model-armor-extproc
resource "google_service_account" "model_armor_sa" {
  account_id   = "envoy-ai-model-armor-sa"
  display_name = "Model Armor ExtProc Guardrail SA"
}

resource "google_service_account_iam_binding" "model_armor_wi" {
  service_account_id = google_service_account.model_armor_sa.name
  role               = "roles/iam.workloadIdentityUser"

  members = [
    "serviceAccount:${var.project_id}.svc.id.goog[routing/model-armor-ksa]",
  ]
}

resource "google_project_iam_member" "model_armor_user" {
  project = var.project_id
  role    = "roles/modelarmor.user"
  member  = "serviceAccount:${google_service_account.model_armor_sa.email}"

  depends_on = [
    google_project_service.model_armor_api,
    google_service_account.model_armor_sa,
  ]
}

resource "google_project_iam_member" "dlp_user" {
  project = var.project_id
  role    = "roles/dlp.user"
  member  = "serviceAccount:${google_service_account.model_armor_sa.email}"

  depends_on = [
    google_project_service.dlp_api,
    google_service_account.model_armor_sa,
  ]
}

resource "google_project_iam_member" "dlp_inspect_templates_reader" {
  project = var.project_id
  role    = "roles/dlp.inspectTemplatesReader"
  member  = "serviceAccount:${google_service_account.model_armor_sa.email}"

  depends_on = [
    google_project_service.dlp_api,
    google_service_account.model_armor_sa,
  ]
}

resource "google_project_iam_member" "dlp_deid_templates_reader" {
  project = var.project_id
  role    = "roles/dlp.deidentifyTemplatesReader"
  member  = "serviceAccount:${google_service_account.model_armor_sa.email}"

  depends_on = [
    google_project_service.dlp_api,
    google_service_account.model_armor_sa,
  ]
}

# 3. Sensitive Data Protection (Cloud DLP) Inspect Template
#    Detects PII & Secrets (Credit Card, Email, Phone, Korea RRN, GCP Credentials)
resource "google_data_loss_prevention_inspect_template" "ai_guardrail_inspect" {
  parent       = "projects/${var.project_id}/locations/${var.model_armor_location}"
  template_id  = "agentrouter-sdp-inspect-${random_id.model_armor_suffix.hex}"
  display_name = "AgentRouter AI Guardrail SDP Inspect Template"
  description  = "Inspects user prompts and LLM responses for PII and credentials"

  inspect_config {
    min_likelihood = "POSSIBLE"

    info_types {
      name = "EMAIL_ADDRESS"
    }
    info_types {
      name = "PHONE_NUMBER"
    }
    info_types {
      name = "CREDIT_CARD_NUMBER"
    }
    info_types {
      name = "KOREA_RRN"
    }
    info_types {
      name = "GCP_CREDENTIALS"
    }
    info_types {
      name = "JSON_WEB_TOKEN"
    }

    # KOREA_RRN is scored UNLIKELY (below POSSIBLE) unless the full word
    # "주민등록번호" precedes it, so the common shorthand "주민번호 900101-..."
    # slipped through unmasked. Raise checksum-valid RRNs to LIKELY when any
    # RRN keyword appears just before the number. "주문번호" etc. do not match.
    rule_set {
      info_types {
        name = "KOREA_RRN"
      }
      rules {
        hotword_rule {
          hotword_regex {
            pattern = "(?i)(주민\\s*(등록)?\\s*번호|주민|RRN|resident\\s*registration)"
          }
          proximity {
            window_before = 30
          }
          likelihood_adjustment {
            fixed_likelihood = "LIKELY"
          }
        }
      }
    }

    include_quote = true
  }

  depends_on = [google_project_service.dlp_api]
}

# 4. Sensitive Data Protection (Cloud DLP) De-identification Template
#    Replaces detected PII with [INFO_TYPE] before sending to LLM
resource "google_data_loss_prevention_deidentify_template" "ai_guardrail_deid" {
  parent       = "projects/${var.project_id}/locations/${var.model_armor_location}"
  template_id  = "agentrouter-sdp-deid-${random_id.model_armor_suffix.hex}"
  display_name = "AgentRouter AI Guardrail SDP De-identify Template"
  description  = "Masks detected PII/Secrets in prompts and responses with infoType tags"

  deidentify_config {
    info_type_transformations {
      transformations {
        primitive_transformation {
          replace_with_info_type_config = true
        }
      }
    }
  }

  depends_on = [google_project_service.dlp_api]
}

# 5. Google Cloud Model Armor Template (REST API Provisioning for google ~> 5.x compatibility)
#    Configures:
#    - Prompt Injection & Jailbreak Detection (LOW_AND_ABOVE)
#    - Responsible AI (Hate Speech, Harassment, Dangerous, Sexually Explicit)
#    - Malicious URI Detection (only when var.model_armor_malicious_uri_filter = true)
#    - Sensitive Data Protection (Advanced De-identification linked to DLP Templates)
locals {
  model_armor_template_id = "agentrouter-guardrail-${random_id.model_armor_suffix.hex}"
  model_armor_template_payload = jsonencode({
    filterConfig = merge({
      piAndJailbreakFilterSettings = {
        filterEnforcement = "ENABLED"
        confidenceLevel   = "LOW_AND_ABOVE"
      }
      raiSettings = {
        raiFilters = [
          {
            filterType      = "HATE_SPEECH"
            confidenceLevel = "MEDIUM_AND_ABOVE"
          },
          {
            filterType      = "HARASSMENT"
            confidenceLevel = "MEDIUM_AND_ABOVE"
          },
          {
            filterType      = "DANGEROUS"
            confidenceLevel = "MEDIUM_AND_ABOVE"
          },
          {
            filterType      = "SEXUALLY_EXPLICIT"
            confidenceLevel = "MEDIUM_AND_ABOVE"
          }
        ]
      }
      sdpSettings = {
        advancedConfig = {
          inspectTemplate    = google_data_loss_prevention_inspect_template.ai_guardrail_inspect.id
          deidentifyTemplate = google_data_loss_prevention_deidentify_template.ai_guardrail_deid.id
        }
      }
      },
      # Not every region supports the Malicious URI filter (asia-southeast1 rejects
      # the template with "does not support the requested capabilities").
      var.model_armor_malicious_uri_filter ? {
        maliciousUriFilterSettings = {
          filterEnforcement = "ENABLED"
        }
    } : {})
  })
}

resource "null_resource" "model_armor_template" {
  triggers = {
    project_id  = var.project_id
    location    = var.model_armor_location
    template_id = local.model_armor_template_id
    payload     = local.model_armor_template_payload
  }

  provisioner "local-exec" {
    interpreter = ["/bin/bash", "-euo", "pipefail", "-c"]
    command     = <<-EOT
      TOKEN=$(gcloud auth print-access-token)
      API_URL="https://modelarmor.${self.triggers.location}.rep.googleapis.com/v1/projects/${self.triggers.project_id}/locations/${self.triggers.location}/templates"

      # Check if template already exists; if so PATCH, otherwise POST create
      STATUS=$(curl -s -o /dev/null -w "%%{http_code}" \
        -H "Authorization: Bearer $TOKEN" \
        "$API_URL/${self.triggers.template_id}")

      if [ "$STATUS" = "200" ]; then
        curl --fail-with-body -sS -X PATCH \
          -H "Authorization: Bearer $TOKEN" \
          -H "Content-Type: application/json" \
          -d '${self.triggers.payload}' \
          "$API_URL/${self.triggers.template_id}?updateMask=filterConfig"
      else
        curl --fail-with-body -sS -X POST \
          -H "Authorization: Bearer $TOKEN" \
          -H "Content-Type: application/json" \
          -d '${self.triggers.payload}' \
          "$API_URL?templateId=${self.triggers.template_id}"
      fi
    EOT
  }

  provisioner "local-exec" {
    when        = destroy
    interpreter = ["/bin/bash", "-euo", "pipefail", "-c"]
    command     = <<-EOT
      TOKEN=$(gcloud auth print-access-token 2>/dev/null || true)
      if [ -n "$TOKEN" ]; then
        curl -sS -X DELETE \
          -H "Authorization: Bearer $TOKEN" \
          "https://modelarmor.${self.triggers.location}.rep.googleapis.com/v1/projects/${self.triggers.project_id}/locations/${self.triggers.location}/templates/${self.triggers.template_id}" || true
      fi
    EOT
  }

  depends_on = [
    google_project_service.model_armor_api,
    google_data_loss_prevention_inspect_template.ai_guardrail_inspect,
    google_data_loss_prevention_deidentify_template.ai_guardrail_deid,
  ]
}

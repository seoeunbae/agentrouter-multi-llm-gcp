# Quickstart & Deployment

This guide covers prerequisites, one-command automated deployment via `Makefile`, and step-by-step Kubernetes manifest application for the **Agentrouter Multi-LLM GCP** platform.

***

## 1. Prerequisites

* **Google Cloud SDK (`gcloud`)** authenticated with an active GCP project
* **Terraform 1.5+**
* **Kubernetes CLI (`kubectl`)**
* **`jq`**, **`curl`**
* **Hugging Face Access Token**: Must have accepted the model license terms for `google/gemma-2-2b-it` with `Read` permission

***

## 2. One-Command Deployment

```bash
# 1. Export GCP Project ID and Hugging Face token
export GCP_PROJECT="<YOUR_PROJECT_ID>"
export GCP_REGION="asia-southeast1"
export HF_TOKEN="hf_your_token_here"

# 2. Enable required GCP APIs (for new projects)
gcloud services enable compute.googleapis.com container.googleapis.com \
  sqladmin.googleapis.com storage.googleapis.com iam.googleapis.com \
  iamcredentials.googleapis.com aiplatform.googleapis.com \
  identitytoolkit.googleapis.com firebase.googleapis.com \
  monitoring.googleapis.com modelarmor.googleapis.com dlp.googleapis.com \
  --project=$GCP_PROJECT

# 3. Provision infrastructure and deploy manifests end-to-end
make deploy

# 4. Execute 3-way routing benchmark and Model Armor latency benchmark
make benchmark
make benchmark-model-armor

# 5. Clean teardown and stop billing (detaches K8s LoadBalancer before Terraform destroy)
make clean
```

***

## 3. Step-by-Step Manifest Application

Manifests are rendered into an untracked `.build/` directory (tracked files in Git are never modified in place) and applied in dependency order (`00-setup` through `08-model-armor`):

```bash
# 0. Render placeholders into .build/ and create runtime secrets imperatively
make render-manifests
make setup-secrets

# 1. Install CRDs and core controllers
kubectl apply --server-side -f .build/manifests/00-setup/envoy-gateway-crds.yaml
kubectl apply --server-side -f .build/manifests/00-setup/agent-router-crds.yaml
kubectl apply -f .build/manifests/00-setup/envoy-gateway-controller.yaml
kubectl apply -f .build/manifests/00-setup/gie-install.yaml
kubectl apply -f .build/manifests/00-setup/agent-router.yaml
kubectl apply -f .build/manifests/00-setup/envoy-gateway-config.yaml
kubectl apply -f .build/manifests/00-setup/envoy-ai-gateway-ratelimit-svc.yaml
kubectl rollout status deployment/envoy-gateway -n envoy-gateway-system --timeout=180s
kubectl rollout status deployment/ai-gateway-controller -n default --timeout=180s

# 2. Apply gateway and workload manifests sequentially
#    (Optional TLS: create secret/gateway-tls-cert in `routing` and apply `.build/manifests/01-gateway-tls`)
kubectl apply -k .build/manifests/01-gateway
kubectl apply -k .build/manifests/02-security
kubectl apply -k .build/manifests/03-vllm
kubectl apply -k .build/manifests/04-inference-pool
kubectl apply -k .build/manifests/05-routing
kubectl apply -k .build/manifests/06-traffic-policy
kubectl apply -k .build/manifests/07-observability
kubectl apply -k .build/manifests/08-model-armor
```

***

## 4. Makefile Target Reference

| Target                        | Description                                                                                                                                                         |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `make deploy`                 | Runs `terraform apply`, fetches GKE credentials, renders manifests into `.build/`, creates secrets, and deploys `00`–`08`                                           |
| `make deploy-model-armor`     | Provisions only Google Cloud Model Armor & Cloud DLP resources via Terraform and applies `.build/manifests/08-model-armor`                                          |
| `make render-manifests`       | Renders Terraform outputs and env vars into untracked `.build/` (`make update-manifests` is kept as an alias)                                                       |
| `make setup-secrets`          | Creates `hf-token`, `phoenix-db-secret`, `keyissuer-admin-token`, and initial `partner-api-keys` idempotently (Vertex AI uses keyless Workload Identity by default) |
| `make apply-manifests`        | Applies all rendered Kustomize directories (`00-setup` through `08-model-armor`) and creates the Cloud Monitoring dashboard                                         |
| `make benchmark`              | Launches `e2e-benchmark-job` (`benchmark.py`) for 3-arm routing comparison                                                                                          |
| `make benchmark-model-armor`  | Launches `model-armor-benchmark-job` in cluster mode, or runs local simulation when no cluster is reachable                                                         |
| `make test`                   | Runs offline Python unit tests (`pytest -q tests/unit`)                                                                                                             |
| `make sync-docs`              | Synchronizes canonical root docs and diagram assets into GitBook `docs/`                                                                                            |
| `make clean` / `make destroy` | Deletes Kubernetes LoadBalancer services and workloads before running `terraform destroy` and removing `.build/`                                                    |

***

## 5. Next Steps

* **Hands-on Workshop Walkthrough**: Follow the [Customer Workshop Guide](workshop-guide.md) for IAM checks, GPU quota verification, and end-to-end scenario testing.
* **Scenario Verification**: Run through the [Manual Testing Guide](../verification-and-guides/manual-test-guide.md) to validate JWT auth, SA tokens, Partner API keys, Redis quotas, and Prefix Caching.
* **Claude Code Integration**: See the [Claude Code & Vertex AI Compatibility Guide](../verification-and-guides/claude-code-compatibility.md) for `advisor-tool-2026-03-01` header handling.

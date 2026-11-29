# Project Specification: Multi-LLM Serving Architecture with Agentrouter

> **Languages:** [English](PROJECT.md) | [한국어](PROJECT.kr.md)

## 1. Architecture Overview
- **Infrastructure Layer:** GCP Project `<YOUR_PROJECT_ID>` (`asia-southeast1`), GKE Standard cluster with Gateway API and GCS FUSE CSI driver enabled. L4 GPU NodePool (2x `g2-standard-8`, spot=true). Cloud SQL PostgreSQL 16. GCS Bucket for model weights.
- **Model Storage & Serving Layer:** Model weights loaded from Hugging Face into GCS. vLLM `0.29.0` pods with GCS FUSE mounts (`gke-gcsfuse/volumes: "true"`). Memory contention simulated via VRAM limits, Prefix Caching V1 enabled.
- **Routing & Networking Layer:** Envoy AI Gateway ([Agentrouter](https://github.com/theagentrouter/agent-router) `1.1.0`) intercepting external traffic, buffering JSON request bodies to apply L7 routing against the `model` key. Forwarding internal routes to `InferencePool` via `inference.networking.k8s.io/v1`. GIE EPP (`epp:v1.5.0`) acts as an Envoy ext-proc Endpoint Picker to rank InferencePool pods dynamically using Prefix Cache scoring. Egress to Vertex AI using keyless GKE Workload Identity (`BackendSecurityPolicy` `v1beta1`) for Gemini and Anthropic Claude models.
- **Security, IAM & AI Guardrails Layer:** 3-tier unified authentication via Envoy Gateway `SecurityPolicy` (GCIP JWT, Google SA ID Tokens, Partner API Keys with authenticated KeyIssuer), per-workload least-privilege GKE Workload Identity SAs, optional Gateway HTTPS/TLS overlay (`manifests/01-gateway-tls/`), and Google Cloud Model Armor + Cloud DLP (`08-model-armor`) inspecting OpenAI & Anthropic (`/v1/messages`) requests and responses.
- **Traffic Policy & Quotas:** Redis-backed token rate limiting (`BackendTrafficPolicy`) and multi-tenant token quota isolation (`QuotaPolicy`) covering `claude-sonnet-5`, `gemini-2.5-flash`, `gemma-epp`, and partner `gemma-rr` routes.
- **Observability Layer:** [Arize Phoenix](https://github.com/Arize-ai/phoenix) (`version-22.1.0`) backing to Cloud SQL via Auth Proxy sidecar (`2.28.1`) with generated Secret credentials. OTLP trace gathering from API paths. PodMonitoring targeting vLLM `/metrics` for prefix caches.
- **Validation, CI & Docs:** Automated unit test suite (`tests/unit/`), GitHub Actions CI (`ci.yml`) validating Python tests, Kustomize builds, Terraform, Shell scripts, and doc parity, plus in-cluster E2E benchmarks (`benchmark.py`, `benchmark_model_armor.py`).

---

## 2. Feature Inventory
| # | Feature | Description | Milestone |
|---|---------|-------------|-----------|
| 1 | GCP Terraform VPC/GKE | Deploy GKE with Gateway API, Workload Identity, GCS FUSE | M1 (Completed) |
| 2 | GCP Terraform DB/Storage | Deploy Cloud SQL PG 16, GCS Bucket | M1 (Completed) |
| 3 | GCP Terraform NodePool | Deploy 2x L4 Spot NodePool (`g2-standard-8`) | M1 (Completed) |
| 4 | GCP Terraform IAM | Service Accounts + KSA/GSA Workload Identity bindings | M1 (Completed) |
| 5 | Model Weight Loader | Job to pull google/gemma-2-2b-it from HF to GCS bucket | M2 (Completed) |
| 6 | vLLM Workload | Deploy vLLM `0.29.0` pods referencing GCS FUSE mount. Enable Prefix Caching, configure KV bounds | M2 (Completed) |
| 7 | Phoenix Tracing Server | Deploy Arize Phoenix tracing UI with Cloud SQL Auth Proxy Sidecar | M3 (Completed) |
| 8 | K8s GIE & InferencePools | Define InferencePools representing baseline RR vs EPP Ext-proc targets | M3 (Completed) |
| 9 | GIE EPP Router | Deploy `epp:v1.5.0` configured for `prefix-cache-scorer` & `queue-scorer` | M3 (Completed) |
| 10 | Agent Router Hybrid Mesh | Deploy Envoy AI Gateway (Agent Router `1.1.0`), AIGatewayRoute buffering body and routing to backend arms | M3 (Completed) |
| 11 | 3-Tier Multi-Authentication | GCIP JWT, Google SA ID Token, and Partner API Key authentication with header spoofing defense & authenticated KeyIssuer | M3 (Completed) |
| 12 | Redis Traffic & Quota Policy | Rate limiting (`BackendTrafficPolicy`) and per-tenant quota isolation (`QuotaPolicy`) backed by Redis | M3 (Completed) |
| 13 | Google Cloud Model Armor & DLP | Step `08-model-armor` Envoy `ext_proc` guardrail supporting OpenAI & Anthropic APIs (JSON & SSE) with Cloud DLP PII masking | M3 (Completed) |
| 14 | E2E Benchmark & Unit Test Suite | 3-arm routing benchmark, Model Armor latency benchmark, `pytest` unit tests & GitHub Actions CI | E2E (Completed) |
| 15 | Teardown & Render Automation | Out-of-tree `.build/` manifest renderer (`scripts/render_manifests.py`) & Makefile automation | M4 (Completed) |
| 16 | Bilingual Docs & GitBook Site | Single-source EN/KO docs synced to GitBook (`docs/`, `.gitbook.yaml`, `scripts/sync_docs.py`) with CI parity checks | Final (Completed) |

---

## 3. Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Infrastructure (Terraform) | GCP resources (GKE, NodePools, Cloud SQL, GCS, IAM) | none | DONE |
| M2 | Models & Serving (vLLM) | HF weight preloader, GCS FUSE mounting, vLLM pod definitions | M1 | DONE |
| M3 | Routing & Security | GIE, llm-d EPP, Agent Router, Phoenix, 3-tier auth, Redis quotas | M2 | DONE |
| M4 | Automation & Packaging | Numbered Kustomize manifests, Makefile automation, teardown verification | M3 | DONE |
| E2E | Empirical Benchmark | In-cluster 3-way comparative load tests with cache isolation and metrics collection | M3 | DONE |
| Final | Bilingual Docs & Publication | Primary English & Korean documentation, cross-linking, zero-leak verification | M4, E2E | DONE |

---

## 4. Interface Contracts
### 4.1 Terraform ↔ K8s
- KSA Name, GSA Email mapped for Workload Identity
- GCS Bucket Name exported for Manifest mounts
- Cloud SQL Instance Connection Name exported for Auth Proxy

### 4.2 Agent Router ↔ Backend Routes
- Envoy intercepts HTTP requests to `/v1/chat/completions`.
- `model: "gemini-2.5-flash"` routes to Google Cloud Vertex AI Gemini.
- `model: "claude-sonnet-5"` routes to Google Cloud Vertex AI Claude.
- `model: "gemma-rr"` routes to basic K8s Service (L4 round-robin).
- `model: "gemma-epp"` routes to InferencePool via Ext-Proc EPP with prefix scorer.
- `model: "gemma-epp-noprefix"` routes to InferencePool via EPP ignoring prefix scores.

### 4.3 Multi-Tenancy & Security Contracts
- Default Host (`*`): Enforces GCIP JWT or Google SA ID Token signature verification via `agent-router-jwt`. Injects `x-tenant-id`.
- Partner Host (`partner.agent-router.internal`): Enforces API Key verification via `partner-apikey`. Injects `x-tenant-id` and strips `X-API-Key` header.
- Redis Rate Limit / Quota: Ingests `llm_total_token` metadata and evaluates tenant token buckets.

---
hide:
  - navigation
---

# Multi-LLM Serving Architecture with Agentrouter

An enterprise multi-LLM serving platform combining **[Agentrouter (formerly Envoy AI Gateway)](https://github.com/theagentrouter/agent-router)** (`v1.1.0`), **Kubernetes Gateway API Inference Extension (GIE `inference.networking.k8s.io/v1`, `epp:v1.5.0`)**, **vLLM (`v0.29.0`)**, **Google Cloud Model Armor & Cloud DLP**, and **Vertex AI** on **Google Kubernetes Engine (GKE)**.

<div class="grid cards" markdown>

-   :material-rocket-launch:{ .lg .middle } __Quickstart & Deployment__

    ---

    Provision GKE, L4 GPUs, Cloud SQL, GCS, and deploy the full AI gateway stack with `make deploy`.

    [:octicons-arrow-right-24: Quickstart Guide](getting-started/quickstart.md)

-   :material-school:{ .lg .middle } __Customer Workshop Guide__

    ---

    Step-by-step hands-on walkthrough covering IAM, GPU quotas, 3-tier auth, EPP prefix cache, Model Armor, and Phoenix tracing.

    [:octicons-arrow-right-24: Workshop Guide](getting-started/workshop-guide.md)

-   :material-sitemap:{ .lg .middle } __Architecture & Request Flow__

    ---

    Explore Kubernetes Gateway API resource hierarchies and end-to-end sequence diagrams across every persona.

    [:octicons-arrow-right-24: Architecture Diagrams](architecture/gateway-resources.md)

-   :material-check-decagram:{ .lg .middle } __Verification & Operations__

    ---

    Scenario-by-scenario manual test procedures and Claude Code (`advisor-tool-2026-03-01`) Vertex AI compatibility guide.

    [:octicons-arrow-right-24: Manual Testing Guide](operations/manual-test-guide.md)

</div>

---

## 1. Architectural Overview

This platform provides a unified entry point bridging public cloud managed models (**Vertex AI Gemini**, **Anthropic Claude**) and self-hosted models (**vLLM Gemma 2B**).

- **Infrastructure Layer**: GKE Standard cluster, 2x NVIDIA L4 GPU Spot node pools (`g2-standard-8`), Cloud SQL PostgreSQL 16 instance, and Cloud Storage bucket.
- **Model Serving Layer**: Cloud Storage FUSE mounts model weights directly to the container. Powered by vLLM `v0.29.0` with PagedAttention V1 Prefix Caching enabled.
- **Intelligent Routing Layer**: [Agentrouter (formerly Envoy AI Gateway)](https://github.com/theagentrouter/agent-router) buffers the JSON request body and parses the `model` field to route requests. Integrated with Kubernetes GIE `InferencePool` and `llm-d-router` (EPP) prefix scorers to route traffic to cache-friendly GPU pods.
- **Multi-Tier Security & Auth**: Gateway-level unified authentication supporting employee GCIP JWT, internal service Google SA ID tokens, and external partner API keys, plus Google Cloud Model Armor & Sensitive Data Protection (Cloud DLP) guardrails (`08-model-armor`).
- **Traffic Policy Layer**: Dual rate limiting and quota management backed by distributed Redis counters (`BackendTrafficPolicy` and `QuotaPolicy`).
- **Observability Layer**: [Arize Phoenix](https://github.com/Arize-ai/phoenix) persisting OTLP traces into Cloud SQL PostgreSQL, complemented by Google Cloud Monitoring collecting GPU and prefix cache metrics.

![Reference Architecture: AgentRouter Multi-LLM on GCP](assets/ref-arch-agentrouter-multi-llm.png)

For detailed architecture diagrams and workflows:

- [Reference Architectures (GKE AgentRouter & Enterprise Patterns)](architecture/reference-architectures.md)
- [Gateway & Resource Hierarchy Diagram](architecture/gateway-resources.md)
- [End-to-End Request Flow Sequence Diagram](architecture/request-flow.md)
- [Project Specification & Feature Inventory](architecture/project-spec.md)

---

## 2. Routing Paths & Supported Models

Incoming requests to `http://<GATEWAY_IP>:8080/v1/chat/completions` are routed according to the `model` parameter:

| Model ID | Serving Backend | Schema | Description |
|---|---|---|---|
| `gemini-2.5-flash` | Google Cloud Vertex AI | `GCPVertexAI` | Gateway delegates call via GCP credentials |
| `claude-sonnet-5` | Google Cloud Vertex AI | `GCPAnthropic` | Supports both OpenAI format and Anthropic Messages API |
| `gemma-rr` | GKE Self-Hosted GPU | `OpenAI` | Pure L4 round-robin via standard K8s Service |
| `gemma-epp` | GKE Self-Hosted GPU | `OpenAI` | GIE EPP prefix-cache scorer routes to cached pod |
| `gemma-epp-noprefix` | GKE Self-Hosted GPU | `OpenAI` | GIE EPP queue scorer distributes based on load |

---

## 3. 3-Tier Multi-Authentication Architecture

To address varied client environments across enterprise boundaries, three authentication gates are provided:

### 3.1 Corporate Employees & Cloud Workstation (GCIP JWT)
- Validates JWT tokens against Google JWKS endpoints.
- Extracts the `department` claim and injects it into `x-tenant-id` header.
- Overwrites any client-supplied tenant headers to prevent identity spoofing.
- Seamlessly integrates with Claude Code CLI running on Cloud Workstations.

### 3.2 Internal Microservices (Google SA ID Token)
- Authenticates in-cluster workloads using Workload Identity tokens obtained from the GKE metadata server without static keys.
- Injects the `email` claim as `x-tenant-id`.

### 3.3 External Partners (API Key & Quota Isolation)
- Dedicated listener host `partner.agent-router.internal` applies a route-level `SecurityPolicy` overriding the gateway JWT default.
- Maps API keys to client IDs, injects `x-tenant-id`, and strips the `X-API-Key` header before forwarding.
- Restricts model access to `gemma-rr`, blocking expensive models like `claude-sonnet-5` with `HTTP 404 Route Not Found`.
- A built-in Key Issuer service dynamically provisions new partner keys and syncs them to K8s Secrets.

Anti-spoofing header injection can be tested via the `/authtest` echo endpoint.

---

## 4. Traffic Control & Quota Policies

Enforces tenant cost control and fair resource allocation in enterprise settings:

- **Token Rate Limiting (`BackendTrafficPolicy`)**:
  - Limits `claude-sonnet-5` calls to 500,000 tokens per minute.
  - Ingests `llm_total_token` metadata from response headers into Redis.
- **Tenant Quota Isolation (`QuotaPolicy`)**:
  - Allocates distinct token budgets for partner organizations.
  - `acme-corp` receives 60 tokens/min; `globex` receives 500 tokens/min.
  - When `acme-corp` is throttled with `HTTP 429`, `globex` requests continue to succeed with `HTTP 200`.

---

## 5. 3-Way Comparative Benchmark Results

Measured in GKE Standard on 2x NVIDIA L4 GPUs using vLLM `v0.29.0` (`google/gemma-2-2b-it`) and 16 independent persona prompts (~2,000 tokens each). Caches were flushed before evaluating each routing configuration by restarting vLLM pods.

### 5.1 Latency & Prefix Cache Hit Statistics

| Routing Configuration | Routing Setup | Cold TTFT P50 | Eval TTFT P50 | Eval P95 | Eval P99 | Prefix Cache Hits (Tokens) |
|---|---|---|---|---|---|---|
| **`gemma-epp`** | InferencePool + EPP Prefix Scorer ON | 0.773s | **0.139s** | **0.178s** | **0.191s** | **25,184** |
| **`gemma-rr`** | K8s Service Pure L4 Round-Robin | 1.351s | 0.613s | 1.829s | 1.877s | 10,560 |
| **`gemma-epp-noprefix`** | InferencePool + EPP Queue Scorer | 0.807s | 0.251s | 0.590s | 0.644s | 15,520 |

### 5.2 Key Findings
- **Cache Acceleration**: `gemma-epp` achieved a **5.55x TTFT speedup** (Eval `0.139s` vs Cold `0.773s`).
- **Prefix Scorer Net Gain**: **44.6% latency reduction** (`+0.112s` faster) compared to queue-based EPP (`gemma-epp-noprefix`).
- **Balanced Cache Affinity**: Pure round-robin suffered from cache imbalance (one pod received all hits, the other 0), causing tail latency (`Eval P99: 1.877s`) to spike. `gemma-epp` distributed hits evenly (`49.8%` hit rate per pod) and delivered 25,184 cached tokens (**2.38x higher** than round-robin).
- **Zero Auth Overhead**: Gateway JWT authentication added under 1ms overhead, with Eval P50 holding steady at `0.139s`.

### 5.3 Google Cloud Model Armor (`08-model-armor`) Before vs. After E2E Latency Comparison (Simulated)

!!! warning "Simulated Latency Notice"
    The numbers below are **simulated, not measured**, generated by `make benchmark-model-armor` (`--mode=local`).
    The `ext_proc` logic executes as real code (`manifests/08-model-armor/app/server.py`), while Model Armor API and vLLM backend latencies are sampled from assumed distributions (lognormal, fixed seed) assuming a `gemma-epp` warm-cache baseline co-located in `asia-southeast1`. Collect real measurements with `--mode=cluster`.

#### 1) Gateway E2E Before vs. After Latency (Simulated, `gemma-epp` Warm Cache Baseline, $N=50$)

| Stage | Scenario | P50 (Median) | P95 | P99 | Mean | $\Delta$ P50 vs. Before (`182.7ms`) | Backend LLM Call |
|---|---|---:|---:|---:|---:|---:|---|
| **Before** | Guardrail OFF (`EnvoyExtensionPolicy` disabled) | **182.7 ms** *(TTFT 136.6 ms)* | **212.5 ms** | **217.0 ms** | **183.4 ms** | Baseline | Invoked (100%) |
| **After #1** | **Clean Prompt (`ALLOWED`)** — Request + Response scan (2 calls) | **287.6 ms** | **324.8 ms** | **338.6 ms** | **290.6 ms** | **+101.6 ms** (+55.6%) | Invoked (100%) |
| **After #2** | **PII Prompt (`REDACTED_PII`)** — Cloud DLP de-identification (`BodyMutation`) + Response scan | **310.8 ms** | **350.1 ms** | **362.7 ms** | **313.5 ms** | **+131.0 ms** (+71.7%) | Invoked after masking |
| **After #3** | **Prompt Injection / Jailbreak (`BLOCKED_REQUEST`)** — Early `HTTP 403` block at `ext_proc` | **61.2 ms** | **105.5 ms** | **118.8 ms** | **66.3 ms** | **-121.5 ms (-66.5% faster)** | **Blocked (0%)** |

#### 2) Model Armor Per-Call Component Breakdown (Simulated, sampled latencies, $N=50$)

| Component API Call | Operation | P50 | P95 | P99 | Mean |
|---|---|---:|---:|---:|---:|
| **`:sanitizeUserPrompt` (Clean)** | PI/Jailbreak + Malicious URI + RAI + SDP inspect | **52.9 ms** | 66.2 ms | 85.6 ms | 54.2 ms |
| **`:sanitizeUserPrompt` (PII Redaction)** | Above + Cloud DLP de-identify (`[KOREA_RRN]`, `[EMAIL_ADDRESS]`) | **72.7 ms** | 88.2 ms | 91.7 ms | 73.2 ms |
| **`:sanitizeUserPrompt` (Jailbreak)** | Prompt Injection / Jailbreak match (`MATCH_FOUND`) | **58.4 ms** | 67.7 ms | 70.4 ms | 57.3 ms |
| **`:sanitizeModelResponse` (Response)** | LLM output RAI + SDP leakage inspection | **46.3 ms** | 63.5 ms | 68.4 ms | 48.3 ms |

---

## 6. Enterprise Observability

- **[Arize Phoenix](https://github.com/Arize-ai/phoenix)**: Connected to Cloud SQL PostgreSQL 16 via Auth Proxy, persisting OpenInference traces with input/output tokens and latency stages visible on `:6006`.
- **Google Cloud Monitoring**: Scrapes vLLM Prometheus metrics (`:8000/metrics`) via `PodMonitoring`, providing real-time dashboards for prefix cache hit rates and TTFT curves.

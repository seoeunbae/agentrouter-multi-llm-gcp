# Reference Architectures

> **Languages:** [English](reference-architectures.md) | [한국어](reference-architectures.kr.md)

This page presents the primary GCP reference architecture implemented by this repository alongside two companion enterprise integration patterns for Anthropic Claude Code and corporate IdPs.

---

## 1. AgentRouter Multi-LLM Serving on GCP (Implemented in This Repo)

Unified multi-LLM control plane on GKE combining **Agentrouter (Envoy AI Gateway)**, **Kubernetes Gateway API Inference Extension (GIE / EPP)**, **vLLM on NVIDIA L4 GPUs**, **Vertex AI (Gemini & Anthropic Claude)**, **Google Cloud Model Armor + Cloud DLP (`ext_proc`)**, **Redis token quotas**, and **Arize Phoenix + Cloud Monitoring**.

![Reference Architecture: AgentRouter Multi-LLM on GCP](assets/ref-arch-agentrouter-multi-llm.png)

- **Detailed resource mapping**: [Gateway & Resource Hierarchy](gateway-architecture-diagram.md)
- **Request sequence flows**: [End-to-End Request Flow](architecture-request-flow.md)

---

## 2. Companion Enterprise Patterns (Alternative / Extended Architectures)

The two patterns below illustrate alternative serverless and IdP-federated approaches commonly evaluated alongside the GKE AgentRouter architecture when integrating corporate identity providers (e.g. Okta).

### 2.1 Claude Apps Gateway on Cloud Run v2 + Okta OIDC

Serverless gateway pattern using **Global External Application Load Balancer + Cloud Armor**, **Cloud Run v2 (multi-container with OTel Collector sidecar)**, **Okta OIDC**, **Secret Manager**, **Cloud SQL**, and **Vertex AI Anthropic**.

![Reference Architecture: Claude Apps Gateway on GCP](assets/ref-arch-claude-apps-gateway.png)

### 2.2 Claude Code CLI with Okta IdP & GCP Workload Identity Federation (WIF)

Direct developer-workstation authentication pattern using **Okta Custom Auth Server**, **GCP Security Token Service (STS) / Workload Identity Pool**, **IAM Credentials API (relay Service Account)**, and a **Cloud Run OTel Collector** for centralized telemetry.

![Reference Architecture: Claude Code with IdP (Okta)](assets/ref-arch-claude-code-idp.png)

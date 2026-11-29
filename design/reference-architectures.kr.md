# 레퍼런스 아키텍처 (Reference Architectures)

> **Languages:** [English](reference-architectures.md) | [한국어](reference-architectures.kr.md)

이 문서에서는 본 저장소가 직접 구현하는 **AgentRouter 기반 GKE 멀티 LLM 서빙 아키텍처**와 함께, 기업 IdP(예: Okta) 연동 시 자주 비교·확장 검토하는 **보조 엔터프라이즈 패턴 2종**을 함께 소개합니다.

---

## 1. AgentRouter Multi-LLM on GCP (본 저장소 구현 아키텍처)

GKE 위에서 **Agentrouter (Envoy AI Gateway)**, **Kubernetes Gateway API Inference Extension (GIE / EPP)**, **NVIDIA L4 GPU 기반 vLLM**, **Vertex AI (Gemini · Anthropic Claude)**, **Google Cloud Model Armor + Cloud DLP (`ext_proc`)**, **Redis 토큰 쿼터**, **Arize Phoenix + Cloud Monitoring**을 통합한 메인 아키텍처입니다.

![Reference Architecture: AgentRouter Multi-LLM on GCP](assets/ref-arch-agentrouter-multi-llm.png)

- **리소스 계층 상세**: [게이트웨이 및 리소스 계층 구조](gateway-architecture-diagram.kr.md)
- **요청 처리 시퀀스**: [엔드투엔드 요청 처리 흐름](architecture-request-flow.kr.md)

---

## 2. 확장 · 대안 엔터프라이즈 패턴 (Companion Patterns)

아래 두 아키텍처는 본 저장소의 GKE 스택 외에 서버리스(Cloud Run) 또는 사내 IdP(Okta) + Workload Identity Federation(WIF) 중심 구성을 검토할 때 참고할 수 있는 보조 패턴입니다.

### 2.1 Cloud Run v2 기반 Claude Apps Gateway + Okta OIDC

**Global External ALB + Cloud Armor**, **Cloud Run v2 (앱 게이트웨이 + OTel Collector 사이드카)**, **Okta OIDC**, **Secret Manager**, **Cloud SQL**, **Vertex AI Anthropic**을 조합한 서버리스 게이트웨이 패턴입니다.

![Reference Architecture: Claude Apps Gateway on GCP](assets/ref-arch-claude-apps-gateway.png)

### 2.2 Okta IdP + GCP Workload Identity Federation (WIF) 기반 Claude Code 연동

개발자 워크스테이션에서 **Okta Custom Auth Server** 토큰을 **GCP STS / Workload Identity Pool** 및 **IAM Credentials API(중계 서비스 계정)**로 교환해 Vertex AI Claude를 호출하고, **Cloud Run OTel Collector**로 텔레메트리를 수집하는 패턴입니다.

![Reference Architecture: Claude Code with IdP (Okta)](assets/ref-arch-claude-code-idp.png)

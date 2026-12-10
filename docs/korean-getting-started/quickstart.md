# 빠른 시작 및 배포

이 문서는 **Agentrouter Multi-LLM GCP** 플랫폼의 사전 요구사항, `Makefile` 기반 원커맨드 자동 배포, 그리고 번호별 Kubernetes 매니페스트 수동 배포 절차를 안내합니다.

***

## 1. 사전 요구사항

* **Google Cloud SDK (`gcloud`)**: 대상 GCP 프로젝트 인증 완료
* **Terraform 1.5 이상**
* **Kubernetes CLI (`kubectl`)**
* **`jq`**, **`curl`**
* **Hugging Face Access Token**: `google/gemma-2-2b-it` 모델 라이선스 동의가 완료된 `Read` 권한 토큰 필수

***

## 2. 한 번에 배포하기 (One-Command Deployment)

```bash
# 1. 프로젝트 ID 및 Hugging Face 토큰 환경변수 등록
export GCP_PROJECT="<YOUR_PROJECT_ID>"
export GCP_REGION="asia-southeast1"
export HF_TOKEN="hf_your_token_here"

# 2. 필수 GCP API 일괄 활성화 (신규 프로젝트인 경우)
gcloud services enable compute.googleapis.com container.googleapis.com \
  sqladmin.googleapis.com storage.googleapis.com iam.googleapis.com \
  iamcredentials.googleapis.com aiplatform.googleapis.com \
  identitytoolkit.googleapis.com firebase.googleapis.com \
  monitoring.googleapis.com modelarmor.googleapis.com dlp.googleapis.com \
  --project=$GCP_PROJECT

# 3. 인프라 프로비저닝 및 매니페스트 원스톱 배포
make deploy

# 4. 3대 라우팅 비교 벤치마크 및 Model Armor 지연시간 벤치마크 실행
make benchmark
make benchmark-model-armor

# 5. 인프라 정리 및 비용 차단 (LoadBalancer 선삭제 후 Terraform Destroy)
make clean
```

***

## 3. 단계별 매니페스트 수동 배포

매니페스트는 Git 추적 파일을 수정하지 않고 `.build/` 디렉터리에 렌더링한 뒤 의존성 순서(`00-setup` \~ `08-model-armor`)대로 배포합니다.

```bash
# 0. .build/ 매니페스트 렌더링 및 런타임 시크릿 생성
make render-manifests
make setup-secrets

# 1. 기본 CRD 및 컨트롤러 설치
kubectl apply --server-side -f .build/manifests/00-setup/envoy-gateway-crds.yaml
kubectl apply --server-side -f .build/manifests/00-setup/agent-router-crds.yaml
kubectl apply -f .build/manifests/00-setup/envoy-gateway-controller.yaml
kubectl apply -f .build/manifests/00-setup/gie-install.yaml
kubectl apply -f .build/manifests/00-setup/agent-router.yaml
kubectl apply -f .build/manifests/00-setup/envoy-gateway-config.yaml
kubectl apply -f .build/manifests/00-setup/envoy-ai-gateway-ratelimit-svc.yaml
kubectl rollout status deployment/envoy-gateway -n envoy-gateway-system --timeout=180s
kubectl rollout status deployment/ai-gateway-controller -n default --timeout=180s

# 2. 게이트웨이 및 워크로드 순차 배포
#    (선택형 TLS: `routing`에 `gateway-tls-cert` 시크릿 생성 후 `.build/manifests/01-gateway-tls` 적용)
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

## 4. Makefile 타겟 레퍼런스

| 명령어                           | 설명                                                                                                                              |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `make deploy`                 | `terraform apply` 실행 후 GKE 자격증명 획득, `.build/` 매니페스트 렌더링, 시크릿 생성 및 전체(`00`\~`08`) 배포                                             |
| `make deploy-model-armor`     | Google Cloud Model Armor 및 Cloud DLP 리소스만 타겟 프로비저닝 후 `.build/manifests/08-model-armor` 배포                                       |
| `make render-manifests`       | Terraform 출력값과 환경변수를 추적되지 않는 `.build/`에 렌더링 (`make update-manifests` 별칭 유지)                                                     |
| `make setup-secrets`          | `hf-token`, `phoenix-db-secret`, `keyissuer-admin-token`, 초기 `partner-api-keys`를 멱등 생성 (Vertex AI는 기본 키리스 Workload Identity 사용) |
| `make apply-manifests`        | 렌더링된 번호별 Kustomize 디렉토리(`00-setup` \~ `08-model-armor`) 순차 배포 및 Cloud Monitoring 대시보드 생성                                        |
| `make benchmark`              | 클러스터 내부 `e2e-benchmark-job` (`benchmark.py`) 실행                                                                                 |
| `make benchmark-model-armor`  | 클러스터 접속 가능 시 `model-armor-benchmark-job`, 미접속 시 로컬 시뮬레이션 모드 실행                                                                  |
| `make test`                   | 오프라인 Python 단위 테스트 실행 (`pytest -q tests/unit`)                                                                                  |
| `make sync-docs`              | 루트 SSOT 문서 및 다이어그램 자산을 GitBook `docs/`로 동기화                                                                                     |
| `make clean` / `make destroy` | Kubernetes LoadBalancer 및 워크로드 선삭제 후 `terraform destroy` 및 `.build/` 정리                                                         |

***

## 5. 다음 단계

* **고객 워크숍 실습**: GCP IAM 권한, L4 GPU 쿼터 확인 및 전체 시나리오 실습은 [고객 워크숍 가이드](workshop-guide.md)를 참고하십시오.
* **시나리오별 수동 검증**: 상세한 검증 명령어는 [수동 테스트 가이드](../korean-verification-and-guides/manual-test-guide.md)를 참고하십시오.
* **Claude Code 연동**: 실험적 베타 헤더(`advisor-tool-2026-03-01`)와 Vertex AI 간 호환성 해결 방안은 [Claude Code & Vertex AI 호환성 가이드](../korean-verification-and-guides/claude-code-compatibility.md)를 참고하십시오.

GCP_PROJECT ?= $(shell gcloud config get-value project 2>/dev/null)
GCP_REGION ?= asia-southeast1
BUILD_DIR ?= .build
VERTEX_USE_STATIC_KEY ?= false

.PHONY: deploy deploy-model-armor render-manifests update-manifests apply-manifests \
        setup-secrets benchmark benchmark-model-armor test sync-docs clean destroy

deploy:
	cd terraform && terraform init && \
		terraform apply -var="project_id=$(GCP_PROJECT)" -var="region=$(GCP_REGION)" -var="model_armor_location=$(GCP_REGION)" -auto-approve
	@echo "Fetching GKE credentials..."
	@PROJECT_ID=$$(cd terraform && terraform output -raw project_id 2>/dev/null || echo "$(GCP_PROJECT)") && \
	 REGION=$$(cd terraform && terraform output -raw region 2>/dev/null || echo "$(GCP_REGION)") && \
	 gcloud container clusters get-credentials envoy-ai-gw-cluster --region "$$REGION" --project "$$PROJECT_ID"
	$(MAKE) render-manifests
	$(MAKE) apply-manifests

deploy-model-armor:
	cd terraform && terraform init && terraform apply \
		-target=random_id.model_armor_suffix \
		-target=google_project_service.model_armor_api \
		-target=google_project_service.dlp_api \
		-target=google_service_account.model_armor_sa \
		-target=google_service_account_iam_binding.model_armor_wi \
		-target=google_project_iam_member.model_armor_user \
		-target=google_project_iam_member.dlp_user \
		-target=google_project_iam_member.dlp_inspect_templates_reader \
		-target=google_project_iam_member.dlp_deid_templates_reader \
		-target=google_data_loss_prevention_inspect_template.ai_guardrail_inspect \
		-target=google_data_loss_prevention_deidentify_template.ai_guardrail_deid \
		-target=null_resource.model_armor_template \
		-var="project_id=$(GCP_PROJECT)" -var="region=$(GCP_REGION)" -var="model_armor_location=$(GCP_REGION)" -auto-approve
	@gcloud container clusters get-credentials envoy-ai-gw-cluster --region "$(GCP_REGION)" --project "$(GCP_PROJECT)" 2>/dev/null || true
	$(MAKE) render-manifests
	kubectl apply -k $(BUILD_DIR)/manifests/08-model-armor
	kubectl rollout status deployment/model-armor-extproc -n routing --timeout=180s

# Renders manifests into $(BUILD_DIR)/ without mutating Git-tracked files.
render-manifests:
	GCP_PROJECT="$(GCP_PROJECT)" GCP_REGION="$(GCP_REGION)" \
		python3 scripts/render_manifests.py --output-dir "$(BUILD_DIR)"

# Backward-compatible alias for render-manifests.
update-manifests: render-manifests

setup-secrets:
	@kubectl create namespace routing --dry-run=client -o yaml | kubectl apply -f -
	@kubectl create namespace vllm --dry-run=client -o yaml | kubectl apply -f -
	@kubectl create namespace phoenix --dry-run=client -o yaml | kubectl apply -f -
	@# 1. Hugging Face token secret (never written into Git-tracked YAML)
	@if ! kubectl get secret hf-token -n vllm >/dev/null 2>&1; then \
		if [ -z "$$HF_TOKEN" ]; then \
			echo "ERROR: HF_TOKEN environment variable is required to create secret/hf-token in namespace vllm." >&2; \
			exit 1; \
		fi; \
		kubectl create secret generic hf-token -n vllm --from-literal=token="$$HF_TOKEN"; \
	else \
		echo "Secret hf-token already exists in vllm namespace."; \
	fi
	@# 2. Arize Phoenix Cloud SQL connection string secret
	@if ! kubectl get secret phoenix-db-secret -n phoenix >/dev/null 2>&1; then \
		DB_PASS=$$(cd terraform && terraform output -raw phoenix_db_password 2>/dev/null || true); \
		if [ -z "$$DB_PASS" ]; then \
			echo "ERROR: Could not read phoenix_db_password from Terraform output." >&2; \
			exit 1; \
		fi; \
		kubectl create secret generic phoenix-db-secret -n phoenix \
			--from-literal=database-url="postgresql://phoenix:$${DB_PASS}@127.0.0.1:5432/phoenix"; \
	else \
		echo "Secret phoenix-db-secret already exists in phoenix namespace."; \
	fi
	@# 3. KeyIssuer admin Bearer token secret
	@if ! kubectl get secret keyissuer-admin-token -n routing >/dev/null 2>&1; then \
		ADMIN_TOK=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))'); \
		kubectl create secret generic keyissuer-admin-token -n routing --from-literal=token="$$ADMIN_TOK"; \
	else \
		echo "Secret keyissuer-admin-token already exists in routing namespace."; \
	fi
	@# 4. Initial Partner API keys secret (create-once so keyissuer-minted keys are preserved)
	@if ! kubectl get secret partner-api-keys -n routing >/dev/null 2>&1; then \
		ACME_KEY=$$(python3 -c 'import secrets; print("pk-acme-" + secrets.token_urlsafe(24))'); \
		GLOBEX_KEY=$$(python3 -c 'import secrets; print("pk-globex-" + secrets.token_urlsafe(24))'); \
		kubectl create secret generic partner-api-keys -n routing \
			--from-literal=acme-corp="$$ACME_KEY" \
			--from-literal=globex="$$GLOBEX_KEY"; \
	else \
		echo "Secret partner-api-keys already exists in routing namespace."; \
	fi
	@# 5. Optional static SA key fallback (disabled by default; GKE Workload Identity is used)
	@if [ "$(VERTEX_USE_STATIC_KEY)" = "true" ] && ! kubectl get secret vertex-ai-sa-key -n routing >/dev/null 2>&1; then \
		echo "Creating optional vertex-ai-sa-key secret in routing namespace..."; \
		TMPKEY=$$(mktemp); trap 'rm -f "$$TMPKEY"' EXIT; chmod 600 "$$TMPKEY"; \
		PROJECT_ID=$$(cd terraform && terraform output -raw project_id 2>/dev/null || echo "$(GCP_PROJECT)"); \
		GSA=$$(cd terraform && terraform output -raw gateway_gsa_email 2>/dev/null || echo "envoy-ai-gateway-sa@$$PROJECT_ID.iam.gserviceaccount.com"); \
		gcloud iam service-accounts keys create "$$TMPKEY" --iam-account="$$GSA" --project="$$PROJECT_ID"; \
		kubectl create secret generic vertex-ai-sa-key -n routing --from-file=service_account.json="$$TMPKEY"; \
		rm -f "$$TMPKEY"; \
	fi

apply-manifests: render-manifests setup-secrets
	kubectl apply --server-side -f $(BUILD_DIR)/manifests/00-setup/envoy-gateway-crds.yaml
	kubectl apply --server-side -f $(BUILD_DIR)/manifests/00-setup/agent-router-crds.yaml
	kubectl apply -f $(BUILD_DIR)/manifests/00-setup/envoy-gateway-controller.yaml
	kubectl apply -f $(BUILD_DIR)/manifests/00-setup/gie-install.yaml
	kubectl apply -f $(BUILD_DIR)/manifests/00-setup/agent-router.yaml
	kubectl apply -f $(BUILD_DIR)/manifests/00-setup/envoy-gateway-config.yaml
	kubectl apply -f $(BUILD_DIR)/manifests/00-setup/envoy-ai-gateway-ratelimit-svc.yaml
	@echo "Waiting for core controllers to become ready..."
	kubectl rollout restart deployment/envoy-gateway -n envoy-gateway-system
	kubectl rollout status deployment/envoy-gateway -n envoy-gateway-system --timeout=180s
	kubectl rollout status deployment/ai-gateway-controller -n default --timeout=180s
	kubectl apply -k $(BUILD_DIR)/manifests/01-gateway
	kubectl apply -k $(BUILD_DIR)/manifests/02-security
	kubectl apply -k $(BUILD_DIR)/manifests/03-vllm
	@echo "Waiting for HuggingFace model weights download to GCS..."
	kubectl wait --for=condition=complete job/hf-weight-loader -n vllm --timeout=600s
	kubectl rollout restart deployment/vllm-server -n vllm
	kubectl apply -k $(BUILD_DIR)/manifests/04-inference-pool
	kubectl apply -k $(BUILD_DIR)/manifests/05-routing
	kubectl apply -k $(BUILD_DIR)/manifests/06-traffic-policy
	kubectl apply -k $(BUILD_DIR)/manifests/07-observability
	kubectl apply -k $(BUILD_DIR)/manifests/08-model-armor
	@echo "Ensuring Cloud Monitoring vLLM Dashboard exists..."
	@if ! gcloud monitoring dashboards list --project="$(GCP_PROJECT)" --filter="displayName:'vLLM Model Server Monitoring'" --format="value(name)" 2>/dev/null | grep -q .; then \
		gcloud monitoring dashboards create --project="$(GCP_PROJECT)" --config-from-file=manifests/07-observability/dashboards/vllm-dashboard.json; \
	else \
		echo "vLLM Model Server Monitoring dashboard already exists."; \
	fi

benchmark: render-manifests
	kubectl delete job e2e-benchmark-job -n default --ignore-not-found
	kubectl apply -k $(BUILD_DIR)/tests/e2e/benchmark
	@echo "Waiting for 3-arm routing benchmark job to complete..."
	kubectl wait --for=condition=complete job/e2e-benchmark-job -n default --timeout=900s
	kubectl logs -l app=e2e-benchmark -n default

benchmark-model-armor: render-manifests
	@if kubectl cluster-info --request-timeout=5s >/dev/null 2>&1; then \
		kubectl delete job model-armor-benchmark-job -n default --ignore-not-found; \
		kubectl apply -k $(BUILD_DIR)/tests/e2e/benchmark; \
		kubectl apply -f $(BUILD_DIR)/tests/e2e/benchmark/job-model-armor.yaml; \
		kubectl wait --for=condition=complete job/model-armor-benchmark-job -n default --timeout=900s; \
		kubectl logs -l app=model-armor-benchmark -n default; \
	else \
		python3 tests/e2e/benchmark/benchmark_model_armor.py --mode=local --iterations=50; \
	fi

test:
	pytest -q tests/unit

sync-docs:
	python3 scripts/sync_docs.py

clean: destroy

destroy:
	@if kubectl cluster-info --request-timeout=5s >/dev/null 2>&1; then \
		echo "Deleting Kubernetes workloads and LoadBalancer before Terraform destroy..."; \
		kubectl delete -k manifests/08-model-armor --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete -k manifests/07-observability --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete -k manifests/06-traffic-policy --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete -k manifests/05-routing --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete -k manifests/04-inference-pool --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete -k manifests/03-vllm --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete -k manifests/02-security --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete -k manifests/01-gateway --ignore-not-found --timeout=30s 2>/dev/null || true; \
		kubectl delete svc --all -n envoy-gateway-system --ignore-not-found --timeout=30s 2>/dev/null || true; \
		sleep 15; \
	else \
		echo "Cluster API not reachable or already deleted, skipping kubectl delete..."; \
	fi
	@echo "Cleaning up any orphaned GKE firewall rules in envoy-ai-gw-vpc..."
	-gcloud compute firewall-rules list --filter="network~envoy-ai-gw-vpc" --project="$(GCP_PROJECT)" --format="value(name)" | xargs -r gcloud compute firewall-rules delete --project="$(GCP_PROJECT)" --quiet 2>/dev/null || true
	-cd terraform && terraform state rm google_sql_user.phoenix_user google_sql_database.phoenix_db 2>/dev/null || true
	cd terraform && terraform destroy -var="project_id=$(GCP_PROJECT)" -var="region=$(GCP_REGION)" -var="model_armor_location=$(GCP_REGION)" -auto-approve
	rm -rf $(BUILD_DIR)

#!/usr/bin/env python3
"""Envoy External Processing (ext_proc) gRPC Server for Google Cloud Model Armor.

Supports:
  - OpenAI Chat Completions (/v1/chat/completions) & Completions (/v1/completions)
    in both non-streaming JSON and streaming SSE formats.
  - Anthropic Messages API (/anthropic/v1/messages, /v1/messages) including top-level
    `system` strings/blocks, list-based `messages[].content` blocks, non-streaming JSON,
    and `event:` + `data:` SSE streaming responses.
  - Automatic pass-through for non-POST methods, non-LLM paths (e.g. /authtest,
    /v1/models), empty bodies, and non-2xx upstream error responses.
  - Thread-safe per-thread HTTP sessions with lock-protected Google ADC token refresh.
"""

from concurrent import futures
import json
import logging
import os
import signal
import sys
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests
from requests.adapters import HTTPAdapter

# Ensure generated protobuf modules in /tmp (ConfigMap runtime) or local dir are importable
for _path in ("/tmp", os.path.dirname(os.path.abspath(__file__))):
    if _path not in sys.path:
        sys.path.insert(0, _path)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("model-armor-extproc")

DEFAULT_INSPECT_PATHS = (
    "/v1/chat/completions",
    "/v1/completions",
    "/v1/messages",
    "/anthropic/v1/messages",
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_inspect_paths(raw: Optional[str] = None) -> Tuple[str, ...]:
    val = raw if raw is not None else os.environ.get("INSPECT_PATHS", "")
    if not val.strip():
        return DEFAULT_INSPECT_PATHS
    return tuple(p.strip() for p in val.split(",") if p.strip())


def should_inspect_request(
    method: str,
    path: str,
    inspect_paths: Sequence[str] = DEFAULT_INSPECT_PATHS,
) -> bool:
    """Return True only for POST requests targeting configured LLM inference paths."""
    if method.upper() != "POST":
        return False
    clean_path = path.split("?", 1)[0].rstrip("/")
    for allowed in inspect_paths:
        if clean_path == allowed.rstrip("/"):
            return True
    return False


def _header_value(header_proto: Any) -> str:
    raw = getattr(header_proto, "raw_value", b"")
    if raw:
        return raw.decode("utf-8", errors="ignore")
    return getattr(header_proto, "value", "") or ""


class ModelArmorClient:
    """Thread-safe REST client for Google Cloud Model Armor v1 sanitize APIs."""

    def __init__(
        self,
        project_id: str,
        location: str,
        template_id: str,
        *,
        sdp_deidentify_enabled: bool = True,
        base_url: Optional[str] = None,
        use_adc: bool = True,
        timeout_sec: float = 2.5,
        pool_maxsize: int = 32,
    ):
        self.project_id = project_id
        self.location = location
        self.template_id = template_id
        self.sdp_deidentify_enabled = sdp_deidentify_enabled
        self.timeout_sec = timeout_sec
        self.pool_maxsize = pool_maxsize
        self.base_url = base_url or (
            f"https://modelarmor.{location}.rep.googleapis.com/v1/"
            f"projects/{project_id}/locations/{location}/templates/{template_id}"
        )
        self._use_adc = use_adc
        self._creds = None
        self._auth_req = None
        self._token_lock = threading.Lock()
        self._local = threading.local()

        if self._use_adc:
            import google.auth  # pylint: disable=import-outside-toplevel
            from google.auth.transport.requests import Request  # pylint: disable=import-outside-toplevel

            self._creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            self._auth_req = Request()

    def _get_session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            adapter = HTTPAdapter(
                pool_connections=self.pool_maxsize,
                pool_maxsize=self.pool_maxsize,
            )
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            self._local.session = sess
        return sess

    def _auth_headers(self) -> Dict[str, str]:
        if not self._use_adc or self._creds is None:
            return {}
        if not self._creds.valid or not self._creds.token:
            with self._token_lock:
                if not self._creds.valid or not self._creds.token:
                    self._creds.refresh(self._auth_req)
        return {"Authorization": f"Bearer {self._creds.token}"}

    def sanitize_prompt(self, text: str) -> Tuple[bool, str, str]:
        resp = self._get_session().post(
            f"{self.base_url}:sanitizeUserPrompt",
            json={"userPromptData": {"text": text}},
            headers=self._auth_headers(),
            timeout=self.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json().get("sanitizationResult", {})
        filters = data.get("filterResults", {})

        sdp = filters.get("sdp", {}).get("sdpFilterResult", {})
        sanitized = sdp.get("deidentifyResult", {}).get("data", {}).get("text", text)

        if (
            filters.get("piAndJailbreak", {})
            .get("piAndJailbreakFilterResult", {})
            .get("matchState")
            == "MATCH_FOUND"
        ):
            return True, text, "PROMPT_INJECTION_OR_JAILBREAK"
        if (
            filters.get("maliciousUris", {})
            .get("maliciousUriFilterResult", {})
            .get("matchState")
            == "MATCH_FOUND"
        ):
            return True, text, "MALICIOUS_URI_DETECTED"
        if (
            filters.get("rai", {})
            .get("raiFilterResult", {})
            .get("matchState")
            == "MATCH_FOUND"
        ):
            return True, text, "RESPONSIBLE_AI_VIOLATION"
        if (
            not self.sdp_deidentify_enabled
            and sdp.get("inspectResult", {}).get("matchState") == "MATCH_FOUND"
        ):
            return True, text, "SENSITIVE_DATA_PII_DETECTED"

        return False, sanitized, "ALLOWED"

    def sanitize_response(
        self, text: str, user_prompt: str = ""
    ) -> Tuple[bool, str, str]:
        payload: Dict[str, Any] = {"modelResponseData": {"text": text}}
        if user_prompt:
            payload["userPrompt"] = user_prompt
        resp = self._get_session().post(
            f"{self.base_url}:sanitizeModelResponse",
            json=payload,
            headers=self._auth_headers(),
            timeout=self.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json().get("sanitizationResult", {})
        filters = data.get("filterResults", {})
        sdp = filters.get("sdp", {}).get("sdpFilterResult", {})
        sanitized = sdp.get("deidentifyResult", {}).get("data", {}).get("text", text)

        if (
            filters.get("maliciousUris", {})
            .get("maliciousUriFilterResult", {})
            .get("matchState")
            == "MATCH_FOUND"
        ):
            return True, text, "MALICIOUS_URI_DETECTED"
        if (
            filters.get("rai", {})
            .get("raiFilterResult", {})
            .get("matchState")
            == "MATCH_FOUND"
        ):
            return True, text, "UNSAFE_MODEL_OUTPUT"
        if (
            not self.sdp_deidentify_enabled
            and sdp.get("inspectResult", {}).get("matchState") == "MATCH_FOUND"
        ):
            return True, text, "SENSITIVE_DATA_PII_DETECTED"

        return False, sanitized, "ALLOWED"


def _sanitize_content_field(
    container: Dict[str, Any],
    key: str,
    client: ModelArmorClient,
) -> Tuple[bool, bool, str, str]:
    """Sanitize a string or Anthropic/OpenAI block-list field in-place.

    Returns:
      (blocked, mutated, reason, last_text)
    """
    val = container.get(key)
    if isinstance(val, str):
        if not val:
            return False, False, "ALLOWED", ""
        blocked, sanitized, reason = client.sanitize_prompt(val)
        if blocked:
            return True, False, reason, val
        if sanitized != val:
            container[key] = sanitized
            return False, True, "REDACTED_PII", val
        return False, False, "ALLOWED", val

    if isinstance(val, list):
        mutated = False
        last_text = ""
        for blk in val:
            if not isinstance(blk, dict):
                continue
            blk_type = blk.get("type")
            if blk_type == "text" and isinstance(blk.get("text"), str) and blk["text"]:
                orig = blk["text"]
                last_text = orig
                blocked, sanitized, reason = client.sanitize_prompt(orig)
                if blocked:
                    return True, False, reason, orig
                if sanitized != orig:
                    blk["text"] = sanitized
                    mutated = True
            elif blk_type == "tool_result" and "content" in blk:
                blocked, sub_mut, reason, sub_txt = _sanitize_content_field(
                    blk, "content", client
                )
                if sub_txt:
                    last_text = sub_txt
                if blocked:
                    return True, False, reason, last_text
                if sub_mut:
                    mutated = True
        return False, mutated, ("REDACTED_PII" if mutated else "ALLOWED"), last_text

    return False, False, "ALLOWED", ""


def sanitize_request_payload(
    payload: Dict[str, Any],
    client: ModelArmorClient,
    *,
    inspect_all_turns: bool = False,
) -> Tuple[bool, bool, str, str]:
    """Inspect and optionally redact OpenAI or Anthropic request JSON in-place.

    Returns:
      (blocked, mutated, reason, last_user_prompt)
    """
    mutated = False
    last_prompt = ""

    # 1. Anthropic top-level `system` (string or list of text blocks)
    if "system" in payload and payload["system"]:
        blocked, sys_mut, reason, sys_txt = _sanitize_content_field(
            payload, "system", client
        )
        if sys_txt and not last_prompt:
            last_prompt = sys_txt
        if blocked:
            return True, False, reason, last_prompt
        if sys_mut:
            mutated = True

    # 2. Legacy /v1/completions `prompt`
    if isinstance(payload.get("prompt"), str) and payload["prompt"]:
        blocked, p_mut, reason, p_txt = _sanitize_content_field(
            payload, "prompt", client
        )
        if p_txt:
            last_prompt = p_txt
        if blocked:
            return True, False, reason, last_prompt
        if p_mut:
            mutated = True

    # 3. Chat messages[] (OpenAI & Anthropic)
    messages = payload.get("messages")
    if isinstance(messages, list) and messages:
        if inspect_all_turns:
            target_indices = [
                i
                for i, m in enumerate(messages)
                if isinstance(m, dict) and m.get("role") in ("system", "developer", "user")
            ]
        else:
            # Inspect system/developer instructions plus the latest user turn to keep
            # latency O(1) for long multi-turn conversations within Envoy messageTimeout.
            target_indices = [
                i
                for i, m in enumerate(messages)
                if isinstance(m, dict) and m.get("role") in ("system", "developer")
            ]
            for i in range(len(messages) - 1, -1, -1):
                if isinstance(messages[i], dict) and messages[i].get("role") == "user":
                    target_indices.append(i)
                    break

        for idx in target_indices:
            msg = messages[idx]
            blocked, msg_mut, reason, txt = _sanitize_content_field(
                msg, "content", client
            )
            if txt and msg.get("role") == "user":
                last_prompt = txt
            elif txt and not last_prompt:
                last_prompt = txt
            if blocked:
                return True, False, reason, last_prompt
            if msg_mut:
                mutated = True

    return False, mutated, ("REDACTED_PII" if mutated else "ALLOWED"), last_prompt


def _is_sse_payload(raw: str) -> bool:
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        return s.startswith("data:") or s.startswith("event:") or s.startswith(":")
    return False


def sanitize_response_text_body(
    raw: str,
    client: ModelArmorClient,
    last_prompt: str = "",
) -> Tuple[bool, bool, str, bytes]:
    """Inspect and optionally redact OpenAI or Anthropic response body (JSON or SSE).

    Returns:
      (blocked, mutated, reason, new_bytes)
    """
    if not raw or not raw.strip():
        return False, False, "ALLOWED", b""

    if _is_sse_payload(raw):
        lines = raw.splitlines(keepends=True)
        parsed_lines: List[List[Any]] = []
        openai_chunks: Dict[int, List[Dict[str, Any]]] = {}
        anthropic_chunks: Dict[int, List[Dict[str, Any]]] = {}
        saw_data_json = False

        for line in lines:
            s_line = line.strip()
            if s_line.startswith("data:"):
                data_str = s_line[5:].strip()
                if data_str and data_str != "[DONE]":
                    chunk_obj = json.loads(data_str)
                    saw_data_json = True
                    ending = (
                        "\r\n"
                        if line.endswith("\r\n")
                        else ("\n" if line.endswith("\n") else "")
                    )
                    parsed_lines.append([True, chunk_obj, ending])

                    # OpenAI SSE chunk: choices[].delta.content / message.content
                    for ch in chunk_obj.get("choices", []):
                        idx = ch.get("index", 0)
                        container = (
                            ch.get("delta")
                            if isinstance(ch.get("delta"), dict)
                            else ch.get("message")
                        )
                        if (
                            isinstance(container, dict)
                            and isinstance(container.get("content"), str)
                            and container.get("content")
                        ):
                            openai_chunks.setdefault(idx, []).append(container)

                    # Anthropic SSE chunk: type=content_block_delta, delta.type=text_delta
                    if chunk_obj.get("type") == "content_block_delta":
                        delta = chunk_obj.get("delta")
                        if (
                            isinstance(delta, dict)
                            and delta.get("type") == "text_delta"
                            and isinstance(delta.get("text"), str)
                            and delta.get("text")
                        ):
                            blk_idx = chunk_obj.get("index", 0)
                            anthropic_chunks.setdefault(blk_idx, []).append(delta)
                    continue
            parsed_lines.append([False, line, ""])

        if not saw_data_json:
            raise ValueError("No valid JSON chunks found in SSE response body")

        mutated = False
        for _idx, containers in openai_chunks.items():
            full_text = "".join(c["content"] for c in containers)
            if full_text:
                blocked, sanitized, reason = client.sanitize_response(
                    full_text, last_prompt
                )
                if blocked:
                    return True, False, reason, b""
                if sanitized != full_text:
                    containers[0]["content"] = sanitized
                    for c in containers[1:]:
                        c["content"] = ""
                    mutated = True

        for _idx, deltas in anthropic_chunks.items():
            full_text = "".join(d["text"] for d in deltas)
            if full_text:
                blocked, sanitized, reason = client.sanitize_response(
                    full_text, last_prompt
                )
                if blocked:
                    return True, False, reason, b""
                if sanitized != full_text:
                    deltas[0]["text"] = sanitized
                    for d in deltas[1:]:
                        d["text"] = ""
                    mutated = True

        if mutated:
            rebuilt = []
            for is_json_chunk, item, ending in parsed_lines:
                if is_json_chunk:
                    rebuilt.append(
                        f"data: {json.dumps(item, ensure_ascii=False)}{ending}"
                    )
                else:
                    rebuilt.append(item)
            return False, True, "REDACTED_PII", "".join(rebuilt).encode("utf-8")
        return False, False, "ALLOWED", b""

    # Standard JSON (non-streaming) response
    payload = json.loads(raw)
    mutated = False

    # OpenAI choices[].message.content
    for ch in payload.get("choices", []):
        if not isinstance(ch, dict):
            continue
        msg = ch.get("message")
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str) and content:
                blocked, sanitized, reason = client.sanitize_response(
                    content, last_prompt
                )
                if blocked:
                    return True, False, reason, b""
                if sanitized != content:
                    msg["content"] = sanitized
                    mutated = True
            elif isinstance(content, list):
                for blk in content:
                    if (
                        isinstance(blk, dict)
                        and blk.get("type") == "text"
                        and isinstance(blk.get("text"), str)
                        and blk["text"]
                    ):
                        orig = blk["text"]
                        blocked, sanitized, reason = client.sanitize_response(
                            orig, last_prompt
                        )
                        if blocked:
                            return True, False, reason, b""
                        if sanitized != orig:
                            blk["text"] = sanitized
                            mutated = True
        elif isinstance(ch.get("text"), str) and ch["text"]:
            orig = ch["text"]
            blocked, sanitized, reason = client.sanitize_response(orig, last_prompt)
            if blocked:
                return True, False, reason, b""
            if sanitized != orig:
                ch["text"] = sanitized
                mutated = True

    # Anthropic non-streaming content[] blocks
    if isinstance(payload.get("content"), list):
        for blk in payload["content"]:
            if (
                isinstance(blk, dict)
                and blk.get("type") == "text"
                and isinstance(blk.get("text"), str)
                and blk["text"]
            ):
                orig = blk["text"]
                blocked, sanitized, reason = client.sanitize_response(
                    orig, last_prompt
                )
                if blocked:
                    return True, False, reason, b""
                if sanitized != orig:
                    blk["text"] = sanitized
                    mutated = True

    if mutated:
        return (
            False,
            True,
            "REDACTED_PII",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )
    return False, False, "ALLOWED", b""


def create_servicer_class(ep_pb2: Any, ep_grpc: Any):
    """Build an ExternalProcessorServicer class bound to compiled ext_proc protobufs."""

    def make_header(key: str, val: str):
        return ep_pb2.HeaderValueOption(
            header=ep_pb2.HeaderValue(
                key=key, value=val, raw_value=val.encode("utf-8")
            )
        )

    class ModelArmorServicer(ep_grpc.ExternalProcessorServicer):
        def __init__(
            self,
            client: ModelArmorClient,
            *,
            fail_open: bool = False,
            inspect_all_turns: bool = False,
            inspect_paths: Sequence[str] = DEFAULT_INSPECT_PATHS,
        ):
            self.client = client
            self.fail_open = fail_open
            self.inspect_all_turns = inspect_all_turns
            self.inspect_paths = tuple(inspect_paths)

        def _block(self, reason: str, stage: str, tenant_id: str):
            body = json.dumps(
                {
                    "error": {
                        "message": f"Blocked by Google Cloud Model Armor ({stage}): {reason}",
                        "type": "model_armor_guardrail_violation",
                        "code": reason,
                        "tenant_id": tenant_id,
                    }
                },
                ensure_ascii=False,
            ).encode("utf-8")
            return ep_pb2.ProcessingResponse(
                immediate_response=ep_pb2.ImmediateResponse(
                    status=ep_pb2.HttpStatus(code=403),
                    headers=ep_pb2.HeaderMutation(
                        set_headers=[
                            make_header("content-type", "application/json"),
                            make_header("x-model-armor-action", f"BLOCKED_{stage}"),
                            make_header("x-model-armor-reason", reason),
                        ]
                    ),
                    body=body,
                    details=f"model_armor_blocked_{reason.lower()}",
                )
            )

        def Process(self, request_iterator, context):
            tenant_id = "anonymous"
            last_prompt = ""
            method = ""
            path = ""
            inspect_this_request = True
            inspect_this_response = True

            for req in request_iterator:
                w = req.WhichOneof("request")

                if w == "request_headers":
                    saw_routing_headers = False
                    for h in req.request_headers.headers.headers:
                        k = h.key.lower()
                        v = _header_value(h)
                        if k == "x-tenant-id":
                            tenant_id = v or tenant_id
                        elif k == ":method":
                            method = v
                            saw_routing_headers = True
                        elif k == ":path":
                            path = v
                            saw_routing_headers = True
                    if saw_routing_headers:
                        inspect_this_request = should_inspect_request(
                            method, path, self.inspect_paths
                        )
                    yield ep_pb2.ProcessingResponse(
                        request_headers=ep_pb2.HeadersResponse()
                    )

                elif w == "request_body":
                    if not inspect_this_request:
                        yield ep_pb2.ProcessingResponse(
                            request_body=ep_pb2.BodyResponse()
                        )
                        continue
                    raw = req.request_body.body.decode("utf-8", errors="ignore")
                    if not raw.strip():
                        yield ep_pb2.ProcessingResponse(
                            request_body=ep_pb2.BodyResponse()
                        )
                        continue
                    try:
                        payload = json.loads(raw)
                        blocked, mutated, reason, extracted = sanitize_request_payload(
                            payload,
                            self.client,
                            inspect_all_turns=self.inspect_all_turns,
                        )
                        if extracted:
                            last_prompt = extracted
                        if blocked:
                            logger.warning(
                                "Blocked prompt (tenant=%s, path=%s, reason=%s)",
                                tenant_id,
                                path,
                                reason,
                            )
                            yield self._block(reason, "REQUEST", tenant_id)
                            return
                        if mutated:
                            logger.info(
                                "Redacted PII in prompt (tenant=%s, path=%s)",
                                tenant_id,
                                path,
                            )
                            new_bytes = json.dumps(
                                payload, ensure_ascii=False
                            ).encode("utf-8")
                            yield ep_pb2.ProcessingResponse(
                                request_body=ep_pb2.BodyResponse(
                                    response=ep_pb2.CommonResponse(
                                        header_mutation=ep_pb2.HeaderMutation(
                                            set_headers=[
                                                make_header(
                                                    "content-length",
                                                    str(len(new_bytes)),
                                                ),
                                                make_header(
                                                    "x-model-armor-action",
                                                    "REDACTED_PII",
                                                ),
                                            ],
                                            remove_headers=["transfer-encoding"],
                                        ),
                                        body_mutation=ep_pb2.BodyMutation(
                                            body=new_bytes
                                        ),
                                    )
                                )
                            )
                        else:
                            yield ep_pb2.ProcessingResponse(
                                request_body=ep_pb2.BodyResponse(
                                    response=ep_pb2.CommonResponse(
                                        header_mutation=ep_pb2.HeaderMutation(
                                            set_headers=[
                                                make_header(
                                                    "x-model-armor-action", "ALLOWED"
                                                ),
                                            ]
                                        )
                                    )
                                )
                            )
                    except Exception as exc:  # pylint: disable=broad-except
                        logger.error("Request body inspection failed: %s", exc)
                        if self.fail_open:
                            yield ep_pb2.ProcessingResponse(
                                request_body=ep_pb2.BodyResponse()
                            )
                        else:
                            yield self._block("MODEL_ARMOR_ERROR", "REQUEST", tenant_id)
                            return

                elif w == "response_headers":
                    inspect_this_response = inspect_this_request
                    for h in req.response_headers.headers.headers:
                        k = h.key.lower()
                        v = _header_value(h)
                        if k == ":status":
                            # Do not overwrite upstream 4xx/5xx (e.g. 429 rate-limit) with 403
                            if not v.startswith("2"):
                                inspect_this_response = False
                        elif k == "content-encoding" and v and v.lower() != "identity":
                            inspect_this_response = False
                    yield ep_pb2.ProcessingResponse(
                        response_headers=ep_pb2.HeadersResponse()
                    )

                elif w == "response_body":
                    if not inspect_this_response:
                        yield ep_pb2.ProcessingResponse(
                            response_body=ep_pb2.BodyResponse()
                        )
                        continue
                    raw = req.response_body.body.decode("utf-8", errors="ignore")
                    if not raw.strip():
                        yield ep_pb2.ProcessingResponse(
                            response_body=ep_pb2.BodyResponse()
                        )
                        continue
                    try:
                        blocked, mutated, reason, new_bytes = (
                            sanitize_response_text_body(
                                raw, self.client, last_prompt
                            )
                        )
                        if blocked:
                            logger.warning(
                                "Blocked model response (tenant=%s, path=%s, reason=%s)",
                                tenant_id,
                                path,
                                reason,
                            )
                            yield self._block(reason, "RESPONSE", tenant_id)
                            return
                        if mutated:
                            logger.info(
                                "Redacted PII in model response (tenant=%s, path=%s)",
                                tenant_id,
                                path,
                            )
                            yield ep_pb2.ProcessingResponse(
                                response_body=ep_pb2.BodyResponse(
                                    response=ep_pb2.CommonResponse(
                                        header_mutation=ep_pb2.HeaderMutation(
                                            set_headers=[
                                                make_header(
                                                    "content-length",
                                                    str(len(new_bytes)),
                                                ),
                                                make_header(
                                                    "x-model-armor-response",
                                                    "REDACTED_PII",
                                                ),
                                            ],
                                            remove_headers=["transfer-encoding"],
                                        ),
                                        body_mutation=ep_pb2.BodyMutation(
                                            body=new_bytes
                                        ),
                                    )
                                )
                            )
                        else:
                            yield ep_pb2.ProcessingResponse(
                                response_body=ep_pb2.BodyResponse()
                            )
                    except Exception as exc:  # pylint: disable=broad-except
                        logger.error("Response body inspection failed: %s", exc)
                        if self.fail_open:
                            yield ep_pb2.ProcessingResponse(
                                response_body=ep_pb2.BodyResponse()
                            )
                        else:
                            yield self._block("MODEL_ARMOR_ERROR", "RESPONSE", tenant_id)
                            return

                elif w == "request_trailers":
                    yield ep_pb2.ProcessingResponse(
                        request_trailers=ep_pb2.TrailersResponse()
                    )

                elif w == "response_trailers":
                    yield ep_pb2.ProcessingResponse(
                        response_trailers=ep_pb2.TrailersResponse()
                    )

    return ModelArmorServicer


def main() -> None:
    import grpc  # pylint: disable=import-outside-toplevel
    import ext_proc_pb2 as ep_pb2  # pylint: disable=import-outside-toplevel
    import ext_proc_pb2_grpc as ep_grpc  # pylint: disable=import-outside-toplevel

    project_id = os.environ.get("GCP_PROJECT_ID", "PROJECT_ID_PLACEHOLDER")
    location = os.environ.get("MODEL_ARMOR_LOCATION", "MODEL_ARMOR_LOCATION_PLACEHOLDER")
    template_id = os.environ.get("MODEL_ARMOR_TEMPLATE_ID", "MODEL_ARMOR_TEMPLATE_ID_PLACEHOLDER")
    sdp_deidentify = _env_bool("SDP_DEIDENTIFY_ENABLED", True)
    fail_open = _env_bool("FAIL_OPEN", False)
    inspect_all_turns = _env_bool("INSPECT_ALL_TURNS", False)
    inspect_paths = _parse_inspect_paths()
    port = int(os.environ.get("GRPC_PORT", "9002"))
    max_workers = int(os.environ.get("MAX_WORKERS", "16"))

    client = ModelArmorClient(
        project_id,
        location,
        template_id,
        sdp_deidentify_enabled=sdp_deidentify,
        pool_maxsize=max(32, max_workers * 2),
    )
    servicer_cls = create_servicer_class(ep_pb2, ep_grpc)
    servicer = servicer_cls(
        client,
        fail_open=fail_open,
        inspect_all_turns=inspect_all_turns,
        inspect_paths=inspect_paths,
    )

    srv = grpc.server(futures.ThreadPoolExecutor(max_workers=max_workers))
    ep_grpc.add_ExternalProcessorServicer_to_server(servicer, srv)
    srv.add_insecure_port(f"[::]:{port}")

    def _handle_signal(signum, _frame):
        logger.info("Received signal %s; shutting down gracefully...", signum)
        srv.stop(grace=5)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    logger.info(
        "Model Armor ext_proc gRPC server listening on :%d "
        "(template=%s, location=%s, fail_open=%s, inspect_all_turns=%s)",
        port,
        template_id,
        location,
        fail_open,
        inspect_all_turns,
    )
    srv.start()
    srv.wait_for_termination()


if __name__ == "__main__":
    main()

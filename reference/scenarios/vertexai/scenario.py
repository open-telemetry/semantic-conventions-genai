"""Reference implementation for Vertex AI.

Exercises: chat, chat_streaming
against a mock Vertex AI server, with manual OTel spans.
"""

import os
import warnings
from contextlib import contextmanager
from urllib.parse import urlparse

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import flush_and_shutdown, reference_event_logger, reference_tracer, setup_otel

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]
_SERVER_ADDRESS = urlparse(MOCK_BASE_URL).hostname

# The Vertex AI gapic REST transport defaults to HTTPS. Monkey-patch the
# transport to use plain HTTP so we can talk to the local mock server.
# The preview (automatic function calling) surface goes through v1beta1, so both
# transports need patching.
from google.cloud.aiplatform_v1.services.prediction_service.transports.rest import (  # noqa: E402
    PredictionServiceRestTransport,
)
from google.cloud.aiplatform_v1beta1.services.prediction_service.transports.rest import (  # noqa: E402
    PredictionServiceRestTransport as PredictionServiceRestTransportV1Beta1,
)


def _patch_http(transport_cls):
    original_init = transport_cls.__init__

    def _patched_rest_init(self, **kwargs):
        kwargs.setdefault("url_scheme", "http")
        return original_init(self, **kwargs)

    transport_cls.__init__ = _patched_rest_init


_patch_http(PredictionServiceRestTransport)
_patch_http(PredictionServiceRestTransportV1Beta1)

_reference_tracer = reference_tracer()


@contextmanager
def _patch_automatic_function_calling():
    """Emit execute_tool spans from the SDK's automatic-function-calling dispatch.

    `_MessageResponder.respond_to_model_response` is where the SDK invokes the
    application's callable: the `FunctionCall` (id, name, args) and the callable
    declaration are both in scope, so this is the hook generic instrumentation
    would patch. Wrapping the callable itself would lose the tool call id.
    """
    from vertexai.generative_models import _generative_models

    responder_cls = _generative_models.AutomaticFunctionCallingResponder._MessageResponder
    original = responder_cls.respond_to_model_response

    def traced(declaration, function_call):
        raw_call = function_call.to_dict()
        function = declaration._function

        def instrumented_function(**kwargs):
            tool_span_attributes = {
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": raw_call["name"],
                "gen_ai.tool.type": "function",
            }
            description = declaration._raw_function_declaration.description
            if description:
                tool_span_attributes["gen_ai.tool.description"] = description
            with _reference_tracer.start_as_current_span(
                f"execute_tool {raw_call['name']}", attributes=tool_span_attributes, record_exception=False
            ) as tool_span:
                try:
                    if raw_call.get("id"):
                        tool_span.set_attribute("gen_ai.tool.call.id", raw_call["id"])
                    tool_span.set_attribute("gen_ai.tool.call.arguments", raw_call.get("args") or {})
                    result = function(**kwargs)
                    tool_span.set_attribute("gen_ai.tool.call.result", {"value": result})
                    return result
                except Exception as e:
                    tool_span.set_status(StatusCode.ERROR, str(e))
                    tool_span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
                    reference_event_logger().emit(
                        event_name="gen_ai.execute_tool.exception",
                        severity_number=SeverityNumber.WARN,
                        exception=e,
                    )
                    raise

        return instrumented_function

    def instrumented(self, *, response, **kwargs):
        candidate = response.candidates[0] if response.candidates else None
        calls = {call.name: call for call in (candidate.function_calls if candidate else [])}
        restore = []
        for tool in self._tools or []:
            for name, declaration in tool._callable_functions.items():
                if name not in calls:
                    continue
                restore.append((declaration, declaration._function))
                declaration._function = traced(declaration, calls[name])
        try:
            return original(self, response=response, **kwargs)
        finally:
            for declaration, function in restore:
                declaration._function = function

    responder_cls.respond_to_model_response = instrumented
    try:
        yield
    finally:
        responder_cls.respond_to_model_response = original


# Maps Vertex `Modality` values to the `gen_ai.usage.<modality>.*` suffix.
_MODALITY_MAP = {
    "TEXT": "text",
    "IMAGE": "image",
    "AUDIO": "audio",
}


def _modality_usage_attributes(usage_metadata):
    """Map Vertex per-modality token details to `gen_ai.usage.<modality>.*` attributes."""
    attrs = {}
    for details, suffix in (
        (getattr(usage_metadata, "prompt_tokens_details", None), "input_tokens"),
        (getattr(usage_metadata, "candidates_tokens_details", None), "output_tokens"),
        (getattr(usage_metadata, "cache_tokens_details", None), "cache_read.input_tokens"),
    ):
        for entry in details or []:
            raw = getattr(entry, "modality", None)
            name = getattr(raw, "name", str(raw)).split(".")[-1].upper()
            modality = _MODALITY_MAP.get(name)
            count = getattr(entry, "token_count", None)
            if modality and count:
                attrs[f"gen_ai.usage.{modality}.{suffix}"] = count
    return attrs


def _usage_attributes(um):
    """All `gen_ai.usage.*` attributes derivable from Vertex usage metadata.

    Returned as a dict so the exact same attributes can be set on both the span
    and the inference-details event.
    """
    attrs = {}
    reasoning_tokens = getattr(um, "thoughts_token_count", None) or 0
    cache_read_tokens = getattr(um, "cached_content_token_count", None) or 0
    tool_use_tokens = getattr(um, "tool_use_prompt_token_count", None) or 0
    if um.prompt_token_count:
        attrs["gen_ai.usage.input_tokens"] = um.prompt_token_count + tool_use_tokens
    output_tokens = (um.candidates_token_count or 0) + reasoning_tokens
    if output_tokens:
        attrs["gen_ai.usage.output_tokens"] = output_tokens
    if cache_read_tokens:
        attrs["gen_ai.usage.cache_read.input_tokens"] = cache_read_tokens
    if reasoning_tokens:
        attrs["gen_ai.usage.reasoning.output_tokens"] = reasoning_tokens
    attrs.update(_modality_usage_attributes(um))
    return attrs


_GEMINI_REFUSAL_REASONS = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
        "MODEL_ARMOR",
    }
)
_GEMINI_FAILED_REASONS = frozenset(
    {
        "MALFORMED_FUNCTION_CALL",
        "UNEXPECTED_TOOL_CALL",
        "TOO_MANY_TOOL_CALLS",
        "MALFORMED_RESPONSE",
    }
)
_STATUS_CODE_PRIORITY = (
    "failed",
    "cancelled",
    "refusal",
    "limit_reached",
    "in_progress",
    "tool_call",
    "_OTHER",
    "completed",
)


def _map_finish_reason(reason_name, has_function_call=False):
    if reason_name == "STOP":
        return "tool_call" if has_function_call else "completed"
    if reason_name in ("MAX_TOKENS", "CONTINUATION"):
        return "limit_reached"
    if reason_name in _GEMINI_REFUSAL_REASONS:
        return "refusal"
    if reason_name in _GEMINI_FAILED_REASONS:
        return "failed"
    return "_OTHER"


def _response_error_type(status_code, status_reason):
    """Return the error.type a failed or refused response implies."""
    if status_code in ("failed", "refusal"):
        return status_reason or status_code
    return None


def _set_response_status(span, status_code, status_reason):
    """Set the response status on the span, marking failed or refused responses as errors."""
    if status_code:
        span.set_attribute("gen_ai.response.status_code", status_code)
    if status_reason:
        span.set_attribute("gen_ai.response.status_reason", status_reason)
    error_type = _response_error_type(status_code, status_reason)
    if error_type:
        span.set_status(StatusCode.ERROR, error_type)
        span.set_attribute("error.type", error_type)


def _response_status(response):
    """Map a Vertex AI GenerateContentResponse to (status_code, status_reason)."""
    if response is None:
        return None, None
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        prompt_feedback = getattr(response, "prompt_feedback", None)
        block_reason = getattr(prompt_feedback, "block_reason", None)
        if block_reason:
            reason_name = getattr(block_reason, "name", str(block_reason))
            return "refusal", reason_name
        return None, None
    reasons = []
    codes = []
    for candidate in candidates:
        fr = getattr(candidate, "finish_reason", None)
        if not fr:
            continue
        reason_name = getattr(fr, "name", str(fr))
        if reason_name == "FINISH_REASON_UNSPECIFIED":
            continue
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        has_fc = any(getattr(part, "function_call", None) for part in parts)
        reasons.append(reason_name)
        codes.append(_map_finish_reason(reason_name, has_function_call=has_fc))
    if not codes:
        return None, None
    status_code = next(c for c in _STATUS_CODE_PRIORITY if c in codes)
    status_reason = reasons[0] if len(set(reasons)) == 1 else ",".join(reasons)
    return status_code, status_reason


def _observe_stream_candidates(chunk, finish_reasons_by_index, function_call_indexes, observed_indexes):
    for position, candidate in enumerate(getattr(chunk, "candidates", None) or []):
        index = getattr(candidate, "index", None)
        index = index if index is not None else position
        observed_indexes.add(index)
        parts = getattr(getattr(candidate, "content", None), "parts", None) or []
        if any(getattr(part, "function_call", None) for part in parts):
            function_call_indexes.add(index)
        fr = getattr(candidate, "finish_reason", None)
        reason_name = getattr(fr, "name", str(fr)) if fr else None
        if reason_name and reason_name != "FINISH_REASON_UNSPECIFIED":
            finish_reasons_by_index[index] = reason_name


def _stream_response_status(finish_reasons_by_index, function_call_indexes, observed_indexes):
    """Map streamed candidate outcomes to (status_code, status_reason); unfinished candidates completed at EOF."""
    reasons = []
    codes = []
    for index in sorted(observed_indexes):
        reason_name = finish_reasons_by_index.get(index)
        reasons.append(reason_name or "")
        if reason_name:
            codes.append(_map_finish_reason(reason_name, has_function_call=index in function_call_indexes))
        else:
            codes.append("completed")
    status_code = next((c for c in _STATUS_CODE_PRIORITY if c in codes), None)
    if not any(reasons):
        status_reason = None
    elif len(set(reasons)) == 1:
        status_reason = reasons[0]
    else:
        status_reason = ",".join(reasons)
    return status_code, status_reason


def _emit_inference_event(
    request_model, input_messages, output_messages, response_model, status_code, status_reason, usage, response_id=None
):
    """Emit an inference-details event carrying the same usage attributes as the span."""
    event_attrs = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "gcp.vertex_ai",
        "gen_ai.request.model": request_model,
        "gen_ai.input.messages": input_messages,
        "gen_ai.output.messages": output_messages,
    }
    if response_model:
        event_attrs["gen_ai.response.model"] = response_model
    if response_id:
        event_attrs["gen_ai.response.id"] = response_id
    if status_code:
        event_attrs["gen_ai.response.status_code"] = status_code
    if status_reason:
        event_attrs["gen_ai.response.status_reason"] = status_reason
    error_type = _response_error_type(status_code, status_reason)
    if error_type:
        event_attrs["error.type"] = error_type
    event_attrs.update(usage)
    reference_event_logger().emit(
        event_name="gen_ai.client.inference.operation.details",
        body="Inference operation details",
        attributes=event_attrs,
    )


def _mock_host():
    """Return host:port from MOCK_BASE_URL (strip scheme)."""
    return MOCK_BASE_URL.replace("http://", "").replace("https://", "")


def _init_vertexai():
    """Initialize Vertex AI SDK pointing at the mock server."""
    import vertexai
    from google.auth.credentials import AnonymousCredentials

    vertexai.init(
        project="test-project",
        location="us-central1",
        credentials=AnonymousCredentials(),
        api_endpoint=_mock_host(),
        api_transport="rest",
    )


def run_chat():
    """Scenario: basic chat completion with reference implementation."""
    from vertexai.generative_models import GenerativeModel

    print("  [chat] basic chat completion via Vertex AI (reference implementation)")
    request_model = "gemini-2.0-flash"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        warnings.simplefilter("ignore", UserWarning)
        model = GenerativeModel(request_model)
    prompt_text = "Say hello."
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "gcp.vertex_ai",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        "chat gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            warnings.simplefilter("ignore", UserWarning)
            response = model.generate_content(prompt_text)
        response_model = response.to_dict().get("model_version")
        response_id = response.to_dict().get("response_id")
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if response_model:
            span.set_attribute("gen_ai.response.model", response_model)
        status_code, status_reason = _response_status(response)
        _set_response_status(span, status_code, status_reason)
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)

        input_messages = [{"role": "user", "parts": [{"type": "text", "content": prompt_text}]}]
        output_messages = [
            {
                "role": response.candidates[0].content.role,
                "parts": [{"type": "text", "content": response.text}],
            }
        ]
        _emit_inference_event(
            request_model,
            input_messages,
            output_messages,
            response_model,
            status_code,
            status_reason,
            usage,
            response_id,
        )

        print(f"    -> {response.text[:60]}")


def run_chat_tool_call():
    """Scenario: chat with tool calling with reference implementation."""
    # Automatic function calling lives under `preview` in google-cloud-aiplatform 2.x.
    from vertexai.preview.generative_models import (
        AutomaticFunctionCallingResponder,
        CallableFunctionDeclaration,
        GenerativeModel,
        Tool,
    )

    print("  [chat_tool_call] chat with tool calling via Vertex AI (reference implementation)")
    request_model = "gemini-2.0-flash"

    def get_weather(location: str) -> str:
        """Get the current weather.

        Args:
            location: City name
        """
        return f"Sunny in {location}"

    tool = Tool(function_declarations=[CallableFunctionDeclaration.from_func(get_weather)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        warnings.simplefilter("ignore", UserWarning)
        model = GenerativeModel(request_model)
        responder = AutomaticFunctionCallingResponder(max_automatic_function_calls=1)
        chat = model.start_chat(responder=responder)
    span_attributes_2 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "gcp.vertex_ai",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with (
        _patch_automatic_function_calling(),
        _reference_tracer.start_as_current_span(
            "chat gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes_2
        ) as span,
    ):
        span.set_attribute(
            "gen_ai.tool.definitions",
            [
                {
                    "type": "function",
                    "name": "get_weather",
                    "description": "Get the current weather",
                    "parameters": {
                        "type": "object",
                        "properties": {"location": {"type": "string", "description": "City name"}},
                        "required": ["location"],
                    },
                }
            ],
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            warnings.simplefilter("ignore", UserWarning)
            response = chat.send_message(
                "What's the weather in Seattle?",
                tools=[tool],
            )
        response_model = response.to_dict().get("model_version")
        response_id = response.to_dict().get("response_id")
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if response_model:
            span.set_attribute("gen_ai.response.model", response_model)
        status_code, status_reason = _response_status(response)
        _set_response_status(span, status_code, status_reason)
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)

        tool_call = None
        if response.candidates and response.candidates[0].content.parts:
            part = response.candidates[0].content.parts[0]
            if hasattr(part, "function_call") and part.function_call:
                tool_call = part.function_call
        input_messages = [{"role": "user", "parts": [{"type": "text", "content": "What's the weather in Seattle?"}]}]
        output_messages = [
            {
                "role": response.candidates[0].content.role,
                "parts": (
                    [{"type": "tool_call", "name": tool_call.name, "arguments": dict(tool_call.args)}]
                    if tool_call
                    else [{"type": "text", "content": response.text}]
                ),
            }
        ]
        _emit_inference_event(
            request_model,
            input_messages,
            output_messages,
            response_model,
            status_code,
            status_reason,
            usage,
            response_id,
        )
        print(f"    -> tool_call: {tool_call.name}" if tool_call else f"    -> {response.text[:60]}")


def run_chat_multimodal():
    """Scenario: multimodal (text + image + audio) input, per-modality usage."""
    from vertexai.generative_models import GenerativeModel, Part

    print("  [chat_multimodal] multimodal input chat via Vertex AI (reference implementation)")
    request_model = "gemini-2.0-flash"
    # Payload bytes are ignored by the mock, which only inspects the MIME type.
    blob = b"\x00" * 16
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        warnings.simplefilter("ignore", UserWarning)
        model = GenerativeModel(request_model)
    contents = [
        "Summarize the attached media.",
        Part.from_data(data=blob, mime_type="image/png"),
        Part.from_data(data=blob, mime_type="audio/wav"),
    ]
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "gcp.vertex_ai",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        "chat gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            warnings.simplefilter("ignore", UserWarning)
            response = model.generate_content(contents)
        response_model = response.to_dict().get("model_version")
        response_id = response.to_dict().get("response_id")
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if response_model:
            span.set_attribute("gen_ai.response.model", response_model)
        status_code, status_reason = _response_status(response)
        _set_response_status(span, status_code, status_reason)
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)

        input_messages = [
            {
                "role": "user",
                "parts": [
                    {"type": "text", "content": "Summarize the attached media."},
                    {"type": "blob", "mime_type": "image/png", "modality": "image", "content": blob},
                    {"type": "blob", "mime_type": "audio/wav", "modality": "audio", "content": blob},
                ],
            }
        ]
        output_messages = [
            {"role": response.candidates[0].content.role, "parts": [{"type": "text", "content": response.text}]}
        ]
        _emit_inference_event(
            request_model,
            input_messages,
            output_messages,
            response_model,
            status_code,
            status_reason,
            usage,
            response_id,
        )
        print("    -> multimodal usage captured")


def run_chat_streaming():
    """Scenario: streaming chat completion with reference implementation."""
    from vertexai.generative_models import GenerativeModel

    print("  [chat_streaming] streaming chat completion via Vertex AI (reference implementation)")
    request_model = "gemini-2.0-flash"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        warnings.simplefilter("ignore", UserWarning)
        model = GenerativeModel(request_model)
    text = ""
    last_chunk = None
    span_attributes_3 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "gcp.vertex_ai",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        "chat gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes_3
    ) as span:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            warnings.simplefilter("ignore", UserWarning)
            finish_reasons_by_index = {}
            function_call_indexes = set()
            observed_indexes = set()
            for chunk in model.generate_content("Tell me a joke.", stream=True):
                text += chunk.text
                last_chunk = chunk
                _observe_stream_candidates(chunk, finish_reasons_by_index, function_call_indexes, observed_indexes)
        if last_chunk:
            response_model = last_chunk.to_dict().get("model_version")
            response_id = last_chunk.to_dict().get("response_id")
            if response_id:
                span.set_attribute("gen_ai.response.id", response_id)
            if response_model:
                span.set_attribute("gen_ai.response.model", response_model)
        if observed_indexes:
            status_code, status_reason = _stream_response_status(
                finish_reasons_by_index, function_call_indexes, observed_indexes
            )
        else:
            status_code, status_reason = _response_status(last_chunk)
        _set_response_status(span, status_code, status_reason)
        if last_chunk and hasattr(last_chunk, "usage_metadata") and last_chunk.usage_metadata:
            if last_chunk.usage_metadata.prompt_token_count:
                span.set_attribute("gen_ai.usage.input_tokens", last_chunk.usage_metadata.prompt_token_count)
            if last_chunk.usage_metadata.candidates_token_count:
                span.set_attribute("gen_ai.usage.output_tokens", last_chunk.usage_metadata.candidates_token_count)
        print(f"    -> {text[:60]}")


def main():
    print("=== Reference Implementation: Vertex AI ===")

    tp, lp, mp = setup_otel()
    # NO instrument() call - reference implementation only
    _init_vertexai()

    run_chat()
    run_chat_tool_call()
    run_chat_multimodal()
    run_chat_streaming()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()

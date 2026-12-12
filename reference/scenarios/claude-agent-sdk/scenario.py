"""Reference implementation for Claude Agent SDK."""

import os

from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import flush_and_shutdown, reference_tracer, setup_otel

_STOP_REASON_TO_STATUS_CODE = {
    "end_turn": "completed",
    "stop_sequence": "completed",
    "tool_use": "tool_call",
    "max_tokens": "limit_reached",
    "model_context_window_exceeded": "limit_reached",
    "pause_turn": "limit_reached",
    "refusal": "refusal",
}

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MOCK_CLI_PATH = os.path.join(
    _SCRIPT_DIR,
    "mock_cli.cmd" if os.name == "nt" else "mock_cli.py",
)

_reference_tracer = reference_tracer()


async def run_agent_query_reference():
    """Scenario: basic agent query via mock CLI with reference implementation."""
    from claude_agent_sdk import (
        AssistantMessage,
        ClaudeAgentOptions,
        ResultMessage,
        TextBlock,
        query,
    )

    print("  [agent_query] basic query via mock CLI (reference implementation)")

    if os.name != "nt":
        os.chmod(MOCK_CLI_PATH, os.stat(MOCK_CLI_PATH).st_mode | 0o111)
    os.environ["CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK"] = "1"

    options = ClaudeAgentOptions(
        cli_path=MOCK_CLI_PATH,
        max_turns=1,
        permission_mode="bypassPermissions",
    )

    prompt_text = "Say hello."
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "anthropic",
    }
    with _reference_tracer.start_as_current_span("chat", kind=SpanKind.CLIENT, attributes=span_attributes) as span:
        span.set_attribute(
            "gen_ai.input.messages", [{"role": "user", "parts": [{"type": "text", "content": prompt_text}]}]
        )
        output_text = ""
        response_model = None
        response_id = None
        finish_reason = None
        input_tokens = None
        output_tokens = None
        async for message in query(prompt=prompt_text, options=options):
            if isinstance(message, AssistantMessage):
                response_model = response_model or getattr(message, "model", None)
                response_id = response_id or getattr(message, "message_id", None)
                finish_reason = finish_reason or getattr(message, "stop_reason", None)
                msg_usage = getattr(message, "usage", None)
                if msg_usage is not None and input_tokens is None:
                    input_tokens = msg_usage.get("input_tokens")
                    output_tokens = msg_usage.get("output_tokens")
                for block in message.content:
                    if isinstance(block, TextBlock):
                        output_text += block.text
                        print(f"    -> {block.text[:60]}")
            elif isinstance(message, ResultMessage):
                finish_reason = finish_reason or getattr(message, "stop_reason", None)
                msg_usage = getattr(message, "usage", None)
                if msg_usage is not None and input_tokens is None:
                    input_tokens = msg_usage.get("input_tokens")
                    output_tokens = msg_usage.get("output_tokens")
                print(f"    -> result: turns={message.num_turns}")
        if response_model:
            span.set_attribute("gen_ai.response.model", response_model)
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if finish_reason is not None:
            status_reason = str(finish_reason)
            status_code = _STOP_REASON_TO_STATUS_CODE.get(status_reason, "_OTHER")
            span.set_attribute("gen_ai.response.status_code", status_code)
            span.set_attribute("gen_ai.response.status_reason", status_reason)
            if status_code == "failed" or (status_code == "refusal" and not output_text):
                span.set_status(StatusCode.ERROR, status_reason)
                span.set_attribute("error.type", status_reason)
        if input_tokens is not None:
            span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
        if output_tokens is not None:
            span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
        if output_text:
            span.set_attribute(
                "gen_ai.output.messages",
                [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": output_text}],
                    }
                ],
            )


def main():
    import anyio

    print("=== Reference Implementation: Claude Agent SDK ===")

    tp, lp, mp = setup_otel()

    anyio.run(run_agent_query_reference)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()

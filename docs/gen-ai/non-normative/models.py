"""
GenAI messages Python models.

Defines Python models for system instructions, input/output messages, tool
definitions, retrieval documents, and memory records. These models are
provided for reference only.

Running this script regenerates the JSON schemas committed under
`model/gen-ai/gen-ai-*.json`.

Dependencies and their locked versions are declared in the sibling
`pyproject.toml` / `uv.lock`, so the generation is reproducible.

Run with:

    cd docs/gen-ai/non-normative && uv run models.py [output_dir]

or, from the repo root, `make generate-json-schemas`.
"""

from __future__ import annotations

import argparse
import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, List, Literal, Optional, Union, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
    RootModel,
)
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue
from pydantic_core import core_schema


# --------------------------------------------------------------------------
# Common message-part models
# --------------------------------------------------------------------------


class TextPart(BaseModel):
    """
    Represents text content sent to or received from the model.
    """

    type: Literal["text"] = Field(
        description="The type of the content captured in this part."
    )
    content: Optional[str] = Field(
        default=None,
        description="Text content sent to or received from the model.",
    )

    model_config = ConfigDict(extra="allow")


class ToolCallRequestPart(BaseModel):
    """
    Represents a tool call requested by the model.
    """

    type: Literal["tool_call"] = Field(
        description="The type of the content captured in this part."
    )
    id: Optional[str] = Field(
        default=None, description="Unique identifier for the tool call."
    )
    name: Optional[str] = Field(
        default=None, description="Name of the tool."
    )
    arguments: Any = Field(default=None, description="Arguments for the tool call.")

    model_config = ConfigDict(extra="allow")


class ToolCallResponsePart(BaseModel):
    """
    Represents a tool call result sent to the model.
    """

    type: Literal["tool_call_response"] = Field(
        description="The type of the content captured in this part."
    )
    id: Optional[str] = Field(default=None, description="Unique tool call identifier.")
    response: Any = Field(default=None, description="Tool call response.")

    model_config = ConfigDict(extra="allow")


def _not_known_types(known: Any) -> dict[str, Any]:
    """Build a `{"not": {"enum": [...]}}` schema constraint from Literal `type` fields in `known`."""
    models = get_args(known) or (known,)
    return {
        "not": {
            "enum": [
                get_args(m.model_fields["type"].annotation)[0] for m in models
            ]
        }
    }


class OtherServerToolCall(BaseModel):
    """
    Represents a server tool call with a type that semantic conventions don't
    document. See
    [Undocumented types](/docs/README.md#undocumented-types).
    """

    type: Literal["_OTHER"] = Field(
        description="Set to `_OTHER` for a server tool type that semantic conventions don't document."
    )
    type_original: str = Field(
        description="The value the provider uses on the wire to discriminate the call block, for example `server_tool_use`, or the fully qualified name of the object's type when no such value is available.",
    )

    model_config = ConfigDict(extra="allow")


class OtherServerToolCallResponse(BaseModel):
    """
    Represents a server tool call response with a type that semantic
    conventions don't document. See
    [Undocumented types](/docs/README.md#undocumented-types).
    """

    type: Literal["_OTHER"] = Field(
        description="Set to `_OTHER` for a server tool type that semantic conventions don't document."
    )
    type_original: str = Field(
        description="The value the provider uses on the wire to discriminate the result block, for example `web_search_tool_result`, or the fully qualified name of the object's type when no such value is available.",
    )

    model_config = ConfigDict(extra="allow")


class GenericServerToolCall(BaseModel):
    """
    Fallback for consumers when a server tool call has a `type` not defined by
    this version of semantic conventions, such as a custom server tool type
    documented by provider semantic conventions or a type added in a newer
    version.
    """

    type: str = Field(
        description=(
            "Type identifier for the server tool call. "
            "Custom server tool types documented by provider semantic conventions SHOULD prefix "
            "the value with `gen_ai.provider.name` (for example `openai.code_interpreter`)."
        ),
        json_schema_extra=_not_known_types(OtherServerToolCall),
    )

    model_config = ConfigDict(extra="allow")


class GenericServerToolCallResponse(BaseModel):
    """
    Fallback for consumers when a server tool call response has a `type` not
    defined by this version of semantic conventions, such as a custom server
    tool type documented by provider semantic conventions or a type added in a
    newer version.
    """

    type: str = Field(
        description=(
            "Type identifier for the server tool call response. "
            "Custom server tool types documented by provider semantic conventions SHOULD prefix "
            "the value with `gen_ai.provider.name` (for example `openai.code_interpreter`)."
        ),
        json_schema_extra=_not_known_types(OtherServerToolCallResponse),
    )

    model_config = ConfigDict(extra="allow")


# Polymorphic server tool call / response unions. Add concrete server tool
# types (e.g. web search, code interpreter) here as they are modeled.
ServerToolCall = Union[OtherServerToolCall, GenericServerToolCall]

ServerToolCallResponse = Union[OtherServerToolCallResponse, GenericServerToolCallResponse]


class ServerToolCallPart(BaseModel):
    """Represents a server-side tool call invocation. Server tool calls are executed by the model provider on the server side rather than by the client application. Provider-specific tools (e.g., code_interpreter, web_search) can have well-defined schemas defined by the respective providers."""

    type: Literal["server_tool_call"] = Field(
        description="The type of the content captured in this part."
    )
    id: Optional[str] = Field(
        default=None, description="Unique identifier for the server tool call."
    )
    name: Optional[str] = Field(
        default=None, description="Name of the server tool."
    )
    server_tool_call: Optional[ServerToolCall] = Field(
        default=None,
        description="Polymorphic server tool call details with type discriminator. The structure varies based on the tool type.",
    )

    model_config = ConfigDict(extra="allow")


class ServerToolCallResponsePart(BaseModel):
    """Represents a server-side tool call response. Contains the outcome and details of a server tool execution. Provider-specific tools (e.g., code_interpreter, web_search) can have well-defined response schemas defined by the respective providers."""

    type: Literal["server_tool_call_response"] = Field(
        description="The type of the content captured in this part."
    )
    id: Optional[str] = Field(
        default=None,
        description="Unique server tool call identifier matching the original call.",
    )
    server_tool_call_response: Optional[ServerToolCallResponse] = Field(
        default=None,
        description="Polymorphic server tool call response with type discriminator. The structure varies based on the tool type.",
    )

    model_config = ConfigDict(extra="allow")


class Modality(StrEnum):
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    DOCUMENT = "document"


class ReasoningPart(BaseModel):
    """
    Represents reasoning/thinking content received from the model.
    Encrypted or redacted reasoning that only the provider can decrypt, such as Anthropic
    `redacted_thinking.data`, Amazon Bedrock `reasoningContent.redactedContent`,
    OpenAI Responses `reasoning.encrypted_content` or Gemini `thoughtSignature`,
    SHOULD NOT be recorded in `content`.
    When a provider returns only encrypted reasoning, instrumentations MAY record
    a reasoning part without `content` to show that reasoning was received.
    """

    type: Literal["reasoning"] = Field(
        description="The type of the content captured in this part."
    )
    content: Optional[str] = Field(
        default=None,
        description="Reasoning/thinking text received from the model. It SHOULD NOT contain encrypted or redacted reasoning.",
    )

    model_config = ConfigDict(extra="allow")


class CompactionPart(BaseModel):
    """
    Represents compacted conversation state sent to or received from the model.
    """

    type: Literal["compaction"] = Field(
        description="The type of the content captured in this part."
    )
    id: Optional[str] = Field(
        default=None,
        description="Provider-assigned identifier for the compaction item or block.",
    )
    content: Optional[str] = Field(
        default=None,
        description="The unencrypted compacted conversation summary, when available.",
    )

    model_config = ConfigDict(extra="allow")


class TranscriptionPart(BaseModel):
    """Represents a text transcript of spoken audio, captured as a standalone part."""

    type: Literal["transcription"] = Field(
        description="The type of the content captured in this part."
    )
    content: Optional[str] = Field(
        default=None,
        description="The text transcript of spoken audio. For input audio this is the transcription of the user's speech; for output audio it is the transcript of the model's spoken response.",
    )

    model_config = ConfigDict(extra="allow")


class BlobPart(BaseModel):
    """Represents blob binary data sent inline to the model"""

    type: Literal["blob"] = Field(
        description="The type of the content captured in this part."
    )
    mime_type: Optional[str] = Field(
        default=None, description="The IANA MIME type of the attached data."
    )
    modality: Union[Modality, str, None] = Field(
        default=None,
        description="The general modality of the data if it is known. Instrumentations SHOULD also set the `mime_type` field if the specific type is known.",
    )
    content: Optional[bytes] = Field(
        default=None,
        description="Raw bytes of the attached data. Instrumentations MAY omit it, for example to avoid recording large binary payloads inline.",
    )

    model_config = ConfigDict(extra="allow")


class FilePart(BaseModel):
    """Represents an external referenced file sent to the model by file id"""

    type: Literal["file"] = Field(
        description="The type of the content captured in this part."
    )
    mime_type: Optional[str] = Field(
        default=None, description="The IANA MIME type of the attached data."
    )
    modality: Union[Modality, str, None] = Field(
        default=None,
        description="The general modality of the data if it is known. Instrumentations SHOULD also set the `mime_type` field if the specific type is known.",
    )
    file_id: Optional[str] = Field(
        default=None,
        description="An identifier referencing a file that was pre-uploaded to the provider.",
    )

    model_config = ConfigDict(extra="allow")


class UriPart(BaseModel):
    """Represents an external referenced file sent to the model by URI"""

    type: Literal["uri"] = Field(
        description="The type of the content captured in this part."
    )
    mime_type: Optional[str] = Field(
        default=None, description="The IANA MIME type of the attached data."
    )
    modality: Union[Modality, str, None] = Field(
        default=None,
        description="The general modality of the data if it is known. Instrumentations SHOULD also set the `mime_type` field if the specific type is known.",
    )
    uri: Optional[str] = Field(
        default=None,
        description=(
            "A URI referencing attached data. It should not be a base64 data URL, "
            "which should use the `blob` part instead. The URI may use a scheme known to "
            "the provider api (e.g. `gs://bucket/object.png`), or be a publicly accessible location."
        ),
    )

    model_config = ConfigDict(extra="allow")


class OtherPart(BaseModel):
    """
    Represents a message part that semantic conventions don't document. See
    [Undocumented types](/docs/README.md#undocumented-types).
    """

    type: Literal["_OTHER"] = Field(
        description="Set to `_OTHER` for a part type that semantic conventions don't document."
    )
    type_original: str = Field(
        description="The value the provider uses on the wire to discriminate the part, for example `search_result`, or the fully qualified name of the object's type when no such value is available.",
    )

    model_config = ConfigDict(extra="allow")


KnownMessagePart = Union[
    TextPart,
    ToolCallRequestPart,
    ToolCallResponsePart,
    ServerToolCallPart,
    ServerToolCallResponsePart,
    BlobPart,
    FilePart,
    UriPart,
    TranscriptionPart,
    ReasoningPart,
    CompactionPart,
    OtherPart,
    # Add other message part types here as needed,
    # e.g. structured output, hosted tool call, etc.
]


class GenericPart(BaseModel):
    """
    Fallback for consumers when a message part has a `type` not defined by this
    version of semantic conventions, such as a custom part documented by
    provider semantic conventions or a part type added in a newer version.
    Consumers SHOULD expect parts with `type` values they don't recognize.
    """

    type: str = Field(
        description=(
            "The type of the content captured in this part. "
            "Custom parts documented by provider semantic conventions SHOULD prefix "
            "the value with `gen_ai.provider.name` (for example `anthropic.search_result`)."
        ),
        json_schema_extra=_not_known_types(KnownMessagePart),
    )

    model_config = ConfigDict(extra="allow")


# This Union without discriminator will generate anyOf in JSON schema
MessagePart = Union[
    KnownMessagePart,
    GenericPart,  # Catch-all for any other type
]

# System instructions are modeled as their own list of parts, independent of
# the input/output message parts. TextPart is the only member today;
# add other system instruction part types once there is an existing
# provider with non-text system instructions.
class GenericSystemInstructionPart(GenericPart):
    __doc__ = GenericPart.__doc__

    type: str = Field(
        description=GenericPart.model_fields["type"].description,
        json_schema_extra=_not_known_types(Union[TextPart, OtherPart]),
    )


SystemInstructionPart = Union[
    TextPart,
    OtherPart,
    GenericSystemInstructionPart,  # Catch-all for any other type
    # Add other message part types here as needed
]


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ChatMessage(BaseModel):
    role: Union[Role, str, None] = Field(
        default=None,
        description=(
            "Role of the entity that created the message. "
            "Instrumentations SHOULD record the role supplied by the application or provider API, "
            "including on messages that contain tool call responses, "
            "and SHOULD NOT set a role when the API does not supply one."
        ),
    )
    parts: Optional[List[MessagePart]] = Field(
        default=None,
        description="List of message parts that make up the message content.",
    )
    name: Optional[str] = Field(
        default=None, description="The name of the participant."
    )

    model_config = ConfigDict(extra="allow")


# --------------------------------------------------------------------------
# `gen_ai.input.messages` model
# --------------------------------------------------------------------------


class InputMessages(RootModel[List[ChatMessage]]):
    """
    Represents the list of input messages sent to the model.
    """

    pass


# --------------------------------------------------------------------------
# `gen_ai.output.messages` model
# --------------------------------------------------------------------------


class FinishReason(StrEnum):
    """
    Represents the reason for finishing the generation.
    """

    STOP = "stop"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    TOOL_CALL = "tool_call"
    COMPACTION = "compaction"
    ERROR = "error"


class OutputMessage(ChatMessage):
    """
    Represents an output message generated by the model or agent. The output message captures
    specific response (choice, candidate).
    """

    finish_reason: Optional[Union[FinishReason, str]] = Field(
        default=None,
        description=(
            "Deprecated: report finish reasons in `gen_ai.response.finish_reasons` instead. "
            "Reason for finishing the generation."
        ),
        deprecated=True,
    )


class OutputMessages(RootModel[List[OutputMessage]]):
    """
    Represents the list of output messages generated by the model or agent.
    """

    pass


# --------------------------------------------------------------------------
# `gen_ai.system_instructions` model
# --------------------------------------------------------------------------


class SystemInstructions(RootModel[List[SystemInstructionPart]]):
    """
    Represents the system instructions provided to the model.
    """

    pass


# --------------------------------------------------------------------------
# `gen_ai.tool.definitions` model
# --------------------------------------------------------------------------


class JsonSchemaDraft7:
    """Metadata for Pydantic: exported JSON Schema references draft-07; core validation stays permissive."""

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source_type: Any, handler: GetCoreSchemaHandler
    ):
        return core_schema.any_schema()

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema_obj, handler: GetJsonSchemaHandler
    ):
        # Single-branch anyOf avoids a top-level $ref so Pydantic does not resolve the external meta-schema URL as #/defs.
        return {"anyOf": [{"$ref": "http://json-schema.org/draft-07/schema#"}]}


# Runtime values are plain dicts (JSON object); type checkers see dict[str, Any]. JsonSchemaDraft7 only customizes JSON Schema export.
JsonSchemaDraft7Dict = Annotated[dict[str, Any], JsonSchemaDraft7]


class FunctionToolDefinition(BaseModel):
    """
    Represents a tool definition in the form of a function.
    """

    type: Literal["function"] = Field(description="The type of the tool.")
    name: Optional[str] = Field(default=None, description="The name of the tool.")
    description: Optional[str] = Field(
        default=None,
        description="The description of the tool.",
    )
    parameters: Optional[JsonSchemaDraft7Dict] = Field(
        default=None,
        description=(
            "JSON Schema document describing the parameters accepted by the tool. "
            "The value MUST conform to JSON Schema draft-07."
        ),
    )

    model_config = ConfigDict(extra="allow")


class OtherToolDefinition(BaseModel):
    """
    Represents a tool definition with a type that semantic conventions don't
    document. See
    [Undocumented types](/docs/README.md#undocumented-types).
    """

    type: Literal["_OTHER"] = Field(
        description="Set to `_OTHER` for a tool type that semantic conventions don't document."
    )
    type_original: str = Field(
        description="The value the provider uses on the wire to discriminate the tool, for example `web_search_20250305`, or the fully qualified name of the object's type when no such value is available.",
    )

    model_config = ConfigDict(extra="allow")


KnownToolDefinition = Union[
    FunctionToolDefinition,
    OtherToolDefinition,
    # Add other tool definition types here as needed,
    # e.g. file search, code interpreter, etc
]


class GenericToolDefinition(BaseModel):
    """
    Fallback for consumers when a tool definition has a `type` not defined by
    this version of semantic conventions, such as a custom tool type documented
    by provider semantic conventions or a tool type added in a newer version.
    """

    type: str = Field(
        description=(
            "The type of the tool. "
            "Custom tool types documented by provider semantic conventions SHOULD prefix "
            "the value with `gen_ai.provider.name` (for example `anthropic.web_search_20250305`)."
        ),
        json_schema_extra=_not_known_types(KnownToolDefinition),
    )
    name: Optional[str] = Field(default=None, description="The name of the tool.")

    model_config = ConfigDict(extra="allow")


ToolDefinition = Union[
    KnownToolDefinition,
    GenericToolDefinition,  # Catch-all for any other type
]


class ToolDefinitions(RootModel[List[ToolDefinition]]):
    """
    Represents the list of tool definitions available to the GenAI agent or model.
    """

    pass


# --------------------------------------------------------------------------
# `gen_ai.retrieval.documents` model
# --------------------------------------------------------------------------


class RetrievalDocument(BaseModel):
    """
    Represents a single document retrieved from a vector database or search system.
    """

    id: str | None = Field(
        default=None, description="A unique identifier for the document."
    )
    score: float | None = Field(
        default=None, description="The relevance score of the document."
    )

    model_config = ConfigDict(
        extra="allow"
    )  # Allows additional properties like content, metadata, title, uri, etc.


class RetrievalDocuments(RootModel[List[RetrievalDocument]]):
    """
    Represents the list of documents retrieved from a vector database or search system.
    """

    pass


# --------------------------------------------------------------------------
# `gen_ai.memory.records` model
# --------------------------------------------------------------------------


class MemoryRecord(BaseModel):
    """
    Represents a single memory record stored in or retrieved from a memory store.
    """

    content: Any = Field(
        default=None, description="The content of the memory record."
    )
    id: Optional[str] = Field(
        default=None, description="A unique identifier for the memory record."
    )
    metadata: Optional[dict[str, Any]] = Field(
        default=None,
        description="Provider-specific metadata associated with the memory record.",
    )
    score: Optional[float] = Field(
        default=None,
        description="The relevance score of the memory record when populated on search results.",
    )

    model_config = ConfigDict(extra="allow")


class MemoryRecords(RootModel[List[MemoryRecord]]):
    """
    Represents the list of memory records stored in or retrieved from a memory store.
    """

    pass


# --------------------------------------------------------------------------
# `gen_ai.tool.call.arguments` and `gen_ai.tool.call.result` models
# --------------------------------------------------------------------------


class ToolCallArguments(RootModel[dict[str, Any]]):
    """
    Represents object-like arguments passed to a tool call.
    """

    pass


class AnyValue(RootModel[Any]):
    """
    A value convertible to [OpenTelemetry AnyValue](https://opentelemetry.io/docs/specs/otel/common/#anyvalue).
    """

    pass


class ToolCallResult(BaseModel):
    """
    The result returned by a tool call.
    """

    value: Optional[AnyValue] = Field(
        default=None,
        description=(
            "The whole tool call result, or the structured data returned alongside `parts`. "
            "If the instrumented library represents tool call results only as strings or content blocks, "
            "instrumentations SHOULD do the best effort to deserialize a string result and otherwise record "
            "it as is. Otherwise, instrumentations SHOULD NOT deserialize string results. "
            "Text content blocks are recorded in `parts` without deserializing."
        ),
    )
    parts: Optional[List[MessagePart]] = Field(
        default=None,
        description=(
            "The whole tool call result, or the content returned alongside `value`, as message parts. "
            "Instrumentations SHOULD set it only when the instrumented library supports content blocks "
            "in a tool call result, and SHOULD NOT parse other results into parts."
        ),
    )

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={"anyOf": [{"required": ["value"]}, {"required": ["parts"]}]},
    )


# --------------------------------------------------------------------------
# `gen_ai.prompt.variables` model
# --------------------------------------------------------------------------


class PromptVariables(RootModel[dict[str, Any]]):
    """
    Represents object-like variables passed to a prompt template.
    """

    pass


# --------------------------------------------------------------------------
# Schema generation entry point
# --------------------------------------------------------------------------

# Maps committed JSON file name (under model/gen-ai/) -> root model class.
SCHEMAS: dict[str, type[BaseModel]] = {
    "gen-ai-input-messages.json": InputMessages,
    "gen-ai-output-messages.json": OutputMessages,
    "gen-ai-prompt-variables.json": PromptVariables,
    "gen-ai-system-instructions.json": SystemInstructions,
    "gen-ai-tool-definitions.json": ToolDefinitions,
    "gen-ai-tool-call-arguments.json": ToolCallArguments,
    "gen-ai-tool-call-result.json": ToolCallResult,
    "gen-ai-retrieval-documents.json": RetrievalDocuments,
    "gen-ai-memory-records.json": MemoryRecords,
}


class NonNullableOptionalJsonSchema(GenerateJsonSchema):
    """
    Emits `Optional[...] = Field(default=None)` fields as non-required and
    non-nullable.
    """

    def nullable_schema(self, schema: core_schema.NullableSchema) -> JsonSchemaValue:
        return self.generate_inner(schema["schema"])

    def default_schema(
        self, schema: core_schema.WithDefaultSchema
    ) -> JsonSchemaValue:
        json_schema = super().default_schema(schema)
        if "default" in json_schema and json_schema["default"] is None:
            del json_schema["default"]
        return json_schema


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Regenerate the JSON schemas from the pydantic models."
    )
    parser.add_argument(
        "output_dir",
        type=Path,
        nargs="?",
        default=Path(__file__).resolve().parents[3] / "model" / "gen-ai",
        help="Directory where the JSON schema files will be written. Defaults to repo_root/model/gen-ai.",
    )
    args = parser.parse_args()

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    repo_root = Path(__file__).resolve().parents[3]

    for filename, model in SCHEMAS.items():
        target = output_dir / filename
        with target.open("w", encoding="utf-8", newline="\n") as f:
            json.dump(
                model.model_json_schema(schema_generator=NonNullableOptionalJsonSchema),
                f,
                indent=4,
            )
            f.write("\n")
        try:
            print(f"wrote {target.relative_to(repo_root)}")
        except ValueError:
            print(f"wrote {target}")


if __name__ == "__main__":
    main()

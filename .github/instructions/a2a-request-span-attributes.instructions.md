---
applyTo: "model/a2a/**,reference/scenarios/a2a-python/**"
---

# A2A request span attributes

- Set `error.type` for failed A2A requests using the returned `google.rpc.ErrorInfo.reason` with domain `a2a-protocol.org` when available, regardless of binding. Otherwise use the JSON-RPC error code or applicable binding status code as a string, or the exception's canonical name if it occurred without a protocol error response. Do not infer an A2A reason from a transport status alone.

- A2A client span metadata comes from the Agent Card interface actually selected for the request: use its `protocol_version` for `a2a.protocol.version` and the host and port of its `url` for `server.address` and `server.port` when recording them. Neither card order nor the card-discovery URL identifies the selected interface.

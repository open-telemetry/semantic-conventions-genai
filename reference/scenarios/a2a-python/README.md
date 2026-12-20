# a2a-python

The A2A Python SDK sends requests to remote agents and serves agent requests.
Client spans wrap the SDK operation and stream consumption, excluding client
creation, context entry, and cleanup.

The scenario uses the task ID returned by `SendMessage` to call `GetTask` in a separate
trace. Both operations record the same `gen_ai.task.id`.

The client and server record `Message.referenceTaskIds` on `SendMessage`
as `gen_ai.request.reference_task_ids`. Polling with `GetTask` does not
carry those references forward. A follow-up on the HTTP server references
the previous task and receives a direct message reply, so the span has
references but no `gen_ai.task.id`. When a message targets a missing task,
the server records `Message.taskId` separately from the references even
though the response contains only a `TASK_NOT_FOUND` error.

For gRPC, a unary server interceptor starts the RPC span. The SDK's
`GrpcHandler.SendMessage` records the request's references and the returned
task ID on that same span, preserving the fully qualified RPC method name.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| SendMessage | Yes, sends a message to an agent | Implemented |
| SendStreamingMessage | Yes, streams an agent response | Implemented |
| GetTask | Yes, retrieves an agent task | Implemented |
| Server request handling | Yes, handles A2A requests | Implemented with standalone and enriched HTTP and gRPC server spans |
| invoke_agent | No, owned by the agent framework | Not instrumentable |

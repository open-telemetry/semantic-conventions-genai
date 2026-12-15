# a2a-python

The A2A Python SDK sends and handles Agent2Agent requests. The scenario
uses the task ID returned by `SendMessage` to call `GetTask` in a separate
trace. Both operations record the same `gen_ai.task.id`.

The client and server record `Message.referenceTaskIds` on `SendMessage`
as `gen_ai.request.reference_task_ids`. Polling with `GetTask` does not
carry those references forward. A follow-up on the HTTP server references
the previous task and receives a direct message reply, so the span has
references but no `gen_ai.task.id`. When a message targets a missing task,
the server records `Message.taskId` separately from the references even
though the response contains only a `TASK_NOT_FOUND` error.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| A2A client | Yes — send, stream and poll | ✅ Implemented |
| A2A server | Yes — standalone or on the HTTP server span | ✅ Implemented |
| invoke_agent | No — owned by the agent framework | ➖ Not instrumentable |

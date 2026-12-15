# a2a-python

The A2A Python SDK sends and handles Agent2Agent requests. The scenario
uses the task ID returned by `SendMessage` to call `GetTask` in a separate
trace. Both operations record the same `gen_ai.task.id`.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| A2A client | Yes — send, stream and poll | ✅ Implemented |
| A2A server | Yes — standalone or on the HTTP server span | ✅ Implemented |
| invoke_agent | No — owned by the agent framework | ➖ Not instrumentable |

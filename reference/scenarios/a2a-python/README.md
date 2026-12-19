# a2a-python

The A2A Python SDK sends requests to remote agents and serves agent requests.
Client spans wrap the SDK operation and stream consumption, excluding client
creation, context entry, and cleanup.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| SendMessage | Yes, sends a message to an agent | Implemented |
| SendStreamingMessage | Yes, streams an agent response | Implemented |
| GetTask | Yes, retrieves an agent task | Implemented |
| Server request handling | Yes, handles A2A requests | Implemented with standalone and enriched HTTP server spans |

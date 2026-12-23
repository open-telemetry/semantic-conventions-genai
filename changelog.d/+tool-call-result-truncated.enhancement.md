Add `gen_ai.tool.call.result_truncated` to `gen_ai.execute_tool` spans and the `gen_ai.execute_tool.transfer`, `gen_ai.execute_tool.load_skill`, `gen_ai.execute_tool.read_skill_resource`, and `gen_ai.execute_tool.command` refinements to indicate that the recorded `gen_ai.tool.call.result` was truncated by instrumentation.

This attribute describes the recorded content only. It does not indicate tool-call success or failure and is not evidence about external effects; a consumer MUST NOT infer the completion, absence, or reversal of an external effect from it.

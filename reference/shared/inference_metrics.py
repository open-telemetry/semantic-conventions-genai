"""Shared delegation-lineage context and roll-up token metric assertions for reference scenarios."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from opentelemetry import context
from opentelemetry.sdk.metrics import Counter
from opentelemetry.sdk.metrics.export import AggregationTemporality, InMemoryMetricReader

# Shared non-opaque keys so independent instrumentations in the same process
# (e.g. an agent framework and a model client) can read the active agent and
# delegation lineage from OpenTelemetry Context without sharing a private key.
_AGENT_NAME_KEY = "gen_ai.agent.name"
_AGENT_LINEAGE_KEY = "gen_ai.agent.lineage"


def current_agent_name() -> str | None:
    """Return the active agent name from OpenTelemetry Context, if any."""
    value = context.get_value(_AGENT_NAME_KEY)
    return value if isinstance(value, str) else None


def current_agent_lineage() -> frozenset[str]:
    """Return the active delegation lineage from OpenTelemetry Context."""
    value = context.get_value(_AGENT_LINEAGE_KEY)
    return value if isinstance(value, frozenset) else frozenset()


@contextmanager
def agent_lineage_scope(agent_name: str, *, inherited: frozenset[str] | None = None) -> Iterator[None]:
    """Attach `agent_name` and its delegation lineage to OpenTelemetry Context.

    Pass `inherited` for `pass_control` transfers where the source agent ended
    before the target started.
    """
    base = current_agent_lineage() if inherited is None else inherited
    ctx = context.set_value(_AGENT_NAME_KEY, agent_name)
    ctx = context.set_value(_AGENT_LINEAGE_KEY, base | {agent_name}, context=ctx)
    token = context.attach(ctx)
    try:
        yield
    finally:
        context.detach(token)


@dataclass(frozen=True)
class TokenPair:
    """Input and output token totals for a single counter family."""

    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class AgentTokenCounts:
    """Own-spend and roll-up token totals observed for one agent."""

    own: TokenPair = TokenPair()
    rollup: TokenPair = TokenPair()


@dataclass(frozen=True)
class AgentNode:
    """Expected delegation structure for asserting own vs roll-up token counters."""

    name: str
    delegates: tuple["AgentNode", ...] = ()
    handed_off_to: "AgentNode | None" = None

    def children(self) -> tuple["AgentNode", ...]:
        return self.delegates + ((self.handed_off_to,) if self.handed_off_to is not None else ())


def new_delta_counter_reader() -> InMemoryMetricReader:
    """Return an in-memory reader whose Counter reads reset after each collection."""
    return InMemoryMetricReader(preferred_temporality={Counter: AggregationTemporality.DELTA})


_USAGE_METRIC_NAMES = {
    "gen_ai.client.inference.usage.input_tokens",
    "gen_ai.client.inference.usage.output_tokens",
    "gen_ai.client.inference.usage.rollup.input_tokens",
    "gen_ai.client.inference.usage.rollup.output_tokens",
}


def _collect_agent_token_counts(reader: InMemoryMetricReader) -> dict[str, AgentTokenCounts]:
    """Collect summed own and roll-up input/output token counts keyed by `gen_ai.agent.name`."""
    counts: dict[str, AgentTokenCounts] = {}
    data = reader.get_metrics_data()
    if data is None:
        return counts
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                if metric.name not in _USAGE_METRIC_NAMES:
                    continue
                for point in metric.data.data_points:
                    agent = point.attributes.get("gen_ai.agent.name")
                    if not isinstance(agent, str):
                        continue
                    value = int(point.value)
                    cur = counts.get(agent, AgentTokenCounts())
                    if metric.name == "gen_ai.client.inference.usage.input_tokens":
                        counts[agent] = AgentTokenCounts(
                            own=TokenPair(cur.own.input_tokens + value, cur.own.output_tokens),
                            rollup=cur.rollup,
                        )
                    elif metric.name == "gen_ai.client.inference.usage.output_tokens":
                        counts[agent] = AgentTokenCounts(
                            own=TokenPair(cur.own.input_tokens, cur.own.output_tokens + value),
                            rollup=cur.rollup,
                        )
                    elif metric.name == "gen_ai.client.inference.usage.rollup.input_tokens":
                        counts[agent] = AgentTokenCounts(
                            own=cur.own,
                            rollup=TokenPair(cur.rollup.input_tokens + value, cur.rollup.output_tokens),
                        )
                    elif metric.name == "gen_ai.client.inference.usage.rollup.output_tokens":
                        counts[agent] = AgentTokenCounts(
                            own=cur.own,
                            rollup=TokenPair(cur.rollup.input_tokens, cur.rollup.output_tokens + value),
                        )
    return counts


def _subtree_agent_names(node: AgentNode) -> set[str]:
    names = {node.name}
    for child in node.children():
        names |= _subtree_agent_names(child)
    return names


def assert_agent_token_rollups(reader: InMemoryMetricReader, root: AgentNode) -> None:
    """Assert own-spend and roll-up counters match the delegation tree rooted at `root`."""
    counts = _collect_agent_token_counts(reader)
    nodes: list[AgentNode] = []
    stack = [root]
    while stack:
        node = stack.pop()
        nodes.append(node)
        stack.extend(node.children())
    for node in nodes:
        agent_counts = counts[node.name]
        subtree = [counts[name] for name in _subtree_agent_names(node)]
        # Each agent in the delegation tree must have issued at least one inference call of its own.
        assert agent_counts.own.input_tokens > 0, f"{node.name} missing own input_tokens"
        assert agent_counts.own.output_tokens > 0, f"{node.name} missing own output_tokens"
        # Each agent's roll-up must equal its own spend plus every delegated or handed-off descendant's spend.
        expected_input = sum(c.own.input_tokens for c in subtree)
        expected_output = sum(c.own.output_tokens for c in subtree)
        assert agent_counts.rollup.input_tokens == expected_input, (
            f"{node.name} rollup input_tokens: got {agent_counts.rollup.input_tokens}, expected {expected_input}"
        )
        assert agent_counts.rollup.output_tokens == expected_output, (
            f"{node.name} rollup output_tokens: got {agent_counts.rollup.output_tokens}, expected {expected_output}"
        )

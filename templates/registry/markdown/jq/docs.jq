# Filters for the generated registry and for snippets in hand-written docs.

# Every signal defined in this registry, tagged with `signal` (spans, metrics,
# events, entities). Refinements are not included yet.
def _signals:
  [ (.registry.spans[] | . + {signal: "spans", id: .type}),
    (.registry.metrics[] | . + {signal: "metrics", id: .name}),
    (.registry.events[] | . + {signal: "events", id: .name}),
    (.registry.entities[] | . + {signal: "entities", id: .type}) ];

def _ns: .id | split(".") | first;

# Snippet: index table of an operation's signals, excluding deprecated ones.
def operation_index_table($operation; $signal):
  {signal_overview: [_signals[]
    | select(.signal == $signal and .deprecated == null
             and .annotations.markdown.operation == $operation)]};

# Snippet: index table of a namespace's signals, excluding deprecated ones.
def namespace_index_table($namespace; $signal):
  {signal_overview: [_signals[] | select(.signal == $signal and .deprecated == null and _ns == $namespace)]};

# One item per signal page.
def signal_pages:
  _signals | map({signal, id, operation: .annotations.markdown.operation, item: .});

# Registry README per namespace: all its signals and attributes.
def namespace_registry:
  (semconv_grouped_attributes({"v2": true}) | map({key: .root_namespace, value: .attributes}) | from_entries) as $attrs
  | _signals as $sigs
  | ([$sigs[] | _ns] + ($attrs | keys)) | unique
  | map(. as $ns | {namespace: $ns, items: [$sigs[] | select(_ns == $ns)], attributes: ($attrs[$ns] // [])});

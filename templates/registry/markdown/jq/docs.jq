# Filters for the generated registry and for snippets in hand-written docs.

# Every signal and refinement defined in this registry, tagged with `signal`
# (spans, metrics, events, entities). Refinements also get `refines` (base id)
# and `refines_local` (whether the base has a page here).
def _signals:
  [ (.registry.spans[] | . + {signal: "spans", id: .type}),
    (.registry.metrics[] | . + {signal: "metrics", id: .name}),
    (.registry.events[] | . + {signal: "events", id: .name}),
    (.registry.entities[] | . + {signal: "entities", id: .type}) ] as $base
  | $base + [ .refinements as $r | ("spans", "metrics", "events", "entities") as $s
      | ($r[$s] // [])[] | (.type // .name) as $b | select(.id != $b)
      | . + {signal: $s, refines: $b,
             refines_local: any($base[]; .signal == $s and .id == $b)} ];

def _ns: .id | split(".") | first;

# Errors on an empty match instead of silently rendering an empty snippet.
def _index($signal; $what; $items):
  if $items == [] then error("no \($signal) found for \($what)")
  else {signal_index: {signal: $signal, items: $items}} end;

# Snippet: index table of an operation's signals, excluding deprecated ones and
# refinements from other namespaces (they are listed in their own namespace).
def operation_index_table($operation; $signal):
  ($operation | split(".") | first) as $op_ns
  | _index($signal; "operation \($operation)";
    [_signals[] | select(.signal == $signal and .deprecated == null
                         and .annotations.markdown.operation == $operation
                         and (.refines == null or _ns == $op_ns))]);

# Snippet: index table of a namespace's signals, excluding deprecated ones.
def namespace_index_table($namespace; $signal):
  _index($signal; "namespace \($namespace)";
    [_signals[] | select(.signal == $signal and .deprecated == null and _ns == $namespace)]);

# One item per signal page.
def signal_pages:
  _signals | map({signal, id, operation: .annotations.markdown.operation, item: .});

# Registry README per namespace: all its signals and attributes.
def namespace_registry:
  (semconv_grouped_attributes({"v2": true}) | map({key: .root_namespace, value: .attributes}) | from_entries) as $attrs
  | _signals as $sigs
  | ([$sigs[] | _ns] + ($attrs | keys)) | unique
  | map(. as $ns | {namespace: $ns, items: [$sigs[] | select(_ns == $ns)], attributes: ($attrs[$ns] // [])});

def _base_id: .type // .name;

def _signal_type:
  {"spans": "span", "metrics": "metric", "events": "event", "entities": "entity"}[.] // .;

# A span, metric, event or entity by id, from `.refinements[$signal]`, which
# holds both signals and their refinements. Refinements get `_refines` and `_signal_type`.
def signal($signal; $id):
  ([(.refinements[$signal] // [])[] | select(.id == $id)] | .[0] // error("\($signal | _signal_type) not found: \($id)")) as $e
  | ($e | _base_id) as $base
  | if $e.id == $base then $e else $e + {_refines: $base, _signal_type: ($signal | _signal_type)} end;

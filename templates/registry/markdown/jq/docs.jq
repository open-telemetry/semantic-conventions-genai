# Snippet filters for hand-written docs.

def _base_id: .type // .name;

def _signal_type:
  {"spans": "span", "metrics": "metric", "events": "event", "entities": "entity"}[.] // .;

# A span, metric, event or entity by id, from `.refinements[$signal]`, which
# holds both signals and their refinements. Refinements get `_refines` and `_signal_type`.
def signal($signal; $id):
  (.refinements[$signal] // []) as $all
  | first($all[] | select(.id == $id)) as $e
  | ($e | _base_id) as $base
  | if $e.id == $base then $e else $e + {_refines: $base, _signal_type: ($signal | _signal_type)} end;

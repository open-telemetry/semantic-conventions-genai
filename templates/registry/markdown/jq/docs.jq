# Snippet filters for hand-written docs.

def _base_id: .type // .name;

# A span, metric, event or entity by id, from `.refinements[$signal]`, which
# holds both signals and their refinements. Refinements get `_refines`,
# signals get `_refinements`.
def signal($signal; $id):
  (.refinements[$signal] // []) as $all
  | first($all[] | select(.id == $id)) as $e
  | ($e | _base_id) as $base
  | if $e.id == $base then
      $e + {_refinements: ([$all[] | select(_base_id == $base and .id != $base) | .id] | sort)}
    else
      $e + {_refines: $base}
    end;

# Snippet filters for hand-written docs.

def _base_id: .type // .name;

def _attrs: (.attributes // []) + (.identity // []) + (.description // []);

def _levels: _attrs | map({key: .key, value: .requirement_level}) | from_entries;

# A span, metric, event or entity by id, from `.refinements[$signal]`, which
# holds both signals and their refinements. Refinements get `_refines`,
# `_added` / `_changed` (attribute keys they add or whose requirement level
# they change) and `_note_inherited` (the note is the base signal's).
# Signals get `_refinements`.
def signal($signal; $id):
  (.refinements[$signal] // []) as $all
  | first($all[] | select(.id == $id)) as $e
  | ($e | _base_id) as $base
  | (first($all[] | select(.id == $base)) // null) as $b
  | if $e.id == $base then
      $e + {_refinements: ([$all[] | select(_base_id == $base and .id != $base) | .id] | sort)}
    else
      $e + {_refines: $base}
      + if $b == null then {} else
          ($b | _levels) as $bl
          | {
              _added: [$e | _attrs[] | select(.key as $k | $bl | has($k) | not) | .key],
              _changed: [$e | _attrs[] | select(.key as $k | ($bl | has($k)) and $bl[$k] != .requirement_level) | .key],
              _note_inherited: ($e.note != null and $e.note == $b.note)
            }
        end
    end;

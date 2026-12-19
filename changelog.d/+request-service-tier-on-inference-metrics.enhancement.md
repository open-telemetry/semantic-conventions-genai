Add `gen_ai.request.service_tier` as Recommended to every inference metric
that already records `gen_ai.response.service_tier`, so metrics can show how
often the served tier differs from the requested one (for example `auto`
resolving to `default`, or `priority` falling back to standard).

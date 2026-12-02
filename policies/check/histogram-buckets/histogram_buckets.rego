package after_resolution

import rego.v1

# Duration histogram bucket boundaries, in seconds, from
# https://github.com/open-telemetry/semantic-conventions/blob/d6912fe6ad3d3da166cc0acb142ccdf0caa6d42e/docs/general/metrics.md#duration-histogram-bucket-boundaries
duration_buckets := [
	0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5,
	1, 2.5, 5, 10, 30, 60, 120, 300, 600, 1800, 3600, 7200,
	21600, 43200, 86400,
]

duration_histograms contains metric if {
	some metric in input.registry.metrics
	metric.instrument == "histogram"
	metric.unit == "s"
	not metric.deprecated
}

bucket_boundaries(metric) := b if {
	b := metric.annotations.code_generation.explicit_bucket_boundaries
	is_array(b)
}

# Boundaries form a contiguous range of `duration_buckets`.
follows_guidance(b) if {
	count(b) > 0
	some start
	duration_buckets[start] == b[0]
	every i, v in b {
		duration_buckets[start + i] == v
	}
}

deny contains finding if {
	some metric in duration_histograms
	not bucket_boundaries(metric)

	finding := {
		"id": "duration_histogram_buckets_missing",
		"context": {},
		"message": sprintf("Duration histogram '%s' must define annotations.code_generation.explicit_bucket_boundaries.", [metric.name]),
		"level": "violation",
		"signal_type": "metric",
		"signal_name": metric.name,
	}
}

deny contains finding if {
	some metric in duration_histograms
	b := bucket_boundaries(metric)
	not follows_guidance(b)

	finding := {
		"id": "duration_histogram_buckets_nonstandard",
		"context": {"explicit_bucket_boundaries": b},
		"message": sprintf("Duration histogram '%s' bucket boundaries must be a contiguous range of %v.", [metric.name, duration_buckets]),
		"level": "violation",
		"signal_type": "metric",
		"signal_name": metric.name,
	}
}

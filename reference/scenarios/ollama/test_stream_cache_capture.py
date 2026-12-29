"""Standalone test for streaming cached-token capture via line-based NDJSON parsing.

This demonstrates the approach: buffer until newline, parse each line as
complete JSON, extract prompt_eval_cached_count, record at stream end.

Run: python3 test_stream_cache_capture.py
"""

import json


class StreamLineParser:
    """Parse NDJSON stream line by line, extract prompt_eval_cached_count."""

    def __init__(self):
        self._buffer = ""
        self.cached_count = None
        self.recorded = False

    def feed(self, chunk: str):
        self._buffer += chunk
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self._process_line(line)

    def _process_line(self, line: str):
        obj = json.loads(line)
        if "prompt_eval_cached_count" in obj:
            self.cached_count = obj["prompt_eval_cached_count"]
        if obj.get("done"):
            self._record()

    def _record(self):
        if self.cached_count and not self.recorded:
            print(f"  RECORD: cache_read={self.cached_count}")
            self.recorded = True

    def finalize(self):
        if self._buffer.strip():
            self._process_line(self._buffer)


def test_split_chunks():
    print("Test 1: Chunks split across lines")
    p = StreamLineParser()
    p.feed('{"model": "llama3.2", "prompt_ev')
    p.feed('al_cached_count": 23}\n')
    p.feed('{"content": "Hello"}\n')
    p.feed('{"done": true}\n')
    p.finalize()
    assert p.cached_count == 23, f"Expected 23, got {p.cached_count}"
    assert p.recorded, "Should have recorded"
    print("  PASS")


def test_single_chunk():
    print("Test 2: All in one chunk")
    p = StreamLineParser()
    p.feed('{"prompt_eval_cached_count": 23}\n{"done": true}\n')
    p.finalize()
    assert p.cached_count == 23
    assert p.recorded
    print("  PASS")


def test_cached_in_final_chunk():
    print("Test 3: Cached count in final chunk")
    p = StreamLineParser()
    p.feed('{"content": "Hello"}\n')
    p.feed('{"done": true, "prompt_eval_cached_count": 23}\n')
    p.finalize()
    assert p.cached_count == 23
    assert p.recorded
    print("  PASS")


def test_no_cached_count():
    print("Test 4: No cached count")
    p = StreamLineParser()
    p.feed('{"content": "Hello"}\n')
    p.feed('{"done": true}\n')
    p.finalize()
    assert p.cached_count is None
    assert not p.recorded
    print("  PASS")


def test_zero_cached_count():
    print("Test 5: Zero cached count (should not record)")
    p = StreamLineParser()
    p.feed('{"prompt_eval_cached_count": 0}\n')
    p.feed('{"done": true}\n')
    p.finalize()
    assert p.cached_count == 0
    assert not p.recorded, "Zero should not be recorded"
    print("  PASS")


if __name__ == "__main__":
    test_split_chunks()
    test_single_chunk()
    test_cached_in_final_chunk()
    test_no_cached_count()
    test_zero_cached_count()
    print("\nAll tests passed!")

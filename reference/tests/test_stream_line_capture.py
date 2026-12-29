"""Test capturing prompt_eval_cached_count from streaming lines before SDK parsing.

The Ollama SDK uses httpx's iter_lines() to parse NDJSON streams:
    for line in r.iter_lines():
        part = json.loads(line)
        yield ChatResponse(**part)  # prompt_eval_cached_count is dropped here

We wrap iter_lines() to capture the field before it's dropped.
"""

import json


class LineCapturingStream:
    """Wrap a response's iter_lines() to capture prompt_eval_cached_count."""

    def __init__(self, response):
        self._response = response
        self.cached_count = None

    def iter_lines(self):
        for line in self._response.iter_lines():
            try:
                obj = json.loads(line)
                if "prompt_eval_cached_count" in obj:
                    self.cached_count = obj["prompt_eval_cached_count"]
                    print(f"  Captured: cached_count={self.cached_count}")
            except json.JSONDecodeError:
                pass
            yield line


class MockResponse:
    def __init__(self, lines):
        self._lines = lines

    def iter_lines(self):
        yield from self._lines


def test_capture_from_stream():
    lines = [
        '{"model": "llama3.2", "prompt_eval_cached_count": 23}',
        '{"content": "Hello"}',
        '{"done": true}',
    ]
    response = MockResponse(lines)
    stream = LineCapturingStream(response)

    received = list(stream.iter_lines())
    assert stream.cached_count == 23, f"Expected 23, got {stream.cached_count}"
    assert len(received) == 3, f"Expected 3 lines, got {len(received)}"
    print("PASS: Captured cached_count=23 from stream")


def test_capture_from_final_line():
    lines = [
        '{"content": "Hello"}',
        '{"done": true, "prompt_eval_cached_count": 23}',
    ]
    response = MockResponse(lines)
    stream = LineCapturingStream(response)

    list(stream.iter_lines())
    assert stream.cached_count == 23, f"Expected 23, got {stream.cached_count}"
    print("PASS: Captured cached_count=23 from final line")


def test_no_cached_count():
    lines = [
        '{"content": "Hello"}',
        '{"done": true}',
    ]
    response = MockResponse(lines)
    stream = LineCapturingStream(response)

    list(stream.iter_lines())
    assert stream.cached_count is None, f"Expected None, got {stream.cached_count}"
    print("PASS: No cached_count captured (correct)")


def test_zero_cached_count():
    lines = [
        '{"prompt_eval_cached_count": 0}',
        '{"done": true}',
    ]
    response = MockResponse(lines)
    stream = LineCapturingStream(response)

    list(stream.iter_lines())
    assert stream.cached_count == 0, f"Expected 0, got {stream.cached_count}"
    print("PASS: Captured cached_count=0 (zero is valid)")


if __name__ == "__main__":
    test_capture_from_stream()
    test_capture_from_final_line()
    test_no_cached_count()
    test_zero_cached_count()
    print("\nAll tests passed!")

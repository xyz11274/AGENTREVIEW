"""Preserve every literal boundary while avoiding thousands of scalar encodes."""
from test_human_memory_runtime import fixture_corpus, item, build, reader


class InstrumentedCounter:
    def __init__(self, fn=len):
        self.fn, self.scalar_calls, self.batch_calls = fn, 0, 0

    def __call__(self, text):
        self.scalar_calls += 1
        return self.fn(text)

    def count_batch(self, texts):
        self.batch_calls += 1
        return [self.fn(text) for text in texts]


def test_adjacency_uses_batched_exact_counts_without_changing_span():
    corpus = fixture_corpus("a" * 2048 + "ANCHOR" + "b" * 2048)
    snapshot, embedding = build(corpus, [item(corpus, 2048, 2054)])
    runtime = reader(snapshot, corpus, embedding)
    counter = InstrumentedCounter()
    runtime._count = counter
    hit = runtime.query("offline query")[0]
    result = runtime.expand_hit(hit["handle"])
    assert (result["start"], result["end"]) == (1920, 2182)
    assert counter.scalar_calls < 20, "Every codepoint currently re-encodes via the scalar API"
    assert counter.batch_calls == 4


def test_nonmonotonic_counter_keeps_later_legal_boundaries_and_unicode():
    # A rejection at one prefix cannot justify an early stop or binary search.
    fn = lambda text: len(text) + (200 if len(text) % 13 == 0 else 0)
    text = "😀中\n" * 100 + "ANCHOR" + "界e\u0301" * 100
    corpus = fixture_corpus(text)
    snapshot, embedding = build(corpus, [item(corpus, 300, 306)])
    scalar = reader(snapshot, corpus, embedding)
    scalar._count = fn
    expected = scalar.expand_hit(scalar.query("q")[0]["handle"])
    batched = reader(snapshot, corpus, embedding)
    counter = InstrumentedCounter(fn)
    batched._count = counter
    actual = batched.expand_hit(batched.query("q")[0]["handle"])
    for key in actual.keys() - {"handle"}:
        assert actual[key] == expected[key]
    assert counter.batch_calls == 4


def test_real_pinned_tokenizer_scalar_batch_counts_are_identical():
    from agentreview.research_v2.human_memory import token_tools
    counter, identity = token_tools()
    texts = ["", "a", "abc\n\t", "中😀e\u0301", "large untruncated source " * 1000] * 30
    assert counter.count_batch(texts) == [counter(text) for text in texts]
    assert identity["method"] == "deepseek-v4.1-local-estimate"


def test_exact_count_cache_is_bounded_shared_across_scalar_batch_and_tokenizer_local():
    from agentreview.research_v2.human_memory import token_tools
    counter, _ = token_tools()
    class Spy:
        calls = 0
        def encode(self, *args, **kwargs):
            self.calls += 1
            return actual.encode(*args, **kwargs)
        def encode_batch(self, *args, **kwargs):
            self.calls += 1
            return actual.encode_batch(*args, **kwargs)
    actual = counter._tokenizer
    spy = Spy()
    counter._tokenizer = spy
    counter.cache_limit = 2
    assert counter.count_batch(["原文", "same", "原文"]) == [counter("原文"), counter("same"), counter("原文")]
    assert spy.calls == 1
    counter("third")
    assert len(counter._counts) == 2
    assert all(isinstance(key[0], bytes) and len(key[0]) == 32 for key in counter._counts)
    separate, _ = token_tools()
    assert not separate._counts  # Nothing crosses tokenizer-object identities or persists to disk.

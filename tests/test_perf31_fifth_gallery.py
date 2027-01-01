"""Cold gallery indexing must preserve work counts, evidence and subject boundaries."""
from itertools import product

from server.ai.gallery import explorer, match
from test_gallery_explorer import action, get, has, sample
from test_subscription_inventory import api


def test_shared_vocabulary_keeps_proof_and_people_separate(api):
    client, ctx = api
    for i in range(3):
        sample(ctx, f"COLD-{i}", ["office", "fixed", "unknown", {"bad": 1}],
               [["glasses"], ["suit"]] if i < 2 else [["glasses", "suit"]], i=i)
    result = get(client, q=has("office"))
    assert result["works"] == result["total"] == 3
    pictures = {p.number: p for p in ctx.vision._picture_observations[2].values()}
    first, second = pictures["COLD-0"], pictures["COLD-1"]
    assert first.derived.common is second.derived.common
    assert first.derived.subjects[0] is second.derived.subjects[0]
    assert first.id != second.id and first.original != second.original
    assert [p["number"] for p in get(client, q=has("glasses", "suit"))["photos"]] == ["COLD-2"]
    action(client, "mark", term="hotel", photo=first.id, value=True)
    assert [p["number"] for p in get(client, q=has("hotel"))["photos"]] == ["COLD-0"]
    assert "hotel" not in second.derived.common


def test_only_validated_terms_enter_shared_vocabulary():
    match._checked_words.cache_clear()
    observation = match.Observation.checked(["office", "fixed", "glasses", 1], [["white-shirt"], []])
    assert observation.common == frozenset({"office"})
    assert observation.subjects == (frozenset({"white-shirt", "shirt"}), frozenset())
    before = match._checked_words.cache_info()
    for i in range(200):
        assert observation == match.Observation.checked(
            ["office", "fixed", f"unrecognized-{i}", []], [["white-shirt", "office"], [{}]])
    after = match._checked_words.cache_info()
    assert after.currsize == before.currsize == 3 and after.hits == before.hits + 600
    assert after.maxsize == 2048


def test_pair_postings_equal_general_match_with_repeated_and_split_subjects():
    values = ("office", "glasses", "suit")
    choices = [frozenset(v for j, v in enumerate(values) if i & (1 << j)) for i in range(8)]
    hits = []
    for n in range(4):
        for common, *subjects in product(choices, repeat=n + 1):
            hits.append(match.Hit(str(len(hits)), 1, match.Observation(common, tuple(subjects))))
    labels = {h.id: frozenset().union(*h.tags.bundles()) for h in hits}
    for key, other in product(values, repeat=2):
        pool = [h for h in hits if key in labels[h.id]]
        expected = match.select(hits, match.Query.all_of(key, other))
        assert explorer._pair_hits(pool, labels, key, other) == expected


def test_card_dedup_keeps_threshold_and_rejects_only_strict_overlap():
    shown = [set(range(25)), set(range(80, 112))]
    for offset in (0, 3, 73, 80, 91):
        for count in range(50):
            current = set(range(offset, offset + count))
            expected = any(len(current & old) > .72 * len(current | old) for old in shown)
            assert explorer._redundant(current, shown) == expected

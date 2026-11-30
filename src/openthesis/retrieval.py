"""Lightweight lexical retrieval, rank fusion and source-preserving excerpt selection."""

import math
import re
from collections import Counter

from openthesis.domain import Evidence


def query_tokens(text: str) -> list[str]:
    lowered = text.casefold()
    stopwords = {
        "a",
        "an",
        "the",
        "is",
        "are",
        "of",
        "to",
        "in",
        "and",
        "how",
        "what",
        "多少",
        "一个",
        "如何",
        "怎样",
        "什么",
        "是否",
        "可以",
        "需要",
        "应该",
        "哪些",
    }
    tokens = re.findall(r"[^\W_\u3400-\u9fff]+", lowered)
    for phrase in re.findall(r"[\u3400-\u9fff]+", lowered):
        if len(phrase) == 1:
            tokens.append(phrase)
        else:
            tokens.extend(phrase[index : index + 2] for index in range(len(phrase) - 1))
    return [token for token in tokens if token not in stopwords]


def _diverse_top(
    candidates: dict[str, Evidence], scores: dict[str, float], limit: int
) -> list[Evidence]:
    selected: list[Evidence] = []
    counts: Counter[str] = Counter()
    seen_text: set[tuple[str, str]] = set()
    remaining = list(candidates)
    while remaining and len(selected) < limit:
        key = max(
            remaining,
            key=lambda value: scores[value] / (1 + 0.25 * counts[candidates[value].paper_id]),
        )
        remaining.remove(key)
        item = candidates[key]
        identity = (item.paper_id, " ".join(item.text.split()))
        if identity in seen_text:
            continue
        selected.append(item)
        seen_text.add(identity)
        counts[item.paper_id] += 1
    return selected


def rank_local_evidence(query: str, evidence: list[Evidence], limit: int = 8) -> list[Evidence]:
    terms = set(query_tokens(query))
    if not terms or not evidence:
        return []
    documents = [Counter(query_tokens(item.text)) for item in evidence]
    single_han = {term for term in terms if len(term) == 1 and "\u3400" <= term <= "\u9fff"}
    for item, document in zip(evidence, documents, strict=True):
        for term in single_han:
            document[term] = item.text.count(term)
    lengths = [sum(document.values()) for document in documents]
    average = max(1.0, sum(lengths) / len(documents))
    frequencies = {term: sum(term in document for document in documents) for term in terms}
    scores: dict[str, float] = {}
    candidates: dict[str, Evidence] = {}
    for item, document, length in zip(evidence, documents, lengths, strict=True):
        score = 0.0
        for term in terms & document.keys():
            frequency = frequencies[term]
            idf = math.log(1 + (len(documents) - frequency + 0.5) / (frequency + 0.5))
            tf = document[term]
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / average))
        if score:
            candidates[item.id], scores[item.id] = item, score
    return _diverse_top(candidates, scores, limit)


def fuse_evidence(*rankings: list[Evidence], limit: int = 12) -> list[Evidence]:
    """Fuse positions rather than mixing incomparable remote/local score scales."""
    candidates: dict[str, Evidence] = {}
    scores: dict[str, float] = {}
    for ranking in rankings:
        seen: set[str] = set()
        for rank, item in enumerate(ranking, 1):
            if item.id in seen:
                continue
            seen.add(item.id)
            candidates[item.id] = item
            scores[item.id] = scores.get(item.id, 0.0) + 1 / (60 + rank)
    return _diverse_top(candidates, scores, limit)


def best_excerpt_start(text: str, query: str, window: int = 400) -> int:
    terms = sorted(set(query_tokens(query)))
    occurrences: list[tuple[int, str]] = []
    for term in terms:
        pattern = re.escape(term)
        if not re.fullmatch(r"[\u3400-\u9fff]+", term):
            pattern = r"(?<!\w)" + pattern + r"(?!\w)"
        for index, match in enumerate(re.finditer(pattern, text, flags=re.IGNORECASE)):
            if index >= 128:
                break
            occurrences.append((match.start(), term))
    if not occurrences:
        return 0
    starts = sorted({max(0, position - 80) for position, _ in occurrences})
    return max(
        starts,
        key=lambda start: len(
            {term for position, term in occurrences if start <= position < start + window}
        ),
    )

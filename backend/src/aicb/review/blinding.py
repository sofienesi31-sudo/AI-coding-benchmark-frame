"""Blinding for human review.

Reviewers see candidates under anonymous labels ("Solution A", "Solution B", ...). The
mapping from label to candidate is a deterministic shuffle seeded by
(task, reviewer, salt), so

* the same reviewer always sees the same labels for a task (resumable sessions);
* different reviewers see different orders (position bias averages out);
* the mapping cannot be reversed from the label alone without the server-side salt.

Candidate identity (kind, rationale, title) is kept in a separate table and never sent
to the review workspace.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import random
import string


def _rng(*parts: str, salt: str) -> random.Random:
    digest = hmac.new(salt.encode(), "\x1f".join(parts).encode(), hashlib.sha256).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def label_for(index: int) -> str:
    letters = string.ascii_uppercase
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = letters[rem] + name
    return f"Solution {name}"


def blind_labels(task_id: str, reviewer_id: str, candidate_ids: list[str], salt: str) -> dict[str, str]:
    """Return ``{label: candidate_id}`` for one reviewer."""
    ordered = sorted(candidate_ids)
    _rng(task_id, reviewer_id, salt=salt).shuffle(ordered)
    return {label_for(i): cid for i, cid in enumerate(ordered)}


def pairwise_schedule(
    task_id: str,
    reviewer_id: str,
    candidate_ids: list[str],
    salt: str,
    limit: int | None = None,
) -> list[tuple[str, str]]:
    """All unordered pairs, each with a random A/B orientation, in a random order."""
    rng = _rng(task_id, reviewer_id, "pairs", salt=salt)
    pairs = [tuple(rng.sample(pair, 2)) for pair in itertools.combinations(sorted(candidate_ids), 2)]
    rng.shuffle(pairs)
    return [(a, b) for a, b in pairs[: limit or len(pairs)]]

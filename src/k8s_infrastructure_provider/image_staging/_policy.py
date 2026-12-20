"""Offline decisions for cache observations and digest binding."""


class ConflictingImage(ValueError):
    """The cache has multiple matches or an unreviewed digest for the tag."""


def cache_hit(records: object, expected: str, tag: str) -> bool:
    """Only an affirmative inventory can establish a miss."""

    if not isinstance(records, list) or len(records) > 256:
        raise ValueError("Malformed or oversized node image inventory")

    matches = []
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError("Malformed CRI image entry")
        digests, tags = row.get("repoDigests", []), row.get("repoTags", [])
        if (
            not isinstance(digests, list)
            or not isinstance(tags, list)
            or any(not isinstance(ref, str) for ref in [*digests, *tags])
        ):
            raise ValueError("Malformed CRI image references")
        if expected in digests or tag in tags:
            matches.append(expected in digests)
    if matches and matches != [True]:
        raise ConflictingImage
    return bool(matches)

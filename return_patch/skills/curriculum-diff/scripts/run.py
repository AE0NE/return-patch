import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from return_patch.models import Change, CourseRow, OfficialRelation, Snapshot


DIFF_FIELDS = {
    "name": "RENAMED",
    "code": "CODE_CHANGED",
    "credits": "CREDIT_CHANGED",
    "category": "CATEGORY_CHANGED",
    "grade": "SEMESTER_CHANGED",
    "semester": "SEMESTER_CHANGED",
}
FIELD_LABELS = {
    "code": "학수번호",
    "credits": "학점",
    "category": "이수구분",
    "grade": "편성 학년",
    "semester": "편성 학기",
}
LEVEL_PATTERN = re.compile(r"\d+|(?<![a-z])(?:v?i{1,3}|iv|v)(?![a-z])")
Pair = tuple[str, str]


@dataclass
class Candidate:
    score: float
    can_estimate: bool
    evidence_ids: list[str]


def normalized(text: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKC", text).casefold() if char.isalnum()
    )


def core_title(title: str, policy: dict) -> str:
    for prefix in policy["title_prefixes"]:
        if title.startswith(prefix):
            title = title.removeprefix(prefix)
            break
    for suffix in policy["title_suffixes"]:
        if title.endswith(suffix):
            title = title.removesuffix(suffix)
            break
    return title


def comparable(value):
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).split())
    return value


def levels(title: str) -> list[str]:
    return LEVEL_PATTERN.findall(unicodedata.normalize("NFKC", title).casefold())


def row_evidence(row: CourseRow, fields: tuple[str, ...]) -> list[str]:
    return [row.evidence[field] for field in fields if field in row.evidence]


def distinct(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def by_code(courses: list[CourseRow]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = defaultdict(list)
    for course in courses:
        if course.code is not None:
            index[course.code].append(course.id)
    return index


def official_edges(
    before: Snapshot,
    after: Snapshot,
    old_codes: dict[str, list[str]],
    new_codes: dict[str, list[str]],
) -> dict[Pair, list[OfficialRelation]]:
    edges: dict[Pair, list[OfficialRelation]] = defaultdict(list)
    for relation in [*before.relations, *after.relations]:
        if relation.start_year is not None and relation.start_year > after.year:
            continue
        if relation.end_year is not None and relation.end_year < after.year:
            continue
        for old_id in old_codes.get(relation.before_code, []):
            for new_id in new_codes.get(relation.after_code, []):
                if relation not in edges[old_id, new_id]:
                    edges[old_id, new_id].append(relation)
    return edges


def unique_pairs(pairs: list[Pair]) -> set[Pair]:
    left_counts: dict[str, int] = defaultdict(int)
    right_counts: dict[str, int] = defaultdict(int)
    for left, right in pairs:
        left_counts[left] += 1
        right_counts[right] += 1
    return {
        (left, right)
        for left, right in pairs
        if left_counts[left] == 1 and right_counts[right] == 1
    }


def relation_is_unscoped(relations: list[OfficialRelation], kind: str) -> bool:
    return all(relation.kind == kind and relation.entry_years is None for relation in relations)


def paired_change(
    old: CourseRow,
    new: CourseRow,
    reason: str,
    relation_evidence: list[str],
    *,
    estimated: bool = False,
) -> Change:
    kinds = []
    unknown = []
    evidence = [
        *row_evidence(old, ("name", "code")),
        *row_evidence(new, ("name", "code")),
        *relation_evidence,
    ]
    for field, kind in DIFF_FIELDS.items():
        old_value = comparable(getattr(old, field))
        new_value = comparable(getattr(new, field))
        if old_value is None or new_value is None:
            if old_value != new_value:
                unknown.append(FIELD_LABELS[field])
                evidence.extend(row_evidence(old, (field,)))
                evidence.extend(row_evidence(new, (field,)))
            continue
        if old_value != new_value:
            kinds.append(kind)
            evidence.extend(row_evidence(old, (field,)))
            evidence.extend(row_evidence(new, (field,)))
    if estimated or unknown:
        kinds.append("NEEDS_REVIEW")
    if unknown:
        reason += " 원문에서 추가 확인할 항목은 " + ", ".join(unknown) + "입니다."
    if not kinds:
        for field in DIFF_FIELDS:
            if getattr(old, field) is not None and getattr(new, field) is not None:
                evidence.extend(row_evidence(old, (field,)))
                evidence.extend(row_evidence(new, (field,)))
        kinds.append("UNCHANGED")
        reason += " 두 원문에서 비교할 수 있는 값이 일치합니다."
    return Change(
        id=f"{old.id}:{new.id}",
        before=old,
        after=new,
        kinds=distinct(kinds),
        match_status="ESTIMATED" if estimated else "CONFIRMED",
        reason=reason,
        evidence_ids=distinct(evidence),
    )


def score_pair(old: CourseRow, new: CourseRow, policy: dict) -> Candidate | None:
    old_name = normalized(old.name)
    new_name = normalized(new.name)
    title_score = SequenceMatcher(None, old_name, new_name, autojunk=False).ratio()
    old_description = normalized(old.description or "") if "description" in old.evidence else ""
    new_description = normalized(new.description or "") if "description" in new.evidence else ""
    has_descriptions = bool(old_description and new_description)
    description_score = (
        SequenceMatcher(None, old_description, new_description, autojunk=False).ratio()
        if has_descriptions
        else 0
    )
    same_code = old.code is not None and old.code == new.code
    title_candidate = (
        min(len(old_name), len(new_name)) >= policy["minimum_title_length"]
        and title_score >= policy["title_ratio_minimum"]
    )
    description_candidate = description_score >= policy["description_ratio_minimum"]
    old_core = core_title(old_name, policy)
    new_core = core_title(new_name, policy)
    same_core = old_core == new_core and len(old_core) >= policy["minimum_title_length"]
    if not (same_code or title_candidate or description_candidate or old_name == new_name or same_core):
        return None
    score = title_score
    if has_descriptions:
        score = (
            title_score * policy["title_weight"]
            + description_score * policy["description_weight"]
        )
    can_estimate = (
        title_candidate
        and (old_name == new_name or description_candidate)
        and levels(old.name) == levels(new.name)
        and not same_code
    )
    evidence = [*row_evidence(old, ("name", "code")), *row_evidence(new, ("name", "code"))]
    if has_descriptions:
        evidence.extend(row_evidence(old, ("description",)))
        evidence.extend(row_evidence(new, ("description",)))
    return Candidate(score, can_estimate, evidence)


def winners(candidates: dict[Pair, Candidate], side: int, policy: dict) -> set[Pair]:
    ranked: dict[str, list[Pair]] = defaultdict(list)
    for pair in candidates:
        ranked[pair[side]].append(pair)
    result = set()
    for pairs in ranked.values():
        pairs.sort(key=lambda pair: candidates[pair].score, reverse=True)
        best = pairs[0]
        candidate = candidates[best]
        if not candidate.can_estimate or candidate.score < policy["estimate_minimum"]:
            continue
        if len(pairs) > 1 and (
            candidate.score - candidates[pairs[1]].score < policy["estimate_margin"]
        ):
            continue
        result.add(best)
    return result


def review_components(
    candidates: dict[Pair, Candidate],
    old_rows: dict[str, CourseRow],
    new_rows: dict[str, CourseRow],
    matched_old: set[str],
    matched_new: set[str],
) -> list[Change]:
    neighbors: dict[str, set[str]] = defaultdict(set)
    evidence_by_id: dict[str, list[str]] = defaultdict(list)
    for (old_id, new_id), candidate in candidates.items():
        neighbors[old_id].add(new_id)
        neighbors[new_id].add(old_id)
        evidence_by_id[old_id].extend(candidate.evidence_ids)
        evidence_by_id[new_id].extend(candidate.evidence_ids)

    seen: set[str] = set()
    changes = []
    for first_id in neighbors:
        if first_id in seen:
            continue
        component: set[str] = set()
        pending = [first_id]
        while pending:
            row_id = pending.pop()
            if row_id in component:
                continue
            component.add(row_id)
            pending.extend(neighbors[row_id] - component)
        seen.update(component)
        old_ids = sorted(component.intersection(old_rows) - matched_old)
        new_ids = sorted(component.intersection(new_rows) - matched_new)
        if not (old_ids or new_ids):
            continue
        change_id = (old_ids or new_ids)[0]
        evidence = [item for row_id in sorted(component) for item in evidence_by_id[row_id]]
        changes.append(
            Change(
                id=f"review:{change_id}",
                before=old_rows[old_ids[0]] if len(old_ids) == 1 else None,
                after=new_rows[new_ids[0]] if len(new_ids) == 1 else None,
                kinds=["NEEDS_REVIEW"],
                match_status="REVIEW",
                reason="후보 과목의 식별 정보 또는 공식 관계의 적용 범위를 확인해야 합니다.",
                evidence_ids=distinct(evidence),
                candidate_ids=sorted(component),
            )
        )
    return changes


def standalone_change(course: CourseRow, other: Snapshot, *, added: bool) -> Change:
    evidence = row_evidence(course, ("name", "code"))
    if other.coverage_verified and other.coverage_evidence_ids:
        kind = "ADDED" if added else "REMOVED"
        reason = (
            "현재 비교 범위의 교육과정 목록에서 새로 확인됩니다."
            if added
            else "현재 비교 범위의 교육과정 목록에서 확인되지 않습니다."
        )
        evidence.extend(other.coverage_evidence_ids)
        status = "UNMATCHED"
    else:
        kind = "NEEDS_REVIEW"
        reason = "다른 요람에서 비교 대상 과목 표를 모두 확인해야 합니다."
        status = "REVIEW"
    return Change(
        id=f"{kind.lower()}:{course.id}",
        before=None if added else course,
        after=course if added else None,
        kinds=[kind],
        match_status=status,
        reason=reason,
        evidence_ids=distinct(evidence),
    )


def run(before: Snapshot, after: Snapshot, *, policy: dict) -> list[Change]:
    old_rows = {course.id: course for course in before.courses}
    new_rows = {course.id: course for course in after.courses}
    old_codes = by_code(before.courses)
    new_codes = by_code(after.courses)
    official = official_edges(before, after, old_codes, new_codes)
    same_pairs = [
        pair for pair, relations in official.items() if any(r.kind == "same" for r in relations)
    ]
    direct_same = {
        pair for pair in unique_pairs(same_pairs) if relation_is_unscoped(official[pair], "same")
    }
    changes = [
        paired_change(
            old_rows[left],
            new_rows[right],
            "문서에서 두 과목의 동일과목 지정을 확인했습니다. 적용 시점은 원문을 확인하세요.",
            [relation.evidence_id for relation in official[left, right]],
        )
        for left, right in sorted(direct_same)
    ]
    matched_old = {left for left, _ in direct_same}
    matched_new = {right for _, right in direct_same}
    unresolved_same = set(same_pairs) - direct_same
    blocked_old = {left for left, _ in unresolved_same}
    blocked_new = {right for _, right in unresolved_same}

    exact_pairs = set()
    for code in old_codes.keys() & new_codes.keys():
        if len(old_codes[code]) != 1 or len(new_codes[code]) != 1:
            continue
        left, right = old_codes[code][0], new_codes[code][0]
        if left in matched_old or right in matched_new or left in blocked_old or right in blocked_new:
            continue
        if normalized(old_rows[left].name) != normalized(new_rows[right].name):
            continue
        exact_pairs.add((left, right))
        matched_old.add(left)
        matched_new.add(right)
        changes.append(
            paired_change(
                old_rows[left],
                new_rows[right],
                "두 요람에서 한 번씩 나오는 학수번호가 같고, 표기를 정리한 과목명도 일치합니다.",
                [],
            )
        )

    replacement_pairs = [
        pair
        for pair, relations in official.items()
        if any(relation.kind == "replacement" for relation in relations)
    ]
    replacements = {
        pair
        for pair in unique_pairs(replacement_pairs) - exact_pairs
        if relation_is_unscoped(official[pair], "replacement")
        and pair[0] not in blocked_old
        and pair[1] not in blocked_new
    }
    for left, right in sorted(replacements):
        old, new = old_rows[left], new_rows[right]
        changes.append(
            Change(
                id=f"replacement:{left}:{right}",
                before=old,
                after=new,
                kinds=["REPLACED"],
                match_status="CONFIRMED",
                reason="공식 대체과목 지정이 확인됩니다. 적용 조건과 시행 학기는 원문을 확인하세요.",
                evidence_ids=distinct(
                    [
                        *row_evidence(old, ("name", "code")),
                        *row_evidence(new, ("name", "code")),
                        *(relation.evidence_id for relation in official[left, right]),
                    ]
                ),
            )
        )
        if left not in matched_old and right not in matched_new:
            matched_old.add(left)
            matched_new.add(right)

    candidates: dict[Pair, Candidate] = {}
    for pair, relations in official.items():
        if pair in direct_same or pair in replacements or pair in exact_pairs:
            continue
        old, new = old_rows[pair[0]], new_rows[pair[1]]
        candidates[pair] = Candidate(
            1,
            False,
            [
                *row_evidence(old, ("name", "code")),
                *row_evidence(new, ("name", "code")),
                *(relation.evidence_id for relation in relations),
            ],
        )
    for left in sorted(old_rows.keys() - matched_old):
        for right in sorted(new_rows.keys() - matched_new):
            pair = (left, right)
            if pair in candidates:
                continue
            candidate = score_pair(old_rows[left], new_rows[right], policy)
            if candidate is not None:
                candidates[pair] = candidate

    for left, right in sorted(winners(candidates, 0, policy) & winners(candidates, 1, policy)):
        matched_old.add(left)
        matched_new.add(right)
        changes.append(
            paired_change(
                old_rows[left],
                new_rows[right],
                "과목명이 비슷해 같은 과목일 가능성이 있습니다.",
                candidates[left, right].evidence_ids,
                estimated=True,
            )
        )

    unresolved = {
        pair: candidate
        for pair, candidate in candidates.items()
        if pair[0] not in matched_old or pair[1] not in matched_new
    }
    changes.extend(review_components(unresolved, old_rows, new_rows, matched_old, matched_new))
    reviewed_old = {left for left, _ in unresolved}
    reviewed_new = {right for _, right in unresolved}
    changes.extend(
        standalone_change(old_rows[row_id], after, added=False)
        for row_id in old_rows
        if row_id not in matched_old and row_id not in reviewed_old
    )
    changes.extend(
        standalone_change(new_rows[row_id], before, added=True)
        for row_id in new_rows
        if row_id not in matched_new and row_id not in reviewed_new
    )
    return sorted(changes, key=lambda change: change.id)

from decimal import Decimal
from unicodedata import normalize

from return_patch.models import (
    AFTER_LABEL,
    AFTER_YEAR,
    BEFORE_LABEL,
    BEFORE_YEAR,
    DEPARTMENT_ID,
    AnalysisRequest,
    Change,
    CourseRow,
    Dataset,
    Evidence,
    Patch,
    Snapshot,
)


class ValidationFailure(ValueError):
    pass


FIELD_CHANGES = {
    "name": "RENAMED",
    "code": "CODE_CHANGED",
    "credits": "CREDIT_CHANGED",
    "category": "CATEGORY_CHANGED",
    "grade": "SEMESTER_CHANGED",
    "semester": "SEMESTER_CHANGED",
}


def validate_input(request: AnalysisRequest, dataset: Dataset) -> None:
    if (request.department_id, request.before_year, request.after_year) != (
        DEPARTMENT_ID, BEFORE_YEAR, AFTER_YEAR
    ):
        raise ValidationFailure("2023년 인공지능전공과 2025년 인공지능학과를 선택해 주세요.")
    if not 1900 <= request.entry_year <= request.before_year:
        raise ValidationFailure("입학연도를 2023년 이하로 선택해 주세요.")
    old_ids = {row.id for row in dataset.snapshots[BEFORE_YEAR].courses}
    new_ids = {row.id for row in dataset.snapshots[AFTER_YEAR].courses}
    if not set(request.completed_ids) <= old_ids or not set(request.planned_ids) <= old_ids | new_ids:
        raise ValidationFailure("과목 선택을 다시 확인해 주세요. 이수 과목은 2023년 요람에서 선택할 수 있습니다.")


def valid_ref(
    evidence_id: str,
    dataset: Dataset,
    *,
    kind: str,
    source_id: str | None = None,
) -> Evidence | None:
    item = dataset.evidence.get(evidence_id)
    source = dataset.sources.get(item.source_id) if item else None
    if not item or not source or item.id != evidence_id or item.kind != kind:
        return None
    if item.page > source.page_count or (source_id and item.source_id != source_id):
        return None
    return item


def catalog_label(value: str) -> str:
    return "".join(character for character in normalize("NFKC", value).casefold() if character.isalnum())


def validate_documents(before: Snapshot, after: Snapshot, dataset: Dataset) -> None:
    labels = {
        BEFORE_YEAR: {catalog_label(label) for label in (
            BEFORE_LABEL, "AI·소프트웨어학부(인공지능전공)", "AI·SW학부(인공지능전공)",
            "AI·소프트웨어학부 인공지능전공",
        )},
        AFTER_YEAR: {catalog_label(AFTER_LABEL)},
    }
    for snapshot, year in ((before, BEFORE_YEAR), (after, AFTER_YEAR)):
        source = dataset.sources[snapshot.source_id] if snapshot.source_id in dataset.sources else None
        if (
            snapshot.year != year
            or snapshot.department_id != DEPARTMENT_ID
            or catalog_label(snapshot.department_name) not in labels[year]
            or snapshot != dataset.snapshots[year]
            or not source
            or source.year != year
        ):
            raise ValidationFailure("조회한 요람의 학년도 또는 학과가 달라 분석을 중단했습니다.")
        ids = {row.id for row in snapshot.courses}
        if (
            not ids
            or len(ids) != len(snapshot.courses)
            or any(not row_id.startswith(f"{year}-") for row_id in ids)
            or not snapshot.course_pages
            or any(page < 1 or page > source.page_count for page in snapshot.course_pages)
        ):
            raise ValidationFailure("요람의 과목 목록 또는 페이지 범위를 확인할 수 없어 분석을 중단했습니다.")
        if snapshot.coverage_verified and not coverage_refs(snapshot, dataset):
            raise ValidationFailure("요람에서 필요한 페이지를 확인할 수 없어 분석을 중단했습니다.")
        for relation in snapshot.relations:
            if not valid_ref(relation.evidence_id, dataset, kind="relation"):
                raise ValidationFailure("동일·대체과목 지정의 원문 근거를 확인할 수 없어 분석을 중단했습니다.")
        for rule in snapshot.applicability:
            if not valid_ref(rule.evidence_id, dataset, kind="applicability"):
                raise ValidationFailure("입학연도별 적용 규정의 원문 근거를 확인할 수 없어 분석을 중단했습니다.")
    if before.scope != after.scope:
        raise ValidationFailure("두 요람의 비교 범위가 달라 분석을 중단했습니다.")


def as_value(value: object) -> str:
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return " ".join(normalize("NFC", str(value)).split())


def field_ref(row: CourseRow, field: str, snapshot: Snapshot, dataset: Dataset) -> str | None:
    value = getattr(row, field)
    key = row.evidence.get(field)
    item = valid_ref(key, dataset, kind="field", source_id=snapshot.source_id) if key else None
    if (
        value is not None
        and item
        and item.row_id == row.id
        and item.field == field
        and item.value == as_value(value)
        and (field == "description" or item.page in snapshot.course_pages)
    ):
        return key
    return None


def coverage_refs(snapshot: Snapshot, dataset: Dataset) -> set[str]:
    if not snapshot.coverage_verified:
        return set()
    refs = set(snapshot.coverage_evidence_ids)
    evidence = [valid_ref(key, dataset, kind="coverage", source_id=snapshot.source_id) for key in refs]
    if not all(evidence) or {item.page for item in evidence} != set(snapshot.course_pages):
        return set()
    return refs


def identity_refs(row: CourseRow, snapshot: Snapshot, dataset: Dataset) -> set[str] | None:
    fields = ["name"] + (["code"] if row.code is not None else [])
    refs = {field_ref(row, field, snapshot, dataset) for field in fields}
    return refs if None not in refs else None


def matching_relations(change: Change, before: Snapshot, after: Snapshot):
    if not change.before or not change.after:
        return []
    return [
        relation
        for relation in [*before.relations, *after.relations]
        if (
            relation.before_code == change.before.code
            and relation.after_code == change.after.code
            and relation.evidence_id in change.evidence_ids
            and relation.entry_years is None
            and (relation.start_year is None or relation.start_year <= after.year)
            and (relation.end_year is None or relation.end_year >= after.year)
        )
    ]


def verified_change_refs(
    change: Change, before: Snapshot, after: Snapshot, dataset: Dataset
) -> set[str] | None:
    kinds = set(change.kinds)
    if not kinds or (len(kinds) > 1 and "UNCHANGED" in kinds):
        return None
    required = set()
    for row, snapshot in ((change.before, before), (change.after, after)):
        if row:
            refs = identity_refs(row, snapshot, dataset)
            if row not in snapshot.courses or refs is None:
                return None
            required.update(refs)

    if kinds & {"ADDED", "REMOVED"}:
        added = "ADDED" in kinds
        if (
            len(kinds - {"NEEDS_REVIEW"}) != 1
            or change.match_status != "UNMATCHED"
            or added != (change.before is None and change.after is not None)
            or not added and (change.before is None or change.after is not None)
        ):
            return None
        coverage = coverage_refs(before if added else after, dataset)
        return required | coverage if coverage and not change.candidate_ids else None

    if not change.before or not change.after or change.match_status != "CONFIRMED":
        return None
    old, new = change.before, change.after
    relations = matching_relations(change, before, after)
    if "REPLACED" in kinds:
        refs = {relation.evidence_id for relation in relations if relation.kind == "replacement"}
        return required | refs if refs and kinds == {"REPLACED"} else None

    same_evidence = {relation.evidence_id for relation in relations if relation.kind == "same"}
    stable_identity = (
        old.code is not None
        and old.code == new.code
        and catalog_label(old.name) == catalog_label(new.name)
        and sum(row.code == old.code for row in before.courses) == 1
        and sum(row.code == new.code for row in after.courses) == 1
    )
    if not stable_identity and not same_evidence:
        return None
    required.update(same_evidence)
    differences = set()
    for field, kind in FIELD_CHANGES.items():
        previous, current = getattr(old, field), getattr(new, field)
        if previous is None or current is None:
            if (previous is None) != (current is None) and "NEEDS_REVIEW" not in kinds:
                return None
            continue
        if as_value(previous) != as_value(current):
            differences.add(kind)
        refs = (field_ref(old, field, before, dataset), field_ref(new, field, after, dataset))
        if None in refs:
            return None
        if as_value(previous) != as_value(current) or "UNCHANGED" in kinds:
            required.update(refs)
    expected = kinds - {"NEEDS_REVIEW", "UNCHANGED"}
    if differences != expected or (not differences and not kinds & {"NEEDS_REVIEW", "UNCHANGED"}):
        return None
    return required


def validate_changes(
    changes: list[Change], before: Snapshot, after: Snapshot, dataset: Dataset
) -> list[Change]:
    known = {row.id for row in [*before.courses, *after.courses]}
    safe = []
    for change in changes:
        refs = [key for key in change.evidence_ids if (
            key in dataset.evidence and valid_ref(key, dataset, kind=dataset.evidence[key].kind)
        )]
        current = change.model_copy(update={
            "evidence_ids": refs,
            "candidate_ids": [row_id for row_id in change.candidate_ids if row_id in known],
        })
        if change.match_status in {"REVIEW", "ESTIMATED"}:
            safe.append(current)
            continue
        required = verified_change_refs(current, before, after, dataset)
        if required is not None and required <= set(refs):
            safe.append(current)
            continue
        safe.append(current.model_copy(update={
            "kinds": ["NEEDS_REVIEW"],
            "match_status": "REVIEW",
            "reason": "이 변경을 확정할 근거가 부족합니다. 두 요람의 과목 목록을 대조하거나 학과 사무실에 확인해 주세요.",
        }))
    return safe


def validate_patch(patch: Patch, changes: list[Change], after: Snapshot, request: AnalysisRequest) -> None:
    by_id = {item.id: item for item in changes}
    rules = {
        rule.evidence_id: rule for rule in after.applicability if request.entry_year in rule.entry_years
    }
    by_row = {row.id: row for row in after.courses}
    for impact in patch.impacts:
        change = by_id.get(impact.change_id)
        if not change:
            raise ValidationFailure("개인 패치노트에 연결된 근거가 부족해 결과를 표시하지 않았습니다.")
        courses = [change.before, change.after, *(by_row.get(key) for key in change.candidate_ids)]
        codes = {row.code for row in courses if row and row.code is not None}
        for key in set(impact.evidence_ids) - set(change.evidence_ids):
            if (
                key not in rules
                or rules[key].course_code not in codes
                or change.match_status not in {"CONFIRMED", "UNMATCHED"}
            ):
                raise ValidationFailure("입학연도에 적용되는 규정의 근거가 부족해 결과를 표시하지 않았습니다.")

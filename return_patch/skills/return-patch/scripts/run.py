import unicodedata

from return_patch.models import AnalysisRequest, Change, CourseRow, Impact, Patch, Snapshot


PRIORITY = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


def normalized_category(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def affected_courses(change: Change, rows: dict[str, CourseRow]) -> list[CourseRow]:
    known = [row for row in (change.before, change.after) if row is not None]
    known.extend(rows[row_id] for row_id in change.candidate_ids if row_id in rows)
    return list({row.id: row for row in known}.values())


def impact_question(
    change: Change,
    course: CourseRow,
    entry_year: int,
    *,
    planned: bool,
    completed: bool,
    required: bool,
) -> str:
    kinds = set(change.kinds)
    name = f"‘{course.name}’ 과목"
    if "NEEDS_REVIEW" in kinds or change.match_status in {"ESTIMATED", "REVIEW"}:
        if change.before and change.after:
            return (
                f"‘{change.before.name}’와 ‘{change.after.name}’의 동일과목 지정과 "
                f"{entry_year}학번 적용 범위를 확인할 수 있나요?"
            )
        return f"{name}의 학수번호와 동일·대체과목 지정 여부를 확인할 수 있나요?"
    if "REPLACED" in kinds and change.before and change.after:
        return (
            f"{entry_year}학번이 ‘{change.before.name}’ 대신 ‘{change.after.name}’를 "
            "이수할 때 적용 학기와 인정 조건은 무엇인가요?"
        )
    if planned and "REMOVED" in kinds:
        return (
            f"{name}이 복학할 학기에 개설되나요? "
            f"{entry_year}학번에게 적용되는 대체과목 지정이 있나요?"
        )
    if planned and "SEMESTER_CHANGED" in kinds:
        return f"{name}이 복학 학기에 실제 개설되며 수강할 수 있는지 확인할 수 있나요?"
    if required:
        return f"{entry_year}학번에 적용되는 {name}의 이수구분과 졸업요건은 무엇인가요?"
    if completed:
        return f"{name}의 기존 이수 내역이 현재 학수번호로 어떻게 인정되나요?"
    return f"수강신청 때 {name}의 현재 학수번호와 편성 학기를 어떻게 확인하나요?"


def run(
    request: AnalysisRequest,
    changes: list[Change],
    before: Snapshot,
    after: Snapshot,
    *,
    policy: dict,
) -> Patch:
    rows = {row.id: row for row in [*before.courses, *after.courses]}
    planned_ids = set(request.planned_ids)
    completed_ids = set(request.completed_ids)
    required_categories = {normalized_category(value) for value in policy["required_categories"]}
    planned_high = set(policy["high_priority_planned_changes"])
    required_high = set(policy["high_priority_required_changes"])
    completed_low = set(policy["low_priority_completed_changes"])
    matching_rules = [rule for rule in after.applicability if request.entry_year in rule.entry_years]

    impacts = []
    for change in changes:
        kinds = set(change.kinds)
        if kinds == {"UNCHANGED"}:
            continue
        relevant = affected_courses(change, rows)
        affected_ids = {row.id for row in relevant}
        planned = bool(affected_ids & planned_ids)
        completed = bool(affected_ids & completed_ids)
        required = any(
            normalized_category(row.category or "") in required_categories for row in relevant
        )
        if not (planned or completed or required):
            continue

        if (planned and kinds & planned_high) or (required and kinds & required_high):
            level = "HIGH"
        elif completed and not (planned or required) and kinds <= completed_low:
            level = "LOW"
        else:
            level = "MEDIUM"

        course = min(
            relevant,
            key=lambda row: (
                row.id not in planned_ids,
                row.id not in completed_ids,
                row != change.after,
            ),
        )
        reasons = []
        if planned:
            reasons.append("수강 예정으로 선택한 과목이 비교 대상에 포함됩니다.")
        if completed:
            reasons.append("이미 이수한 과목이 비교 대상에 포함됩니다.")
        if required:
            reasons.append("요람에서 전공필수로 편성된 과목이 비교 대상에 있습니다.")

        evidence = list(change.evidence_ids)
        if change.match_status in {"CONFIRMED", "UNMATCHED"}:
            codes = {row.code for row in relevant if row.code is not None}
            applicable = [rule for rule in matching_rules if rule.course_code in codes]
            for rule in applicable:
                reasons.append(f"{request.entry_year}학번 관련 규정이 확인됩니다. {rule.note}")
                evidence.append(rule.evidence_id)
        else:
            reasons.append("과목 관계와 입학연도 적용 여부를 추가 확인해야 합니다.")

        impacts.append(
            Impact(
                change_id=change.id,
                level=level,
                reason=" ".join(reasons),
                question=impact_question(
                    change,
                    course,
                    request.entry_year,
                    planned=planned,
                    completed=completed,
                    required=required,
                ),
                evidence_ids=list(dict.fromkeys(evidence)),
            )
        )

    impacts.sort(key=lambda item: (PRIORITY[item.level], item.change_id))
    questions = [impact.question for impact in impacts if impact.question]
    general_questions = [
        f"{request.entry_year}학번에게 적용되는 전공 이수 및 졸업요건을 확인하세요.",
        "복학 학기에 수강하려는 과목의 실제 개설 여부를 확인하세요.",
    ]
    limit = policy["maximum_checklist_items"]
    specific_questions = list(dict.fromkeys(questions))[: max(limit - len(general_questions), 0)]
    return Patch(
        impacts=impacts,
        checklist=[*specific_questions, *general_questions][:limit],
    )

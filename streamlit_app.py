from __future__ import annotations

from html import escape

import streamlit as st

from return_patch import workflow
from return_patch.models import (
    AFTER_LABEL,
    AFTER_YEAR,
    BEFORE_LABEL,
    BEFORE_YEAR,
    SOURCE_URLS,
    AnalysisRequest,
    Change,
    CourseRow,
    Options,
    Report,
    TraceEvent,
)


APP_STYLE = """
<style>
.stMainBlockContainer, .block-container {
    max-width: 1080px;
    padding-top: 2.5rem;
    padding-bottom: 3rem;
}
.rp-header {
    --brand-light: #b7d9fa;
    background: linear-gradient(120deg, #101c31 8%, #17335c 100%);
    border: 1px solid #244a71;
    border-radius: 18px;
    color: #f7faff;
    margin-bottom: 0.4rem;
    padding: clamp(1.25rem, 4vw, 2.25rem);
}
.rp-header h1 {
    color: #fff;
    font-size: clamp(2rem, 5vw, 3.2rem);
    font-weight: 750;
    letter-spacing: -0.045em;
    padding: 0;
}
.rp-header p { color: var(--brand-light); margin: 0; }
.rp-header .rp-school {
    font-size: 0.85rem;
    font-weight: 650;
    margin-bottom: 0.5rem;
}
.rp-versions {
    align-items: center;
    display: flex;
    flex-wrap: wrap;
    gap: 0.65rem 1rem;
    margin-top: 1.45rem;
}
.rp-version {
    background: #ffffff10;
    border: 1px solid #ffffff32;
    border-radius: 8px;
    color: #eef6ff;
    padding: 0.42rem 0.75rem;
}
.rp-version strong {
    color: #b8e1ff;
    font-variant-numeric: tabular-nums;
    margin-right: 0.45rem;
}
.rp-arrow { color: var(--brand-light); }
.rp-table {
    border-collapse: collapse;
    margin-bottom: 0.85rem;
    width: 100%;
}
.rp-table th, .rp-table td {
    border-bottom: 1px solid currentColor;
    border-bottom-color: color-mix(in srgb, currentColor 18%, transparent);
    font-size: 0.9rem;
    overflow-wrap: anywhere;
    padding: 0.42rem 0.55rem;
    text-align: left;
    vertical-align: top;
}
.rp-table tbody th { width: 23%; }
.rp-table .rp-changed {
    background-color: color-mix(in srgb, #4f93e8 14%, transparent);
}
.rp-table .rp-changed td { font-weight: 650; }
.rp-excerpt {
    font-size: 0.85rem;
    margin: 0.12rem 0 0.7rem;
    white-space: pre-wrap;
}
[data-testid="stMetricLabel"] { min-height: 2rem; }
[data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; }
</style>
"""

CHANGE_LABELS = {
    "ADDED": "목록에 추가",
    "REMOVED": "목록에서 사라짐",
    "RENAMED": "과목명 변경",
    "CODE_CHANGED": "학수번호 변경",
    "CREDIT_CHANGED": "학점 변경",
    "CATEGORY_CHANGED": "이수구분 변경",
    "SEMESTER_CHANGED": "편성 학년·학기 변경",
    "REPLACED": "공식 대체과목",
    "UNCHANGED": "변경 없음",
    "NEEDS_REVIEW": "확인 필요",
}

FIELD_LABELS = {
    "code": "학수번호",
    "name": "과목명",
    "description": "과목 설명",
    "credits": "학점",
    "category": "이수구분",
    "grade": "편성 학년",
    "semester": "편성 학기",
    "track": "과정·트랙",
}

MATCH_LABELS = {
    "CONFIRMED": "동일 과목 확인",
    "ESTIMATED": "동일 과목 추정",
    "UNMATCHED": "매칭 없음",
    "REVIEW": "추가 확인 필요",
}

IMPACT_LABELS = {"HIGH": "우선 확인", "MEDIUM": "확인 권장", "LOW": "참고"}
IMPACT_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


def render_header() -> None:
    st.html(APP_STYLE)
    st.html(
        f"""
        <header class="rp-header">
          <p class="rp-school">가천대학교 전공 교육과정</p>
          <h1>복학패치</h1>
          <p>휴학 전과 복학 시점 사이에 달라진 과목을 확인하세요.</p>
          <div class="rp-versions" aria-label="교육과정 비교 범위">
            <span class="rp-version"><strong>{BEFORE_YEAR}</strong> {escape(BEFORE_LABEL)}</span>
            <span class="rp-arrow" aria-hidden="true">→</span>
            <span class="rp-version"><strong>{AFTER_YEAR}</strong> {escape(AFTER_LABEL)}</span>
          </div>
        </header>
        """
    )


def course_label(course: CourseRow) -> str:
    details = [value for value in (course.code, course.track) if value]
    return f"{course.name} ({' · '.join(details)})" if details else course.name


def change_label(change: Change) -> str:
    before = change.before
    after = change.after
    if before is not None and after is not None and before.name != after.name:
        return f"{before.name} → {after.name}"
    course = after or before
    return course_label(course) if course is not None else f"비교 후보 {len(change.candidate_ids)}개"


def render_form(options: Options) -> AnalysisRequest | None:
    before = {course.id: course for course in options.before_courses}
    after = {course.id: course for course in options.after_courses}
    planned = after | before

    def planned_label(row_id: str) -> str:
        year = AFTER_YEAR if row_id in after else BEFORE_YEAR
        return f"{course_label(planned[row_id])} · {year} 요람"

    with st.form("return-patch-analysis"):
        st.subheader("나의 복학 정보")
        entry_year = st.selectbox(
            "입학연도",
            options=range(BEFORE_YEAR, 1899, -1),
            key="entry-year",
        )
        left, right = st.columns(2)
        with left:
            completed_ids = st.multiselect(
                "이미 이수한 과목 (선택)",
                list(before),
                format_func=lambda row_id: course_label(before[row_id]),
                placeholder="2023 요람에서 선택",
                key="completed-courses",
            )
        with right:
            planned_ids = st.multiselect(
                "수강 예정 과목 (선택)",
                list(planned),
                format_func=planned_label,
                placeholder="2023·2025 요람에서 선택",
                key="planned-courses",
            )
        submitted = st.form_submit_button("복학 패치 분석", type="primary")

    if submitted:
        return AnalysisRequest(
            entry_year=entry_year,
            completed_ids=completed_ids,
            planned_ids=planned_ids,
        )
    return None


def render_summary(report: Report) -> None:
    confirmed = [
        change for change in report.changes
        if change.match_status in {"CONFIRMED", "UNMATCHED"}
        and not {"UNCHANGED", "NEEDS_REVIEW"}.intersection(change.kinds)
    ]
    review_count = sum(
        change.match_status in {"ESTIMATED", "REVIEW"} or "NEEDS_REVIEW" in change.kinds
        for change in report.changes
    )
    cards = [
        ("확인된 변경 항목", len(confirmed)),
        ("목록에 추가", sum("ADDED" in change.kinds for change in confirmed)),
        ("목록에서 사라짐", sum("REMOVED" in change.kinds for change in confirmed)),
        ("과목명 변경", sum("RENAMED" in change.kinds for change in confirmed)),
    ]
    for column, (label, value) in zip(st.columns(len(cards)), cards):
        column.metric(label, value)

    related = len({impact.change_id for impact in report.patch.impacts})
    st.caption(f"내가 확인할 변경 {related}건 · 매칭 또는 근거 확인 필요 {review_count}건")

    priority = [impact for impact in report.patch.impacts if impact.level == "HIGH"]
    if priority:
        st.subheader("먼저 확인할 사항")
        for impact in priority[:3]:
            st.write(impact.question or impact.reason)


def render_comparison(change: Change) -> None:
    if change.before is None and change.after is None:
        return
    rows: list[str] = []
    for field, label in FIELD_LABELS.items():
        before = getattr(change.before, field, None)
        after = getattr(change.after, field, None)
        changed = before is not None and after is not None and before != after
        style = ' class="rp-changed"' if changed else ""
        before_label = str(before) if before is not None else "미확인" if change.before else "·"
        after_label = str(after) if after is not None else "미확인" if change.after else "·"
        rows.append(
            f'<tr{style}><th scope="row">{label}</th>'
            f"<td>{escape(before_label)}</td><td>{escape(after_label)}</td></tr>"
        )
    st.html(
        '<table class="rp-table" aria-label="과목 변경 전후 비교">'
        f"<thead><tr><th scope='col'>항목</th><th scope='col'>{BEFORE_YEAR}</th>"
        f"<th scope='col'>{AFTER_YEAR}</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def render_evidence(report: Report, evidence_ids: list[str]) -> None:
    evidence = {}
    for evidence_id in evidence_ids:
        item = report.evidence.get(evidence_id)
        if item is not None:
            evidence.setdefault((item.source_id, item.page, item.excerpt), item)
    if not evidence:
        return
    st.markdown("**원문 근거**")
    for item in evidence.values():
        source = report.sources[item.source_id]
        page = f"{'제공본' if source.is_excerpt else 'PDF'} {item.page}쪽"
        if item.printed_page is not None and (source.is_excerpt or str(item.page) != item.printed_page):
            page += f" · 요람 {item.printed_page}쪽"
        st.html(
            f'<a href="{escape(str(source.url), quote=True)}" target="_blank" rel="noopener noreferrer">'
            f"{escape(source.title)}</a> · {escape(page)}"
            + (f'<p class="rp-excerpt">{escape(item.excerpt)}</p>' if item.excerpt else "")
        )


def render_diff(report: Report, options: Options) -> None:
    course_rows = {course.id: course for course in options.before_courses + options.after_courses}
    available_kinds = {kind for change in report.changes for kind in change.kinds}
    selected_kinds = st.multiselect(
        "변경 유형",
        [kind for kind in CHANGE_LABELS if kind in available_kinds],
        format_func=CHANGE_LABELS.__getitem__,
        placeholder="선택한 유형만 보기",
        key="diff-kinds",
    )
    if selected_kinds:
        changes = [change for change in report.changes if set(selected_kinds).intersection(change.kinds)]
    else:
        changes = [change for change in report.changes if change.kinds != ["UNCHANGED"]]

    if not changes:
        if "UNCHANGED" in available_kinds:
            st.info("변경 유형에서 ‘변경 없음’을 선택하면 비교한 과목을 볼 수 있습니다.")
        else:
            st.info("표시할 과목이 없습니다.")
        return

    st.caption(f"{len(changes)}개 비교 항목. 비교 표에 과목 행이 없는 쪽은 ‘·’로 표시합니다.")
    impacts = {impact.change_id: impact for impact in report.patch.impacts}
    for change in changes:
        kinds = " · ".join(CHANGE_LABELS.get(kind, kind) for kind in change.kinds)
        with st.expander(f"{change_label(change)} · {kinds}"):
            match = MATCH_LABELS.get(change.match_status, change.match_status)
            if change.match_status == "CONFIRMED" and "REPLACED" in change.kinds:
                match = "공식 대체 지정 확인"
            impact = impacts.get(change.id)
            if impact is not None:
                match += f" · {IMPACT_LABELS.get(impact.level, impact.level)}"
            st.caption(match)
            st.write(change.reason)
            candidates = [course_rows[cid] for cid in change.candidate_ids if cid in course_rows]
            if candidates and (change.before is None or change.after is None):
                st.dataframe([
                    {
                        "요람": row.id.split("-", 1)[0],
                        "과목명": row.name,
                        "과정·트랙": row.track,
                        "학점": str(row.credits) if row.credits is not None else None,
                        "이수구분": row.category,
                        "편성 학년·학기": f"{row.grade}학년 {row.semester}학기" if row.grade and row.semester else None,
                    }
                    for row in candidates
                ], hide_index=True)
            else:
                render_comparison(change)
            render_evidence(report, change.evidence_ids)


def render_patch(report: Report) -> None:
    changes_by_id = {change.id: change for change in report.changes}
    if report.patch.impacts:
        st.subheader("내가 확인할 변경")
        for impact in sorted(report.patch.impacts, key=lambda item: IMPACT_ORDER.get(item.level, 3)):
            change = changes_by_id[impact.change_id]
            with st.expander(f"{IMPACT_LABELS.get(impact.level, impact.level)} · {change_label(change)}"):
                st.write(impact.reason)
                if impact.question:
                    st.markdown("**학과에 확인할 내용**")
                    st.write(impact.question)
                render_evidence(report, impact.evidence_ids)
    else:
        st.info("개인 패치노트에 표시할 변경이 없습니다. 교육과정 Diff에서 전체 비교 결과를 확인할 수 있습니다.")

    if report.patch.checklist:
        st.subheader("복학 전 체크리스트")
        for index, item in enumerate(report.patch.checklist, 1):
            st.write(f"{index}. {item}")


def render_events(events: list[TraceEvent]) -> None:
    if not events:
        st.caption("기록된 실행 단계가 없습니다.")
        return
    st.table(
        [
            {
                "구성": event.component,
                "단계": event.action,
                "결과": event.status,
                "시간 (ms)": event.duration_ms,
                "상세": event.detail,
            }
            for event in events
        ]
    )


def render_report(report: Report, options: Options) -> None:
    summary, diff, patch, logs = st.tabs(["요약", "교육과정 Diff", "내 패치노트", "실행 로그"])
    with summary:
        render_summary(report)
    with diff:
        render_diff(report, options)
    with patch:
        render_patch(report)
    with logs:
        render_events(report.events)


def render_error(error: workflow.AnalysisError) -> None:
    st.warning(error.message)
    if error.events:
        with st.expander("실행 로그"):
            render_events(error.events)


def render_source_links() -> None:
    st.link_button("2023 공식 전공 요람 열기", SOURCE_URLS[BEFORE_YEAR])
    st.link_button("2025 공식 전공 요람 열기", SOURCE_URLS[AFTER_YEAR])


def main() -> None:
    st.set_page_config(page_title="복학패치 | 가천대학교", page_icon="📘", layout="wide")
    render_header()
    try:
        options = workflow.get_options()
    except workflow.AnalysisError as error:
        st.session_state.pop("patch-report", None)
        render_error(error)
        render_source_links()
        return

    if all(course.code is None for course in options.before_courses + options.after_courses):
        st.caption("두 요람의 과목 표에 학수번호가 없어, 과목명과 원문 근거를 바탕으로 대응 후보를 보여줍니다.")
    request = render_form(options)
    if request is not None:
        st.session_state.pop("patch-report", None)
        try:
            with st.spinner("요람을 조회해 변경 근거를 확인하고 있습니다."):
                report = workflow.analyze(request)
                st.session_state["patch-report"] = (request.entry_year, report)
        except workflow.AnalysisError as error:
            render_error(error)
            render_source_links()

    if "patch-report" in st.session_state:
        entry_year, report = st.session_state["patch-report"]
        st.caption(f"{entry_year}학번 기준 비교 결과")
        render_report(report, options)


if __name__ == "__main__":
    main()

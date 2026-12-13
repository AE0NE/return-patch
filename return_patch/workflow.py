import asyncio
import logging
import sys
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from return_patch.dataset import DATA_PATH, ROOT, DatasetUnavailable, load_dataset
from return_patch.hooks import ValidationFailure, validate_changes, validate_documents, validate_input, validate_patch
from return_patch.models import (
    AFTER_YEAR, BEFORE_YEAR, AnalysisRequest, Change, Dataset, Evidence,
    Options, Report, Snapshot, TraceEvent,
)
from return_patch.semantic_review import model_settings, prioritize
from return_patch.skill_runtime import load_skill


logger = logging.getLogger(__name__)


class AnalysisError(Exception):
    def __init__(self, message: str, events: list[TraceEvent]):
        super().__init__(message)
        self.message = message
        self.events = events


@contextmanager
def trace(events: list[TraceEvent], component, action: str, detail: str = ""):
    started = perf_counter()
    result = {"status": "PASS", "detail": detail}
    try:
        yield result
    except Exception:
        result["status"] = "FAIL"
        raise
    finally:
        events.append(TraceEvent(
            component=component,
            action=action,
            status=result["status"],
            duration_ms=round((perf_counter() - started) * 1000, 1),
            detail=result["detail"],
        ))


def get_options() -> Options:
    try:
        dataset = load_dataset()
        before, after = (dataset.snapshots[year] for year in (BEFORE_YEAR, AFTER_YEAR))
        validate_documents(before, after, dataset)
    except (DatasetUnavailable, ValidationFailure) as exc:
        raise AnalysisError(str(exc), []) from exc
    return Options(before_courses=before.courses, after_courses=after.courses)


async def call(client: Client, events: list[TraceEvent], tool: str, arguments: dict, detail: str):
    with trace(events, "MCP", tool, detail):
        response = await client.call_tool(tool, arguments)
        if response.is_error or response.data is None:
            raise ValueError("MCP tool returned no structured data")
        return response.data


def run_skill(events: list[TraceEvent], name: str, *args):
    with trace(events, "SKILL", name) as receipt:
        invoke, revision = load_skill(name)
        receipt["detail"] = revision
        return invoke(*args)


async def get_evidence(
    client: Client, events: list[TraceEvent], dataset: Dataset, ids: set[str]
) -> dict[str, Evidence]:
    found = {}
    ordered = sorted(ids)
    for start in range(0, len(ordered), 60):
        keys = ordered[start:start + 60]
        values = await call(client, events, "get_source_evidence", {"evidence_ids": keys}, f"근거 {len(keys)}건 조회")
        for key in keys:
            if key in dataset.evidence and values.get(key) == dataset.evidence[key].model_dump(mode="json"):
                found[key] = dataset.evidence[key]
    return found


async def review_candidates(
    client: Client,
    events: list[TraceEvent],
    changes: list[Change],
    snapshots: tuple[Snapshot, Snapshot],
) -> list[Change]:
    uncertain = [change for change in changes if "NEEDS_REVIEW" in change.kinds]
    ids = {
        row.id for change in uncertain for row in (change.before, change.after) if row
    } | {key for change in uncertain for key in change.candidate_ids}
    detail_by_id = {}
    for snapshot in snapshots:
        rows = {row.id: row for row in snapshot.courses if row.id in ids}
        keys = sorted(rows)[:12]
        if keys:
            values = await call(
                client, events, "search_course",
                {"year": snapshot.year, "course_ids": keys},
                f"{snapshot.year}년 후보 {len(keys)}개 추가 조회",
            )
            for value in values:
                row = rows.get(value.get("id"))
                if row and value == row.model_dump(mode="json"):
                    detail_by_id[row.id] = list(row.evidence.values())
    for change in uncertain:
        affected = {row.id for row in (change.before, change.after) if row} | set(change.candidate_ids)
        change.evidence_ids = list(dict.fromkeys([
            *change.evidence_ids,
            *(key for row_id in sorted(affected) for key in detail_by_id.get(row_id, [])),
        ]))
    return changes


async def run_analysis(
    request: AnalysisRequest, data_path: Path = DATA_PATH, *, allow_fixtures: bool = False
) -> Report:
    events: list[TraceEvent] = []
    try:
        with trace(events, "HOOK", "Input Validation", "학과·학년도와 과목 선택 확인"):
            dataset = load_dataset(data_path, allow_fixtures=allow_fixtures)
            validate_input(request, dataset)
        args = ["-m", "return_patch.mcp_server", "--data", str(data_path.resolve())]
        if allow_fixtures:
            args.append("--allow-fixtures")
        transport = StdioTransport(sys.executable, args, cwd=str(ROOT), keep_alive=False)
        started = perf_counter()
        async with Client(transport, timeout=8, init_timeout=12, mode="legacy") as client:
            init = client.initialize_result
            events.append(TraceEvent(
                component="MCP",
                action="initialize",
                status="PASS",
                duration_ms=round((perf_counter() - started) * 1000, 1),
                detail=f"stdio · {init.server_info.name} · {init.protocol_version}",
            ))
            snapshots = []
            for year in (request.before_year, request.after_year):
                value = await call(
                    client, events, "get_curriculum",
                    {"year": year, "department_id": request.department_id},
                    f"{year}년 교육과정 조회",
                )
                snapshots.append(Snapshot.model_validate(value))
            before, after = snapshots
            with trace(events, "HOOK", "Document Validation", "판본·학과·교육과정 범위 확인"):
                validate_documents(before, after, dataset)
            changes = run_skill(events, "curriculum-diff", before, after)
            changes = await review_candidates(client, events, changes, (before, after))
            patch = run_skill(events, "return-patch", request, changes, before, after)

            evidence_ids = {key for change in changes for key in change.evidence_ids}
            evidence_ids.update(key for impact in patch.impacts for key in impact.evidence_ids)
            evidence_ids.update(
                key for change in changes for row in (change.before, change.after) if row
                for key in row.evidence.values()
            )
            evidence = await get_evidence(client, events, dataset, evidence_ids)
            missing = evidence_ids - evidence.keys()
            if missing:
                evidence.update(await get_evidence(client, events, dataset, missing))
            verified = dataset.model_copy(update={"evidence": evidence})
            settings = None if allow_fixtures else model_settings()
            if settings and any(change.match_status == "REVIEW" for change in changes):
                with trace(events, "SKILL", "Curriculum Diff 후보 검토") as model_receipt:
                    changes, model_receipt["detail"] = await asyncio.to_thread(
                        prioritize, changes, before, after, verified, *settings
                    )
            with trace(events, "HOOK", "Evidence Validation", "전후 값과 원문 근거 확인") as receipt:
                checked = validate_changes(changes, before, after, verified)
                downgraded = sum(old.kinds != new.kinds or old.match_status != new.match_status
                                 for old, new in zip(changes, checked, strict=True))
                verified_after = after.model_copy(update={
                    "applicability": [rule for rule in after.applicability if rule.evidence_id in evidence]
                })
                if checked != changes or verified_after != after:
                    patch = run_skill(events, "return-patch", request, checked, before, verified_after)
                validate_patch(patch, checked, verified_after, request)
                if downgraded or missing - evidence.keys():
                    receipt["status"] = "REVIEW"
                    receipt["detail"] = f"검토로 전환한 항목 {downgraded}건"
            return Report(
                changes=checked, patch=patch, sources=dataset.sources, evidence=evidence, events=events
            )
    except (DatasetUnavailable, ValidationFailure) as exc:
        raise AnalysisError(str(exc), events) from exc
    except Exception as exc:
        logger.warning("Curriculum analysis failed (%s)", type(exc).__name__)
        if not events or events[-1].status != "FAIL":
            events.append(TraceEvent(
                component="MCP", action="연결 또는 응답 확인", status="FAIL", duration_ms=0,
                detail="요청 처리 중 오류가 발생했습니다.",
            ))
        raise AnalysisError("요람 분석을 마치지 못했습니다. 잠시 뒤 다시 시도해 주세요.", events) from exc


def analyze(request: AnalysisRequest) -> Report:
    return asyncio.run(run_analysis(request))

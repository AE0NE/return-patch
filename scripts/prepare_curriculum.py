"""Extract the approved catalog pages and build the dataset from a human review."""

import argparse
import hashlib
import json
import re
import sys
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from unicodedata import normalize

import pymupdf
from pydantic import Field

from return_patch.dataset import DATA_PATH
from return_patch.hooks import as_value, catalog_label, validate_documents
from return_patch.models import (
    AFTER_YEAR,
    BEFORE_YEAR,
    DEPARTMENT_ID,
    SOURCE_URLS,
    ApplicabilityRule,
    CourseRow,
    Dataset,
    Evidence,
    Model,
    OfficialRelation,
    Snapshot,
    SourceDocument,
)


COURSE_FIELDS = frozenset({"code", "name", "description", "credits", "category", "grade", "semester", "track"})


class ReviewExcerpt(Model):
    page: int = Field(gt=0)
    printed_page: str | None = None
    excerpt: str = Field(min_length=1)
    bbox: tuple[float, float, float, float] | None = None
    mode: Literal["text", "visual"] = "text"


class ReviewedRecord(Model):
    values: dict[str, object]
    evidence: dict[str, ReviewExcerpt]


class ReviewedStatement(Model):
    values: dict[str, object]
    evidence: ReviewExcerpt


class ReviewedVersion(Model):
    year: Literal[2023, 2025]
    pdf: Path
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    title: str = Field(min_length=1)
    is_excerpt: bool = False
    department_name: str = Field(min_length=1)
    edition: ReviewExcerpt
    department: ReviewExcerpt
    coverage_verified: bool
    coverage: list[ReviewExcerpt] = Field(min_length=1)
    courses: list[ReviewedRecord] = Field(min_length=1)
    relations: list[ReviewedStatement] = Field(default_factory=list)
    applicability: list[ReviewedStatement] = Field(default_factory=list)


class Review(Model):
    reviewed: Literal[True]
    scope: str = Field(min_length=1)
    versions: list[ReviewedVersion] = Field(min_length=2, max_length=2)


def compact(text: str) -> str:
    return "".join(normalize("NFKC", text).split())


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def page_selection(spec: str, page_count: int) -> list[int]:
    pages = set()
    for part in spec.split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part.strip())
        if not match:
            raise ValueError(f"Invalid physical page range: {part}")
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if not 1 <= start <= end <= page_count:
            raise ValueError(f"Page range {part} is outside the document (1–{page_count}).")
        pages.update(range(start, end + 1))
    return sorted(pages)


def find_pages(pdf: Path, term: str) -> list[int]:
    target = compact(term).casefold()
    if not target:
        raise ValueError("Supply a heading or phrase to find.")
    with pymupdf.open(pdf) as document:
        return [page.number + 1 for page in document if target in compact(page.get_text()).casefold()]


def extract_pages(pdf: Path, selection: str, render_dir: Path | None) -> dict:
    content = pdf.read_bytes()
    pages = []
    with pymupdf.open(stream=content, filetype="pdf") as document:
        for number in page_selection(selection, document.page_count):
            page = document[number - 1]
            if render_dir is not None:
                render_dir.mkdir(parents=True, exist_ok=True)
                page.get_pixmap(dpi=144).save(render_dir / f"{pdf.stem}-{number:04d}.png")
            pages.append({
                "page": number,
                "pdf_page_label": page.get_label() or None,
                "text": page.get_text(sort=True),
                "tables": [table.extract() for table in page.find_tables().tables],
            })
        return {"sha256": sha256(content), "page_count": document.page_count, "pages": pages}


def checked_excerpt(reference: ReviewExcerpt, document: pymupdf.Document) -> str:
    if reference.page > document.page_count:
        raise ValueError(f"Page {reference.page} exceeds the PDF page count.")
    page = document[reference.page - 1]
    clip = pymupdf.Rect(reference.bbox) if reference.bbox else page.rect
    if clip.is_empty or not page.rect.contains(clip):
        raise ValueError(f"The evidence rectangle on page {reference.page} lies outside that page.")
    if reference.mode == "visual":
        if reference.bbox is None:
            raise ValueError(f"Visual evidence on page {reference.page} needs a bounding box.")
        return reference.excerpt
    phrase = compact(reference.excerpt)
    if not any(phrase in compact(page.get_text(clip=clip, sort=sort)) for sort in (True, False)):
        raise ValueError(f"Excerpt could not be found on physical page {reference.page}: {reference.excerpt!r}")
    return reference.excerpt


def supports_value(field: str, value: object, excerpt: str) -> bool:
    normalized = normalize("NFKC", excerpt)
    if field in {"credits", "grade", "semester"}:
        return any(Decimal(part) == Decimal(value) for part in re.findall(r"\d+(?:\.\d+)?", normalized))
    if field == "code":
        return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(compact(str(value)))}(?![A-Za-z0-9])", normalized))
    return compact(str(value)) in compact(normalized)


def build_version(
    version: ReviewedVersion,
    document: pymupdf.Document,
    source: SourceDocument,
    scope: str,
    evidence: dict[str, Evidence],
) -> Snapshot:
    edition = checked_excerpt(version.edition, document)
    department = checked_excerpt(version.department, document)
    if not re.search(rf"(?<!\d){version.year}(?!\d)", normalize("NFKC", edition)):
        raise ValueError(f"The year {version.year} is not in its edition excerpt.")
    if catalog_label(version.department_name) not in catalog_label(department):
        raise ValueError(f"The label {version.department_name!r} is not in its department excerpt.")

    def record(key: str, reference: ReviewExcerpt, kind, **details) -> str:
        evidence[key] = Evidence(
            id=key,
            source_id=source.id,
            page=reference.page,
            printed_page=reference.printed_page,
            excerpt=checked_excerpt(reference, document),
            kind=kind,
            **details,
        )
        return key

    record(f"{source.id}:edition", version.edition, "coverage")
    record(f"{source.id}:department", version.department, "coverage")
    course_pages = sorted({reference.page for reference in version.coverage})
    if len(course_pages) != len(version.coverage):
        raise ValueError(f"Supply one coverage excerpt per course-table page for {version.year}.")
    coverage_ids = [
        record(f"{source.id}:coverage:{reference.page}", reference, "coverage")
        for reference in version.coverage
    ]

    courses = []
    for position, reviewed in enumerate(version.courses, 1):
        row_id = f"{version.year}-{position:04d}"
        if reviewed.values.keys() - COURSE_FIELDS:
            raise ValueError(f"Unsupported course fields for {row_id}.")
        row = CourseRow.model_validate({"id": row_id, "code": None, **reviewed.values, "evidence": {}})
        present = {field for field in COURSE_FIELDS if getattr(row, field) is not None}
        if reviewed.evidence.keys() != present:
            raise ValueError(f"Every supplied field needs a source excerpt for {row_id}.")
        refs = {}
        for field, reference in reviewed.evidence.items():
            value = getattr(row, field)
            if field != "description" and reference.page not in course_pages:
                raise ValueError(f"Field {row_id}/{field} is outside the reviewed course-table pages.")
            if not supports_value(field, value, reference.excerpt):
                raise ValueError(f"Excerpt does not support the value for {row_id}/{field}.")
            refs[field] = record(
                f"{row_id}:{field}", reference, "field",
                row_id=row_id, field=field, value=as_value(value),
            )
        courses.append(row.model_copy(update={"evidence": refs}))

    relations = []
    for index, statement in enumerate(version.relations, 1):
        key = record(f"{source.id}:relation:{index}", statement.evidence, "relation")
        relation = OfficialRelation.model_validate({**statement.values, "evidence_id": key})
        if not all(supports_value("code", code, statement.evidence.excerpt)
                   for code in (relation.before_code, relation.after_code)):
            raise ValueError(f"The relation excerpt needs both course codes ({key}).")
        relations.append(relation)

    applicability = [
        ApplicabilityRule.model_validate({
            **statement.values,
            "evidence_id": record(f"{source.id}:applicability:{index}", statement.evidence, "applicability"),
        })
        for index, statement in enumerate(version.applicability, 1)
    ]
    return Snapshot(
        year=version.year,
        department_id=DEPARTMENT_ID,
        department_name=version.department_name,
        scope=scope,
        source_id=source.id,
        course_pages=course_pages,
        coverage_evidence_ids=coverage_ids,
        coverage_verified=version.coverage_verified,
        courses=courses,
        relations=relations,
        applicability=applicability,
    )


def build_dataset(review_path: Path) -> Dataset:
    review = Review.model_validate_json(review_path.read_bytes())
    if {version.year for version in review.versions} != {BEFORE_YEAR, AFTER_YEAR}:
        raise ValueError("Review exactly one 2023 edition and one 2025 edition.")
    if len({version.sha256 for version in review.versions}) != len(review.versions):
        raise ValueError("The 2023 and 2025 editions must be separate PDF files.")
    origin = review_path.resolve().parent
    sources, snapshots, evidence = {}, {}, {}
    with ExitStack() as documents:
        for version in review.versions:
            pdf = (origin / version.pdf).read_bytes()
            if sha256(pdf) != version.sha256:
                raise ValueError(f"The PDF SHA-256 does not match the reviewed {version.year} edition.")
            document = documents.enter_context(pymupdf.open(stream=pdf, filetype="pdf"))
            if not document.is_pdf or document.needs_pass:
                raise ValueError(f"The {version.year} source must be a readable PDF.")
            source = SourceDocument(
                id=f"gachon-{version.year}",
                title=version.title,
                url=SOURCE_URLS[version.year],
                year=version.year,
                sha256=version.sha256,
                page_count=document.page_count,
                is_excerpt=version.is_excerpt,
            )
            sources[source.id] = source
            snapshots[version.year] = build_version(version, document, source, review.scope, evidence)
    dataset = Dataset(sources=sources, snapshots=snapshots, evidence=evidence)
    validate_documents(snapshots[BEFORE_YEAR], snapshots[AFTER_YEAR], dataset)
    return dataset


def write_dataset(dataset: Dataset, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            temporary.write(dataset.model_dump_json(indent=2) + "\n")
            temporary.close()
            pending.replace(output)
        finally:
            pending.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    find = commands.add_parser("find", help="Locate a heading in searchable PDF text")
    find.add_argument("pdf", type=Path)
    find.add_argument("term")
    extract = commands.add_parser("extract", help="Extract text and table candidates from selected pages")
    extract.add_argument("pdf", type=Path)
    extract.add_argument("--pages", required=True, help="Physical page numbers, e.g. 1,4-7")
    extract.add_argument("--render-dir", type=Path)
    build = commands.add_parser("build", help="Validate a review and publish the offline curriculum JSON")
    build.add_argument("--review", type=Path, required=True)
    build.add_argument("--output", type=Path, default=DATA_PATH)

    args = parser.parse_args()
    try:
        if args.command == "find":
            print(json.dumps(find_pages(args.pdf, args.term)))
        elif args.command == "extract":
            print(json.dumps(extract_pages(args.pdf, args.pages, args.render_dir), ensure_ascii=False, indent=2))
        else:
            if args.output.suffix.lower() != ".json" or args.review.resolve() == args.output.resolve():
                raise ValueError("Choose a dataset JSON output path separate from the review file.")
            dataset = build_dataset(args.review)
            write_dataset(dataset, args.output)
            print(args.output)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Could not prepare curriculum: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import argparse
from pathlib import Path

from fastmcp import FastMCP

from return_patch.dataset import DATA_PATH, load_dataset
from return_patch.models import DEPARTMENT_ID, Dataset


def make_server(dataset: Dataset) -> FastMCP:
    server = FastMCP("Return Patch Curriculum")

    @server.tool
    def list_years() -> list[int]:
        """List the prepared Gachon curriculum editions."""
        return sorted(dataset.snapshots)

    @server.tool
    def list_departments() -> dict[str, dict[int, str]]:
        """List the source labels of the one supported academic program."""
        return {DEPARTMENT_ID: {year: item.department_name for year, item in dataset.snapshots.items()}}

    @server.tool
    def get_curriculum(year: int, department_id: str) -> dict:
        """Load the reviewed curriculum snapshot for the requested year and department."""
        snapshot = dataset.snapshots[year]
        if snapshot.department_id != department_id:
            raise ValueError("Department does not match the requested curriculum.")
        return snapshot.model_dump(mode="json")

    @server.tool
    def search_course(year: int, course_ids: list[str]) -> list[dict]:
        """Look up up to twelve course rows by their catalog row IDs."""
        if len(course_ids) > 12:
            raise ValueError("At most twelve course IDs are accepted.")
        ids = set(course_ids)
        return [row.model_dump(mode="json") for row in dataset.snapshots[year].courses if row.id in ids]

    @server.tool
    def get_source_evidence(evidence_ids: list[str]) -> dict[str, dict]:
        """Read up to sixty verified page excerpts by evidence ID."""
        if len(evidence_ids) > 60:
            raise ValueError("At most sixty evidence IDs are accepted.")
        return {
            key: dataset.evidence[key].model_dump(mode="json")
            for key in evidence_ids
            if key in dataset.evidence
        }

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Return Patch MCP stdio server")
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    parser.add_argument("--allow-fixtures", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    dataset = load_dataset(args.data, allow_fixtures=args.allow_fixtures)
    make_server(dataset).run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()

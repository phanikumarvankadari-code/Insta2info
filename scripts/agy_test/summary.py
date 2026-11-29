"""Print a comparison of the agy results and write them as readable notes."""
import json
import sys
from pathlib import Path


def load(results: Path):
    for path in sorted(results.glob("*.json")):
        if path.name.endswith(".failed.json"):
            continue
        case_id, pass_name = path.stem.rsplit(".", 1)
        data = json.loads(path.read_text(encoding="utf-8"))
        yield case_id, pass_name, data


def main() -> None:
    results = Path(sys.argv[1])
    rows = list(load(results))
    if not rows:
        print("No successful results yet.")
        return

    notes = ["# agy test results", ""]
    print(f"{'video':<24} {'pass':<7} {'seconds':>7} {'tokens':>8} {'frames':>6} {'screen':>6}")
    total_tokens = 0
    for case_id, pass_name, data in rows:
        record = data["structured_output"]
        tokens = (data.get("usage") or {}).get("total_tokens") or 0
        total_tokens += tokens
        print(
            f"{case_id[:24]:<24} {pass_name:<7} {data.get('duration_seconds') or 0:>7.0f} {tokens:>8} "
            f"{len(record.get('frames_viewed') or []):>6} {len(record.get('screen_text_seen') or []):>6}"
        )
        notes += [f"## {case_id} ({pass_name})", "", "```json",
                  json.dumps(record, ensure_ascii=False, indent=2), "```", ""]

    (results / "records.md").write_text("\n".join(notes), encoding="utf-8")
    print(f"\n{len(rows)} results, {total_tokens} tokens in total.")
    print(f"Read the records in {results / 'records.md'}")


if __name__ == "__main__":
    main()

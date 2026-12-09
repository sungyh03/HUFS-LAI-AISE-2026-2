"""Role C: 복구에 필요한 최소 JSONL 기록. 일반 로깅 시스템이 아니다."""

import json
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath

from models import JournalEntry


def append_entry(journal_path: str, entry: JournalEntry) -> None:
    """절대 JSONL 경로 + 기록 -> None. TODO: 한 줄 추가 후 내구 저장.

    같은 (job_id, seq_no)는 같은 작업. PENDING/COMMITTED를 차례로 추가한다.
    created_dirs는 이번 작업이 만든 폴더만 기록; 폴더 생성 중 중단도 고려한다.
    """
    raise NotImplementedError("TODO: append_entry")


def _absolute_path(value: object) -> bool:
    return isinstance(value, str) and (
        PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute()
    )


def _parse_entry(line: str) -> JournalEntry:
    entry = json.loads(line)
    if not isinstance(entry, dict) or not JournalEntry.__required_keys__ <= entry.keys():
        raise ValueError("필수 필드가 없는 기록입니다.")
    text_fields = ("job_id", "plan_id", "file_id", "action", "status", "timestamp", "message")
    if not all(isinstance(entry[key], str) for key in text_fields):
        raise ValueError("문자열 필드 형식이 올바르지 않습니다.")
    if type(entry["seq_no"]) is not int or entry["seq_no"] < 0:
        raise ValueError("seq_no는 0 이상의 정수여야 합니다.")
    statuses = {"PENDING", "COMMITTED", "ROLLED_BACK", "FAILED", "CONFLICT"}
    if entry["action"] not in {"symlink", "move"} or entry["status"] not in statuses:
        raise ValueError("작업 유형 또는 상태가 올바르지 않습니다.")
    if not _absolute_path(entry["src_abs_path"]) or not _absolute_path(entry["dst_abs_path"]):
        raise ValueError("원본과 대상은 절대 경로여야 합니다.")
    if not isinstance(entry["created_dirs"], list) or not all(
        _absolute_path(path) for path in entry["created_dirs"]
    ):
        raise ValueError("created_dirs는 절대 경로 목록이어야 합니다.")
    if datetime.fromisoformat(entry["timestamp"]).utcoffset() != timedelta(0):
        raise ValueError("timestamp는 UTC ISO 8601 형식이어야 합니다.")
    return entry


def read_entries(journal_path: str) -> list[JournalEntry]:
    """절대 JSONL 경로 -> 기록 순서의 전체 목록. TODO: 스키마/상태 전이 검증.

    읽을 때 스키마와 작업 매핑을 검증한다. 상태 전이 검증은 복구 구현과 함께 한다.
    없는 파일은 FileNotFoundError. 빈 파일은 []; 손상된 기록은 ValueError.
    """
    path = Path(journal_path)
    if not path.is_absolute():
        raise ValueError("실행 기록에 절대 경로가 필요합니다.")

    entries: list[JournalEntry] = []
    operations: dict[int, tuple[str, ...]] = {}
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, start=1):
            if not raw.strip():
                continue
            try:
                entry = _parse_entry(raw.decode("utf-8-sig" if number == 1 else "utf-8"))
                if entries and entry["job_id"] != entries[0]["job_id"]:
                    raise ValueError("한 기록에 여러 작업 ID가 있습니다.")
                identity = (
                    entry["plan_id"], entry["file_id"], entry["src_abs_path"],
                    entry["dst_abs_path"], entry["action"],
                )
                if operations.setdefault(entry["seq_no"], identity) != identity:
                    raise ValueError("같은 작업의 파일 경로나 작업 유형이 바뀌었습니다.")
            except ValueError as error:
                raise ValueError(f"실행 기록 {number}번째 줄: {error}") from error
            entries.append(entry)
    return entries

"""실행 기록에서 확인 가능한 파일 변화와 Tk 리플레이 화면."""

import tkinter as tk
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from tkinter import ttk

from models import Action, JournalEntry

_ACTION_LABELS = {"symlink": "심링크 생성", "move": "파일 이동"}
_STATUS_LABELS = {
    "PENDING": "완료 기록 없음",
    "COMMITTED": "성공",
    "ROLLED_BACK": "되돌림",
    "FAILED": "실패",
    "CONFLICT": "충돌",
}


def replay_steps(entries: list[JournalEntry]) -> list[JournalEntry]:
    """작업별 마지막 상태를 그 상태가 기록된 순서대로 반환한다."""
    latest: dict[tuple[str, int], JournalEntry] = {}
    for entry in reversed(entries):
        key = entry["job_id"], entry["seq_no"]
        latest.setdefault(key, entry)
    return list(reversed(latest.values()))


def _logged_path(value: str) -> PurePath:
    """다른 OS에서 만들어진 기록도 디스크 조회 없이 경로로 해석한다."""
    windows_path = PureWindowsPath(value)
    if windows_path.is_absolute():
        return windows_path
    return PurePosixPath(value)


def visible_files(steps: list[JournalEntry], position: int) -> dict[PurePath, Action]:
    """현재 단계까지 성공한 작업으로 추가된 파일 경로만 반환한다."""
    files: dict[PurePath, Action] = {}
    for entry in steps[:position]:
        if entry["status"] != "COMMITTED":
            continue
        if entry["action"] == "move":
            files.pop(_logged_path(entry["src_abs_path"]), None)
        files[_logged_path(entry["dst_abs_path"])] = entry["action"]
    return files


def _draw_tree(tree: ttk.Treeview, files: dict[PurePath, Action]) -> None:
    tree.delete(*tree.get_children())
    folders: dict[PurePath, str] = {}
    for path, action in files.items():
        parent = ""
        for folder in reversed(path.parents):
            if folder not in folders:
                folders[folder] = tree.insert(
                    parent, "end", text=folder.name or folder.anchor, open=True
                )
            parent = folders[folder]
        tree.insert(parent, "end", text=path.name, values=(_ACTION_LABELS[action],))


def show_replay(parent: tk.Misc, steps: list[JournalEntry]) -> tk.Toplevel:
    """기록에서 만든 단계와 화면 상태를 사용해 정리 작업을 재생한다."""
    window = tk.Toplevel(parent)
    window.title(f"정리 작업 리플레이 · {steps[0]['job_id'] if steps else '빈 기록'}")
    window.geometry("780x530")
    panel = ttk.Frame(window, padding=10)
    panel.pack(fill="both", expand=True)

    position = 0
    timer = None
    progress_text = tk.StringVar(master=window)
    ttk.Label(panel, textvariable=progress_text).pack(anchor="w")
    progress = ttk.Progressbar(panel, maximum=len(steps) or 1)
    progress.pack(fill="x", pady=(2, 8))

    details = ttk.Frame(panel)
    details.pack(fill="x", pady=6)
    details.columnconfigure(1, weight=1)
    fields = {}
    for row, title in enumerate(("원본 경로", "대상 경로", "작업 유형", "결과", "메시지")):
        value = tk.StringVar(master=window)
        fields[title] = value
        ttk.Label(details, text=title).grid(row=row, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(details, textvariable=value, state="readonly").grid(
            row=row, column=1, sticky="ew", pady=2
        )

    controls = ttk.Frame(panel)
    controls.pack(fill="x", pady=5)
    changes = ttk.LabelFrame(panel, text="이 단계까지 기록으로 확인된 파일 변화", padding=5)
    changes.pack(fill="both", expand=True)
    tree = ttk.Treeview(changes, columns=("action",))
    tree.heading("#0", text="경로")
    tree.heading("action", text="작업 유형")
    tree.column("action", width=120, stretch=False)
    vertical = ttk.Scrollbar(changes, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vertical.set)
    vertical.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)

    def refresh() -> None:
        progress_text.set(
            f"{position} / {len(steps)} 단계" if steps else "이 기록에 재생할 단계가 없습니다."
        )
        progress.configure(value=position)
        values = ("", "", "", "", "")
        if position:
            step = steps[position - 1]
            values = (
                step["src_abs_path"],
                step["dst_abs_path"],
                _ACTION_LABELS[step["action"]],
                f"{_STATUS_LABELS[step['status']]} ({step['status']})",
                step["message"],
            )
        for field, value in zip(fields.values(), values):
            field.set(value)
        _draw_tree(tree, visible_files(steps, position))
        for button, enabled in (
            (play_button, timer is None and position < len(steps)),
            (pause_button, timer is not None),
            (previous_button, position > 0),
            (next_button, position < len(steps)),
            (reset_button, position > 0),
        ):
            button.state(["!disabled" if enabled else "disabled"])

    def pause() -> None:
        nonlocal timer
        if timer is not None:
            window.after_cancel(timer)
            timer = None

    def pause_playback() -> None:
        pause()
        refresh()

    def seek(new_position: int) -> None:
        nonlocal position
        pause()
        position = max(0, min(new_position, len(steps)))
        refresh()

    def advance() -> None:
        nonlocal position, timer
        timer = None
        if position < len(steps):
            position += 1
        if position < len(steps):
            timer = window.after(900, advance)
        refresh()

    def close(event: tk.Event) -> None:
        if event.widget == window:
            pause()

    play_button = ttk.Button(controls, text="재생", command=advance)
    pause_button = ttk.Button(controls, text="일시정지", command=pause_playback)
    previous_button = ttk.Button(controls, text="이전 단계", command=lambda: seek(position - 1))
    next_button = ttk.Button(controls, text="다음 단계", command=lambda: seek(position + 1))
    reset_button = ttk.Button(controls, text="처음으로", command=lambda: seek(0))
    for button in (play_button, pause_button, previous_button, next_button, reset_button):
        button.pack(side="left", padx=(0, 4))
    window.bind("<Destroy>", close)
    refresh()
    return window

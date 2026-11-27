"""Card exports and complete, key-free portable copies of the reader."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryDirectory

from study import Card, StudyStore
from wordlist_export import CSV_HEADERS, WORDLIST_WRITERS


PORTABLE_DATA_NAME = "英语拾词数据"
DATABASE_NAME = "study.db"


def export_cards(store: StudyStore, cards: Iterable[Card], destination: str | Path) -> int:
    """Write terms and meanings in the supplied order, using the file extension."""
    target = Path(destination)
    writer = WORDLIST_WRITERS.get(target.suffix.lower())
    if writer is None:
        raise ValueError("请选择 .csv、.md、.pdf 或 .docx 格式。")
    rows = [(card.term, card.meaning) for card in cards]
    staging = None
    try:
        with NamedTemporaryFile(
            prefix=".english-pick-", suffix=".tmp", dir=target.parent, delete=False,
        ) as stream:
            staging = Path(stream.name)
        writer(staging, rows)
        os.replace(staging, target)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)
    return len(rows)


def _write_learning_database(store: StudyStore, path: Path) -> None:
    cards, settings = store.learning_snapshot()
    with closing(StudyStore(path)) as destination:
        destination.restore_cards(cards)
        for name, value in settings.items():
            destination.set_setting(name, value)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise sqlite3.DatabaseError("便携词库完整性检查失败。")
        actual_count = connection.execute("SELECT count(*) FROM cards").fetchone()[0]
        if actual_count != len(cards) or connection.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.DatabaseError("部分词卡或来源没有复制成功。")


def create_portable_copy(
    store: StudyStore, executable: str | Path, destination: str | Path,
) -> Path:
    """Create a new stand-alone folder with a launcher and a rebuilt study database."""
    program = Path(executable)
    if program.suffix.lower() != ".exe" or not program.is_file():
        raise ValueError("请从已打包的英语拾词 exe 创建便携副本。")
    target = Path(destination).absolute()
    if os.path.lexists(target):
        raise FileExistsError(f"目标已存在：{target}")
    with TemporaryDirectory(prefix=".english-pick-", dir=target.parent) as workspace:
        staging = Path(workspace) / "portable"
        staging.mkdir()
        _write_learning_database(store, staging / PORTABLE_DATA_NAME / DATABASE_NAME)
        shutil.copy2(program, staging / program.name)
        if os.path.lexists(target):
            raise FileExistsError(f"目标已存在：{target}")
        staging.rename(target)
    return target

"""Build the small, read-only ECDICT index used by the desktop app."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from study import EXAMS, dictionary_key


EXAM_TAGS = dict(zip(("gk", "cet4", "cet6", "ky"), EXAMS))
MAX_FREQUENCY_RANK = 18_000
WORD_PATTERN = re.compile(r"[a-z'-]+(?:[ .][a-z'-]+)*")
COMMON_SENSES = {
    "approach": "n. 方法，途径；接近\nv. 接近；着手处理",
    "resilient": "adj. 有韧性的；适应力强的；能迅速恢复的；有弹性的",
    "sustainable": "adj. 可持续的；能够长期维持的",
}


def dictionary_rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        for record in csv.DictReader(source):
            term = dictionary_key(record["word"] or "")
            if len(term) > 50 or not WORD_PATTERN.fullmatch(term):
                continue
            exchange = dict(part.split(":", 1) for part in (record["exchange"] or "").split("/") if ":" in part)
            lemma = dictionary_key(exchange.get("0", "")) or term
            yield term, lemma, record, exchange


def short_meaning(raw: str) -> str:
    lines = [line.strip() for line in raw.replace("\\n", "\n").splitlines()
             if re.search(r"[\u3400-\u9fff]", line)]
    common = [line for line in lines if not line.startswith("[网络]")]
    result = "\n".join((common or lines)[:4])
    return result if len(result) <= 420 else result[:419] + "…"


def exam_tags(record) -> set[str]:
    return {EXAM_TAGS[tag] for tag in (record["tag"] or "").split() if tag in EXAM_TAGS}


def is_core(record) -> bool:
    return (
        bool(exam_tags(record))
        or record["oxford"] == "1"
        or record["collins"] in {"1", "2", "3", "4", "5"}
        or any(
            rank and rank.isdecimal() and 0 < int(rank) <= MAX_FREQUENCY_RANK
            for rank in (record["bnc"], record["frq"])
        )
    )


def build(source: Path, target: Path) -> tuple[int, int]:
    core = {}
    base_forms = {}
    for term, lemma, record, exchange in dictionary_rows(source):
        if not is_core(record):
            continue
        meaning = short_meaning(record["translation"] or "")
        if meaning:
            core[term] = (lemma, meaning, (record["phonetic"] or "").strip(), exam_tags(record))
        if term == lemma:
            for kind, form in exchange.items():
                candidate = dictionary_key(form)
                if kind not in {"0", "1"} and candidate != term and WORD_PATTERN.fullmatch(candidate):
                    base_forms.setdefault(candidate, term)

    entries = dict(core)
    for term, lemma, record, _ in dictionary_rows(source):
        if term not in core and lemma not in core and term not in base_forms:
            continue
        lemma = base_forms.get(term, lemma) if lemma == term and term not in core else lemma
        base = core.get(lemma)
        meaning = short_meaning(record["translation"] or "") or (base[1] if base else "")
        phonetic = (record["phonetic"] or "").strip()
        tags = exam_tags(record) | (base[3] if base else set())
        if meaning:
            entries[term] = (lemma, meaning, phonetic, tags)

    for term, lemma in base_forms.items():
        if term not in entries and lemma in core:
            _, meaning, _, tags = core[lemma]
            entries[term] = (lemma, meaning, "", tags)

    for term, meaning in COMMON_SENSES.items():
        if term in entries:
            lemma, _, phonetic, tags = entries[term]
            entries[term] = (lemma, meaning, phonetic, tags)

    if target.exists():
        raise FileExistsError(f"Output exists: {target}")
    with sqlite3.connect(target) as connection:
        connection.execute(
            """
            CREATE TABLE entries (
                term TEXT PRIMARY KEY,
                lemma TEXT NOT NULL,
                meaning TEXT NOT NULL,
                phonetic TEXT NOT NULL,
                tags TEXT NOT NULL
            ) WITHOUT ROWID
            """
        )
        connection.executemany(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?)",
            ((term, lemma, meaning, phonetic, " ".join(tag for tag in EXAMS if tag in tags))
             for term, (lemma, meaning, phonetic, tags) in sorted(entries.items())),
        )
    return len(entries), sum(bool(row[3]) for row in entries.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    count, tagged = build(args.source, args.target)
    print(f"{count:,} entries, including {tagged:,} with exam tags")

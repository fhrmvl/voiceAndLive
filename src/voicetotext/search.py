"""전사 기록 보관함과 전문 검색(Issue #12).

기록은 SQLite 한 파일(`data_dir/index.db`)에 남는다. 검색은 SQLite 내장 FTS5를 쓰므로
외부 검색 엔진이 필요 없다(무료 제약).

**한국어 토큰 처리**가 이 모듈의 핵심이다. FTS5의 기본 토크나이저(unicode61)는 공백으로만
단어를 나누므로 `예산`으로 검색해도 `예산은`을 찾지 못하고, trigram 토크나이저는 3글자
미만 질의를 처리하지 못한다. 그래서 색인할 때 한국어 단어를 **음절 bigram**으로 쪼갠다.

    "예산은 조금 늘었습니다" → 예산 산은 조금 늘었 었습 습니 니다

질의도 같은 규칙으로 쪼개 AND로 묶으므로 `예산`, `예산은`, `예산 늘었`이 모두 맞는다.
한 글자 질의(`예`)는 색인에 없는 토큰이라 LIKE로 넘긴다 — 드문 질의이고 표가 작아 빠르다.
영어·숫자는 소문자 단어 그대로 색인해 `Zoom`·`zoom`이 같은 결과를 준다.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    created_at REAL NOT NULL,
    duration_seconds REAL NOT NULL DEFAULT 0,
    language TEXT NOT NULL DEFAULT '',
    speaker_count INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id TEXT NOT NULL,
    seg_index INTEGER NOT NULL,
    start REAL NOT NULL,
    end REAL NOT NULL,
    speaker TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS segments_by_recording ON segments(recording_id, seg_index);
CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(tokens);
"""

_WORD = re.compile(r"[0-9A-Za-z]+|[가-힣]+")


def tokenize(text: str) -> list[str]:
    """색인·질의에 함께 쓰는 토큰 목록(한국어는 음절 bigram)."""
    tokens: list[str] = []
    for match in _WORD.finditer(text or ""):
        word = match.group()
        if _is_hangul(word):
            if len(word) == 1:
                tokens.append(word)
            else:
                tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
        else:
            tokens.append(word.lower())
    return tokens


def _is_hangul(word: str) -> bool:
    return all("\uac00" <= ch <= "\ud7a3" for ch in word)


def _fts_query(text: str) -> tuple[str, list[str]]:
    """FTS5 MATCH 식과 토큰 목록. 토큰은 우리가 만든 것이라 인용만 하면 안전하다."""
    tokens = tokenize(text)
    return " AND ".join(f'"{token}"' for token in tokens), tokens


@dataclass
class Hit:
    """검색 결과 한 조각 — 어느 기록의 어느 시각 문장인가."""

    recording_id: str
    filename: str
    seg_index: int
    start: float
    end: float
    speaker: str
    text: str
    score: float = 0.0
    highlights: list[list[int]] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "recording_id": self.recording_id,
            "filename": self.filename,
            "index": self.seg_index,
            "start": self.start,
            "end": self.end,
            "speaker": self.speaker,
            "text": self.text,
            "highlights": self.highlights,
            "score": round(self.score, 4),
        }


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


class SearchIndex:
    """기록·세그먼트 색인. 호출마다 연결을 열고 닫아 스레드 문제를 피한다."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    # --- 쓰기 -------------------------------------------------------------
    def index_recording(
        self,
        recording_id: str,
        filename: str,
        created_at: float,
        segments: list[dict],
        *,
        duration_seconds: float = 0.0,
        language: str = "",
        speaker_count: int = 0,
        text: str = "",
    ) -> None:
        """기록 하나를 (다시) 색인한다. 같은 id가 있으면 지우고 새로 넣는다."""
        conn = _connect(self.db_path)
        try:
            with conn:
                self._delete_rows(conn, recording_id)
                conn.execute(
                    "INSERT INTO recordings(id, filename, created_at, duration_seconds,"
                    " language, speaker_count, text) VALUES (?,?,?,?,?,?,?)",
                    (
                        recording_id,
                        filename,
                        created_at,
                        duration_seconds,
                        language,
                        speaker_count,
                        text,
                    ),
                )
                for index, segment in enumerate(segments):
                    body = segment.get("text") or ""
                    cursor = conn.execute(
                        "INSERT INTO segments(recording_id, seg_index, start, end, speaker, text)"
                        " VALUES (?,?,?,?,?,?)",
                        (
                            recording_id,
                            index,
                            float(segment.get("start") or 0.0),
                            float(segment.get("end") or 0.0),
                            segment.get("speaker") or "",
                            body,
                        ),
                    )
                    tokens = tokenize(body)
                    if tokens:
                        conn.execute(
                            "INSERT INTO segments_fts(rowid, tokens) VALUES (?, ?)",
                            (cursor.lastrowid, " ".join(tokens)),
                        )
        finally:
            conn.close()

    def delete_recording(self, recording_id: str) -> bool:
        conn = _connect(self.db_path)
        try:
            with conn:
                known = conn.execute(
                    "SELECT 1 FROM recordings WHERE id=?", (recording_id,)
                ).fetchone()
                self._delete_rows(conn, recording_id)
            return known is not None
        finally:
            conn.close()

    @staticmethod
    def _delete_rows(conn: sqlite3.Connection, recording_id: str) -> None:
        conn.execute(
            "DELETE FROM segments_fts WHERE rowid IN"
            " (SELECT id FROM segments WHERE recording_id=?)",
            (recording_id,),
        )
        conn.execute("DELETE FROM segments WHERE recording_id=?", (recording_id,))
        conn.execute("DELETE FROM recordings WHERE id=?", (recording_id,))

    # --- 읽기 -------------------------------------------------------------
    def list_recordings(self, limit: int = 20, offset: int = 0) -> list[dict]:
        conn = _connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT r.*, (SELECT COUNT(*) FROM segments s WHERE s.recording_id=r.id)"
                " AS segment_count FROM recordings r"
                " ORDER BY r.created_at DESC, r.id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return [self._recording_dict(row) for row in rows]
        finally:
            conn.close()

    def count_recordings(self) -> int:
        conn = _connect(self.db_path)
        try:
            return conn.execute("SELECT COUNT(*) FROM recordings").fetchone()[0]
        finally:
            conn.close()

    def get_recording(self, recording_id: str, with_segments: bool = False) -> dict | None:
        conn = _connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT r.*, (SELECT COUNT(*) FROM segments s WHERE s.recording_id=r.id)"
                " AS segment_count FROM recordings r WHERE r.id=?",
                (recording_id,),
            ).fetchone()
            if row is None:
                return None
            result = self._recording_dict(row)
            if with_segments:
                result["segments"] = [
                    {
                        "index": item["seg_index"],
                        "start": item["start"],
                        "end": item["end"],
                        "speaker": item["speaker"],
                        "text": item["text"],
                    }
                    for item in conn.execute(
                        "SELECT * FROM segments WHERE recording_id=? ORDER BY seg_index",
                        (recording_id,),
                    ).fetchall()
                ]
            return result
        finally:
            conn.close()

    def search(self, query: str, limit: int = 20, recording_id: str | None = None) -> list[Hit]:
        """문구로 세그먼트를 찾는다. 점수는 FTS5 bm25(작을수록 좋다)를 뒤집어 쓴다."""
        query = (query or "").strip()
        if not query:
            return []
        match, tokens = _fts_query(query)
        conn = _connect(self.db_path)
        try:
            if not tokens:
                return []
            if len(tokens) == 1 and len(tokens[0]) == 1 and _is_hangul(tokens[0]):
                rows = self._like(conn, query, limit, recording_id)
            else:
                rows = self._match(conn, match, limit, recording_id)
                if not rows:
                    # bigram에 없는 짧은 질의(한 글자)를 위해 한 번 더 훑는다.
                    rows = self._like(conn, query, limit, recording_id)
            return [self._hit(row, query) for row in rows]
        finally:
            conn.close()

    @staticmethod
    def _match(conn, match: str, limit: int, recording_id: str | None):
        sql = (
            "SELECT s.*, r.filename, bm25(segments_fts) AS rank FROM segments_fts"
            " JOIN segments s ON s.id = segments_fts.rowid"
            " JOIN recordings r ON r.id = s.recording_id"
            " WHERE segments_fts MATCH ?"
        )
        params: list = [match]
        if recording_id:
            sql += " AND s.recording_id = ?"
            params.append(recording_id)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)
        return conn.execute(sql, params).fetchall()

    @staticmethod
    def _like(conn, query: str, limit: int, recording_id: str | None):
        sql = (
            "SELECT s.*, r.filename, 0.0 AS rank FROM segments s"
            " JOIN recordings r ON r.id = s.recording_id"
            " WHERE s.text LIKE ?"
        )
        params: list = [f"%{query}%"]
        if recording_id:
            sql += " AND s.recording_id = ?"
            params.append(recording_id)
        sql += " ORDER BY s.recording_id, s.seg_index LIMIT ?"
        params.append(limit)
        return conn.execute(sql, params).fetchall()

    @staticmethod
    def _recording_dict(row) -> dict:
        return {
            "id": row["id"],
            "filename": row["filename"],
            "created_at": row["created_at"],
            "duration_seconds": row["duration_seconds"],
            "language": row["language"],
            "speaker_count": row["speaker_count"],
            "segment_count": row["segment_count"],
            "text": row["text"] or "",
        }

    @staticmethod
    def _hit(row, query: str) -> Hit:
        text = row["text"] or ""
        return Hit(
            recording_id=row["recording_id"],
            filename=row["filename"],
            seg_index=row["seg_index"],
            start=row["start"],
            end=row["end"],
            speaker=row["speaker"],
            text=text,
            score=-float(row["rank"] or 0.0),
            highlights=highlights(text, query),
        )


def highlights(text: str, query: str) -> list[list[int]]:
    """원문에서 질의가 실제로 걸린 구간 [시작, 끝) 목록(대소문자 무시).

    색인은 bigram이라 그대로 형광펜을 칠할 수 없다. 화면에 보여 줄 원문에서 직접 찾는다.
    """
    spans: list[list[int]] = []
    needle = (query or "").strip().lower()
    if not needle:
        return spans
    haystack = text.lower()
    start = haystack.find(needle)
    while start >= 0 and len(spans) < 50:
        spans.append([start, start + len(needle)])
        start = haystack.find(needle, start + len(needle))
    if not spans:
        # 띄어쓰기가 다른 경우("예산 늘었" vs "예산은 늘었") 단어별로 칠한다.
        for word in re.findall(r"[0-9A-Za-z]+|[가-힣]+", query):
            lowered = word.lower()
            position = haystack.find(lowered)
            while position >= 0 and len(spans) < 50:
                spans.append([position, position + len(lowered)])
                position = haystack.find(lowered, position + len(lowered))
    return spans


def index_path(settings) -> Path:
    return Path(settings.data_dir) / "index.db"


def open_index(settings) -> SearchIndex:
    return SearchIndex(index_path(settings))


def index_job(settings, job, segments: list[dict] | None = None) -> None:
    """완료된 작업을 색인한다. 편집이 끝났을 때도 같은 함수로 다시 색인한다."""
    rows = segments if segments is not None else (job.segments or [])
    speakers = {row.get("speaker") for row in rows if row.get("speaker")}
    open_index(settings).index_recording(
        job.id,
        job.filename or job.id,
        job.created_at,
        rows,
        duration_seconds=job.duration_seconds or 0.0,
        # 언어를 못 밝힌 작업도 있다 — NULL은 NOT NULL 제약에 걸리므로 빈 문자열로 둔다.
        language=job.language or "",
        speaker_count=len(speakers),
        text=job.transcript or "",
    )


def restore_job(settings, job_id: str):
    """색인에서 끝난 작업을 되살린다(Issue #12).

    작업 저장소는 메모리에만 있어 서버가 다시 뜨면 비지만, 보관함의 기록은 남는다.
    되살리지 않으면 보관함에는 보이는데 편집 화면은 404가 되는 어긋남이 생긴다.
    """
    from .edits import audio_path
    from .jobs import Job

    record = open_index(settings).get_recording(job_id, with_segments=True)
    if record is None:
        return None
    audio = audio_path(settings, job_id)
    return Job(
        id=record["id"],
        filename=record["filename"],
        state="done",
        progress=100,
        transcript=record["text"],
        language=record["language"] or None,
        segments=[
            {
                "start": row["start"],
                "end": row["end"],
                "text": row["text"],
                "speaker": row["speaker"] or None,
            }
            for row in record["segments"]
        ],
        duration_seconds=record["duration_seconds"],
        audio_path=str(audio) if audio.exists() else None,
        created_at=record["created_at"],
    )


def remove_recording(settings, recording_id: str) -> bool:
    """색인과 보관 파일(편집본·재생 오디오)을 함께 지운다."""
    import shutil

    removed = open_index(settings).delete_recording(recording_id)
    folder = Path(settings.data_dir) / recording_id
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    return removed

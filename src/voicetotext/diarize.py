"""화자 분리(diarization) — 무료·로컬 경로(Issue #6).

두 경로를 둔다.

1. ``pyannote``: pyannote 오디오 파이프라인. 품질이 좋지만 모델 가중치가 Hugging
   Face 게이트라 **무료 토큰과 약관 동의**가 필요하다.
2. ``embedding``(기본): 토큰 없이 도는 경로. VAD로 발화 구간을 나누고, 구간마다
   화자 임베딩(speechbrain ECAPA, 무료·Apache-2.0)을 뽑아 군집화한다. 화자 수를
   모르면 실루엣 점수로 추정한다.

두 경로 모두 결과를 ``SpeakerTurn(start, end, speaker)`` 목록으로 돌려주므로
전사 세그먼트와의 매칭은 한 곳에서만 한다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000
MIN_TURN_SECONDS = 0.25
# 이보다 짧은 발화 조각은 단독으로 군집화하지 않는다. 임베딩이 짧을수록 노이즈가
# 커져 같은 사람이 옆 문장에 이어 말하는데도 다른 라벨이 붙는다(Issue #20) —
# 군집화 전에 같은 화자로 보이는 이웃과 합친다.
MERGE_BELOW_SECONDS = 1.0
# 자동 추정에서 시도할 최대 화자 수(그 이상은 회의보다 방송에 가깝다).
MAX_SPEAKERS = 8
# 임베딩 경로에서 한 구간이 이보다 길면 나눠서 뽑는다(임베딩이 흐려지는 것을 막는다).
MAX_EMBED_SECONDS = 6.0
# 평균 코사인 거리가 이보다 작으면 같은 화자로 본다(한 화자 오디오를 나누지 않는다).
SAME_SPEAKER_DISTANCE = 0.35
# flip-flop 세 턴(…A x A…)의 폭 상한 — 통화 틈이 넓어 2초로는 부족(Issue #25).
FLIP_FLOP_WINDOW_SECONDS = 4.0
# 실루엣 점수가 이보다 낮으면 화자를 나누지 않는다(구조 없음).
MIN_SILHOUETTE = 0.05
# 세그먼트와 화자 구간이 이보다 멀면 화자를 붙이지 않는다(추측 금지).
MAX_TURN_GAP_SECONDS = 2.0


class DiarizationUnavailable(RuntimeError):
    """화자 분리를 할 수 없을 때(모델·토큰 없음). 안내 문구를 담는다."""


@dataclass(frozen=True)
class SpeakerTurn:
    start: float
    end: float
    speaker: str

    def as_dict(self) -> dict:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "speaker": self.speaker,
        }


def label_names(count: int, prefix: str | None = None) -> list[str]:
    """기본 라벨 — 등장 순서대로 화자1, 화자2, …"""
    prefix = prefix or _SPEAKER_PREFIX
    return [f"{prefix}{index}" for index in range(1, count + 1)]


# 기본 화자 라벨 접두사 — label_names와 _relabel이 함께 쓴다.
_SPEAKER_PREFIX = "화자"

# ---------------------------------------------------------------- 오디오 읽기


def read_pcm(wav_path: Path) -> np.ndarray:
    """16k 모노 wav를 float32 [-1, 1] 배열로 읽는다(표준 라이브러리만)."""
    import wave

    with wave.open(str(wav_path), "rb") as handle:
        if handle.getframerate() != SAMPLE_RATE or handle.getnchannels() != 1:
            raise ValueError("16kHz 모노 wav만 읽는다")
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _speech_ranges(samples: np.ndarray, min_silence: float = 0.35) -> list[tuple[float, float]]:
    """에너지 기반으로 발화 구간을 나눈다(VAD 의존성 없이 동작)."""
    frame = int(SAMPLE_RATE * 0.02)
    count = len(samples) // frame
    if count == 0:
        return []
    frames = samples[: count * frame].reshape(count, frame)
    rms = np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1))
    if rms.max() <= 0:
        return []
    # 배경 잡음과 발화를 가르는 임계값 — 최대값 기준 상대값과 절대 하한을 함께 쓴다.
    threshold = max(float(rms.max()) * 0.08, 0.004)
    loud = rms >= threshold

    gap_frames = max(1, int(min_silence / 0.02))
    ranges: list[tuple[float, float]] = []
    start = None
    quiet = 0
    for index, is_loud in enumerate(loud):
        if is_loud:
            if start is None:
                start = index
            quiet = 0
        elif start is not None:
            quiet += 1
            if quiet >= gap_frames:
                end = index - quiet + 1
                ranges.append((start * 0.02, end * 0.02))
                start = None
                quiet = 0
    if start is not None:
        ranges.append((start * 0.02, count * 0.02))
    return [(s, e) for s, e in ranges if e - s >= MIN_TURN_SECONDS]


# ------------------------------------------------------------------ 임베딩


class EcapaEmbedder:
    """speechbrain ECAPA 화자 임베딩(무료, 토큰 불필요)."""

    def __init__(self, savedir: str = "") -> None:
        self._model = None
        self._savedir = savedir or "/tmp/voicetotext/models/spkrec-ecapa-voxceleb"

    def _load(self):
        if self._model is None:
            try:
                from speechbrain.inference.speaker import EncoderClassifier
            except ImportError as exc:  # pragma: no cover - 설치 안내
                raise DiarizationUnavailable(
                    "화자 임베딩을 쓰려면 speechbrain이 필요합니다: "
                    "pip install 'voicetotext[diarize]'"
                ) from exc
            try:
                self._model = EncoderClassifier.from_hparams(
                    source="speechbrain/spkrec-ecapa-voxceleb",
                    savedir=self._savedir,
                    run_opts={"device": "cpu"},
                )
            except Exception as exc:
                raise DiarizationUnavailable(
                    "화자 임베딩 모델을 불러오지 못했습니다. 처음 한 번은 내려받기가 "
                    f"필요합니다(무료): {exc}"
                ) from exc
        return self._model

    def embed(self, samples: np.ndarray) -> np.ndarray:
        import torch

        model = self._load()
        tensor = torch.from_numpy(np.asarray(samples, dtype=np.float32)).unsqueeze(0)
        with torch.no_grad():
            vector = model.encode_batch(tensor).squeeze().cpu().numpy()
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector


# ------------------------------------------------------------------ 군집화


def _cosine_matrix(vectors: np.ndarray) -> np.ndarray:
    normalized = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
    similarity = normalized @ normalized.T
    return np.clip(1.0 - similarity, 0.0, 2.0)


def agglomerative(distance: np.ndarray, count: int) -> list[int]:
    """평균 연결(avg linkage) 병합 군집화 — 의존성 없이 numpy만 쓴다."""
    n = distance.shape[0]
    count = max(1, min(count, n))
    clusters = {index: [index] for index in range(n)}
    # 병합 비용을 매번 다시 계산한다(구간 수가 많지 않아 충분히 빠르다).
    while len(clusters) > count:
        keys = sorted(clusters)
        best = (math.inf, None, None)
        for i, left in enumerate(keys):
            for right in keys[i + 1 :]:
                a, b = clusters[left], clusters[right]
                cost = float(distance[np.ix_(a, b)].mean())
                if cost < best[0]:
                    best = (cost, left, right)
        _, left, right = best
        clusters[left] = clusters[left] + clusters[right]
        del clusters[right]
    labels = [0] * n
    for label, key in enumerate(sorted(clusters)):
        for index in clusters[key]:
            labels[index] = label
    return labels


def _silhouette(distance: np.ndarray, labels: list[int]) -> float:
    """코사인 거리 기준 실루엣 점수(화자 수 추정용)."""
    unique = sorted(set(labels))
    if len(unique) < 2:
        return -1.0
    scores = []
    for index, label in enumerate(labels):
        same = [j for j, other in enumerate(labels) if other == label and j != index]
        if not same:
            scores.append(0.0)
            continue
        a = float(np.mean([distance[index, j] for j in same]))
        b = min(
            float(np.mean([distance[index, j] for j, other in enumerate(labels) if other == other_label]))
            for other_label in unique
            if other_label != label
        )
        scores.append((b - a) / max(a, b) if max(a, b) else 0.0)
    return float(np.mean(scores))


def estimate_speakers(distance: np.ndarray, max_speakers: int = MAX_SPEAKERS, prior: int = 1) -> int:
    """실루엣 점수로 화자 수를 고른다. 점수 차이가 작으면 적은 쪽(단순한 설명)을 쓴다."""
    n = distance.shape[0]
    limit = max(1, min(max_speakers, n))
    if limit == 1:
        return 1
    # 모든 구간이 서로 비슷하면(거리가 작으면) 한 화자다. 실루엣은 거리 분포가
    # 고르면 무엇이든 0에 가까운 점수를 주므로, 먼저 절대 거리로 걸러야
    # 한 화자 오디오를 억지로 나누지 않는다.
    off_diagonal = distance[~np.eye(n, dtype=bool)]
    if float(np.mean(off_diagonal)) < SAME_SPEAKER_DISTANCE:
        return 1
    scored = [(k, _silhouette(distance, agglomerative(distance, k))) for k in range(1, limit + 1)]
    best_k, best_score = max(scored, key=lambda pair: pair[1])
    # 점수가 0 근처면 구조가 없다는 뜻이다 — 억지로 나누지 않고 한 화자로 둔다.
    if best_score <= MIN_SILHOUETTE:
        return 1
    # 점수가 사실상 같으면 화자를 적게 잡는다(과분할 방지).
    for k, score in scored:
        if score >= best_score - 0.02:
            return max(1, min(k, best_k))
    return best_k


# ------------------------------------------------------------ 화자 분리 경로


@dataclass
class DiarizationResult:
    turns: list[SpeakerTurn]
    method: str
    speakers: int
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "method": self.method,
            "speakers": self.speakers,
            "turns": [turn.as_dict() for turn in self.turns],
            "note": self.note,
        }


def _relabel(turns: list[SpeakerTurn]) -> list[SpeakerTurn]:
    """화자 이름을 *최종* 순서대로 다시 매긴다(화자1이 가장 먼저 말한 사람)."""
    order: dict[str, str] = {}
    for turn in turns:
        if turn.speaker not in order:
            order[turn.speaker] = f"{_SPEAKER_PREFIX}{len(order) + 1}"
    return [SpeakerTurn(t.start, t.end, order[t.speaker]) for t in turns]


def _nearest_long_speaker(turns: list[SpeakerTurn], index: int, step: int) -> str | None:
    """``index``에서 ``step`` 방향으로 긴 턴(≥ MERGE_BELOW_SECONDS)을 찾는다.

    짧은 턴은 건너뜀 — "긴" 턴은 짧은 턴보다 임베딩이 선명하니 화자 판정 기준이
    된다. 찾지 못하면 ``None``.
    """
    j = index + step
    while 0 <= j < len(turns):
        if turns[j].end - turns[j].start >= MERGE_BELOW_SECONDS:
            return turns[j].speaker
        j += step
    return None


def smooth_turns(turns: list[SpeakerTurn]) -> list[SpeakerTurn]:
    """짧은 턴이 이웃 긴 턴과 화자를 뒤바꾸면 이웃 다수로 고친다(Issue #20).

    짧은 발화(0.2~0.6초)는 임베딩이 노이즈에 가까워 군집화에서 옆 턴과 다른
    화자로 흔들린다 — 같은 사람이 이어 말하는데도 문장마다 라벨이 뒤바뀌는
    주된 원인이다. 그래서 짧은 턴을 *인근 긴 턴* 기준으로 다수결한다:

    - 앞·뒤에서 가장 가까운 긴 턴이 **같은 화자**면 그 화자로 바꾼다.
    - 앞·뒤 긴 턴이 **다른 화자**면 바꾸지 않는다 — 짧은 턴이 진짜 전환일 수
      있다(빠른 주고받음 "네." "아, 네.").
    - 긴 턴은 건드리지 않는다. 그래서 화자 수는 절대 늘지 않는다.
    """
    turns = list(turns)
    for index, turn in enumerate(turns):
        if turn.end - turn.start >= MERGE_BELOW_SECONDS:
            continue
        left = _nearest_long_speaker(turns, index, -1)
        right = _nearest_long_speaker(turns, index, +1)
        if left is not None and left == right and left != turn.speaker:
            turns[index] = SpeakerTurn(turn.start, turn.end, left)
    return turns


def _flip_flop_candidates(turns: list[SpeakerTurn]) -> list[int]:
    """세 턴 …A x A…가 모두 짧은 구조 후보의 인덱스(Issue #25).

    #20의 ``smooth_turns``는 *인근 긴 턴*에 기대는데, 짧은 턴이 이어지는 구간
    (통화 도입부)에는 앵커가 없어 블립이 못 잡힌다. 실측:

        B "네, 여보세요."  A "네,"  B "네, 네."  B "점심 먹었냐?"
                       ^^^
                       0.26초 블립이 짧은 B 턴 사이로 흔들림(…B A B…)

    짧은 턴 x에 대해 앞·뒤가 같은 화자이고 세 턴이 모두 짧으며 총 폭이
    ``FLIP_FLOP_WINDOW_SECONDS`` 이내면 후보다. "진짜" 블립인지
    ``fix_flip_flops``(임베딩)가 판정한다.
    """
    cands: list[int] = []
    for index in range(1, len(turns) - 1):
        prev, cur, nxt = turns[index - 1], turns[index], turns[index + 1]
        if prev.speaker != nxt.speaker or cur.speaker == prev.speaker:
            continue
        if cur.end - cur.start >= MERGE_BELOW_SECONDS:
            continue
        if prev.end - prev.start >= MERGE_BELOW_SECONDS:
            continue
        if nxt.end - nxt.start >= MERGE_BELOW_SECONDS:
            continue
        if nxt.start - prev.start > FLIP_FLOP_WINDOW_SECONDS:
            continue
        cands.append(index)
    return cands


def fix_flip_flops(turns: list[SpeakerTurn], distance: "np.ndarray | None" = None) -> list[SpeakerTurn]:
    """인접 긴 턴이 없는 flip-flop을 고친다(Issue #25).

    ``smooth_turns`` 다음에 도는 두 번째 보정. 후보 턴 x(…A x A…)의 i±2
    맥락으로 판정한다:

    - **x의 라벨이 되돌아오고 임베딩이 가깝다** → 교대 대화(A B A B) — 유지.
    - **x의 라벨이 되돌아오지만 임베딩이 멀다** → 라벨 우연(클러스터가 다른
      화자에게 같은 라벨을 붙인 것) — x는 실제로 돌아오지 않았다 → 이웃으로
      고친다. 실측이 정확히 이 케이스다: B의 후반 턴이 A의 블립과 같은
      라벨로 군집됐다.
    - **x가 돌아오지 않고 이웃이 이어진다** → 고립 블립 — 이웃으로 고친다.
    - **둘 다 아니다** → 맥락이 부족해서 유지.

    임베딩이 없으면(``distance=None``, 단위 테스트) 보수적으로: x의 라벨이
    되돌아오면 유지한다. x는 1턴이므로 화자 수는 절대 늘지 않는다.
    """
    turns = list(turns)
    n = len(turns)
    for index in _flip_flop_candidates(turns):
        cur = turns[index].speaker
        neighbor = turns[index - 1].speaker
        ret = [j for j in (index - 2, index + 2) if 0 <= j < n and turns[j].speaker == cur]
        nbr = [j for j in (index - 2, index + 2) if 0 <= j < n and turns[j].speaker == neighbor]
        if distance is None:
            if not ret and nbr:
                turns[index] = SpeakerTurn(turns[index].start, turns[index].end, neighbor)
            continue
        if any(float(distance[index, j]) < SAME_SPEAKER_DISTANCE for j in ret):
            continue  # 진짜 교대
        if ret or nbr:
            turns[index] = SpeakerTurn(turns[index].start, turns[index].end, neighbor)
    return turns


def diarize_embeddings(
    wav_path: Path,
    num_speakers: int | None = None,
    embedder: EcapaEmbedder | None = None,
) -> DiarizationResult:
    """VAD 구간 + 화자 임베딩 군집화 — 토큰 없이 도는 기본 경로."""
    samples = read_pcm(wav_path)
    ranges = _speech_ranges(samples)
    if not ranges:
        return DiarizationResult([], "embedding", 0, "발화 구간을 찾지 못했습니다.")
    if len(ranges) == 1:
        return DiarizationResult(
            [SpeakerTurn(ranges[0][0], ranges[0][1], label_names(1)[0])],
            "embedding",
            1,
            "발화 구간이 하나뿐이라 화자를 나누지 않았습니다.",
        )

    embedder = embedder or EcapaEmbedder()
    vectors = [
        embedder.embed(samples[int(start * SAMPLE_RATE) : int(end * SAMPLE_RATE)])
        for start, end in ranges
    ]
    distance = _cosine_matrix(np.vstack(vectors))
    count = num_speakers or estimate_speakers(distance)
    labels = agglomerative(distance, count)

    turns = [SpeakerTurn(start, end, str(label)) for (start, end), label in zip(ranges, labels)]
    # 짧은 턴의 흔들림을 다수결로 고치고(이슈 #20), 인접 긴 턴이 없는 곳의
    # flip-flop을 구조로 잡아 고친 뒤(이슈 #25), 최종 순서대로 이름을 매긴다.
    turns = smooth_turns(turns)
    turns = fix_flip_flops(turns, distance)
    turns = _relabel(turns)
    return DiarizationResult(turns, "embedding", len({t.speaker for t in turns}))


def diarize_pyannote(
    wav_path: Path, num_speakers: int | None = None, token: str | None = None
) -> DiarizationResult:
    """pyannote 파이프라인 경로 — 모델이 게이트라 무료 토큰이 필요하다."""
    if not token:
        raise DiarizationUnavailable(
            "pyannote 화자 분리는 모델 가중치가 Hugging Face 게이트라 무료 토큰이 필요합니다. "
            "HF_TOKEN을 설정하거나, 토큰 없이 도는 기본 경로(embedding)를 쓰세요."
        )
    try:
        from pyannote.audio import Pipeline
    except ImportError as exc:
        raise DiarizationUnavailable(
            "pyannote를 쓰려면 설치가 필요합니다: pip install 'voicetotext[diarize-pyannote]'"
        ) from exc

    import torchaudio

    pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-community-1", token=token)
    waveform, rate = torchaudio.load(str(wav_path))
    kwargs = {"num_speakers": num_speakers} if num_speakers else {}
    annotation = pipeline({"waveform": waveform, "sample_rate": rate}, **kwargs)

    turns = []
    for segment, _, speaker in annotation.itertracks(yield_label=True):
        if segment.end - segment.start < MIN_TURN_SECONDS:
            continue
        turns.append(SpeakerTurn(float(segment.start), float(segment.end), str(speaker)))
    # pyannote 라벨(SPEAKER_00…)을 등장 순서 기준 화자N으로 바꾼다.
    order: dict[str, int] = {}
    for turn in turns:
        order.setdefault(turn.speaker, len(order))
    names = label_names(max(order.values(), default=-1) + 1)
    renamed = [SpeakerTurn(t.start, t.end, names[order[t.speaker]]) for t in turns]
    return DiarizationResult(renamed, "pyannote", len(order))


def diarize(
    wav_path: Path,
    num_speakers: int | None = None,
    method: str = "embedding",
    token: str | None = None,
) -> DiarizationResult:
    """설정된 경로로 화자를 나눈다. pyannote가 안 되면 기본 경로로 내려간다."""
    if method not in ("embedding", "pyannote"):
        raise DiarizationUnavailable(
            f"모르는 화자 분리 방식입니다: {method!r} (embedding 또는 pyannote)"
        )
    if method == "pyannote":
        try:
            return diarize_pyannote(wav_path, num_speakers, token)
        except DiarizationUnavailable as exc:
            fallback = diarize_embeddings(wav_path, num_speakers)
            fallback.note = f"{exc} 기본 경로(embedding)로 처리했습니다."
            return fallback
    return diarize_embeddings(wav_path, num_speakers)


# ------------------------------------------------------- 전사 세그먼트 매칭


def assign_speakers(
    segments: list[dict], turns: list[SpeakerTurn], fallback: str | None = None
) -> list[dict]:
    """시간 겹침이 가장 큰 화자 구간을 세그먼트에 붙인다.

    ``segments``는 ``{"start", "end", ...}`` dict 목록이다. 겹치는 구간이 없으면
    가장 가까운 구간의 화자를 쓰고, 그것도 없으면 ``fallback``(없으면 미배정).
    """
    if not turns:
        for segment in segments:
            if fallback:
                segment["speaker"] = fallback
        return segments

    for segment in segments:
        start = float(segment.get("start", 0.0))
        end = float(segment.get("end", start))
        best_overlap, best_speaker = 0.0, None
        for turn in turns:
            overlap = min(end, turn.end) - max(start, turn.start)
            if overlap > best_overlap:
                best_overlap, best_speaker = overlap, turn.speaker
        if best_speaker is None:
            # 겹치지 않으면 시간상 가장 가까운 화자 구간(구간 사이의 짧은 틈).
            nearest = min(
                turns,
                key=lambda t: min(abs(t.start - end), abs(start - t.end)),
            )
            gap = min(abs(nearest.start - end), abs(start - nearest.end))
            # 너무 멀면 추측해서 붙이지 않는다.
            if gap <= MAX_TURN_GAP_SECONDS:
                best_speaker = nearest.speaker
        if best_speaker is not None:
            segment["speaker"] = best_speaker
    return segments

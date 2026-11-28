"""전사문 번역 — 세그먼트마다 원문과 번역문을 나란히 둔다(Issue #9).

두 가지 무료 경로만 쓴다.

- ``nllb``(기본): Meta NLLB-200 오픈 모델을 로컬에서 돌린다. 토큰·키가 필요 없다.
- ``libretranslate``: 직접 띄운 LibreTranslate에 HTTP로 보낸다. API 키 없이 도는
  자체 호스팅 구성만 전제한다(유료 SaaS 키는 쓰지 않는다).

번역은 **텍스트만** 바꾼다. ``start``·``end``는 원문 세그먼트의 값을 그대로 옮겨
쓰므로 자막·편집 기능과 시각이 어긋나지 않는다(AC-2).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

from .language import SUPPORTED_LANGUAGES, UnsupportedLanguage, normalize_language


class TranslationError(RuntimeError):
    """번역을 할 수 없을 때(모델·서버 없음, 지원하지 않는 언어)."""


class SameLanguage(UnsupportedLanguage):
    """원문과 대상 언어가 같다 — 요청 쪽 문제이므로 422로 알린다."""


def enable_offline_mode() -> None:
    """transformers·huggingface_hub의 외부 연결을 끈다(AC-4).

    ``local_files_only``만으로는 부족하다. transformers는 ``.bin`` 가중치를 읽으면
    safetensors 변환 PR을 만들려고 **백그라운드 스레드**에서 HF API를 부른다
    (오프라인 검증에서 1건 잡혔다). ``HF_HUB_OFFLINE``은 ``huggingface_hub``가
    불러올 때 한 번 읽어 상수로 굳히므로, import가 이미 끝난 경우에는
    ``DISABLE_SAFETENSORS_CONVERSION``처럼 **호출할 때 확인하는** 스위치도 세워야 한다.
    """
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["DISABLE_SAFETENSORS_CONVERSION"] = "1"


# NLLB가 쓰는 언어 토큰. 전사에서 쓰는 네 언어만 지원한다(Issue #8과 같은 범위).
NLLB_CODES: dict[str, str] = {
    "ko": "kor_Hang",
    "en": "eng_Latn",
    "ja": "jpn_Jpan",
    "zh": "zho_Hans",
}

# LibreTranslate는 ISO 639-1 두 글자를 그대로 받는다.
LIBRE_CODES: dict[str, str] = {code: code for code in SUPPORTED_LANGUAGES}

TRANSLATORS = ("nllb", "libretranslate")


class Translator(Protocol):
    """번역기 공통 인터페이스 — 문장 목록을 받아 같은 수의 번역을 돌려준다."""

    name: str

    def translate(self, texts: list[str], source: str, target: str) -> list[str]: ...


def check_language(code: str | None, *, field: str = "target") -> str:
    """번역 언어를 정규화한다. 지원 밖이면 ``UnsupportedLanguage``."""
    normalized = normalize_language(code)
    if normalized is None:
        raise UnsupportedLanguage(f"번역할 언어를 지정해야 합니다({field})")
    return normalized


def resolve_source(requested: str | None, detected: str | None) -> str:
    """번역 원문 언어를 고른다.

    요청값이 있으면 그것을, 없으면 전사에서 검출한 언어를 쓴다. 둘 다 없으면
    엉뚱한 언어로 번역하지 않고 거절한다.
    """
    for candidate in (requested, detected):
        try:
            return check_language(candidate, field="source")
        except UnsupportedLanguage:
            continue
    supported = ", ".join(SUPPORTED_LANGUAGES)
    raise TranslationError(f"원문 언어를 알 수 없습니다 — source를 지정하세요 (지원: {supported})")


@dataclass
class Translation:
    """한 작업의 번역 결과."""

    source: str
    target: str
    translator: str
    segments: list[dict]
    model: str = ""
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "source_language": self.source,
            "target_language": self.target,
            "translator": self.translator,
            "model": self.model,
            "note": self.note,
            "segments": [dict(s) for s in self.segments],
            "text": "\n".join(
                str(s.get("translated_text", "")).strip() for s in self.segments if s.get("translated_text")
            ),
        }


def translate_segments(
    segments: list[dict],
    translator: Translator,
    source: str,
    target: str,
    *,
    batch_size: int = 8,
) -> list[dict]:
    """세그먼트를 번역해 ``translated_text``를 더한 새 목록을 준다.

    세그먼트 수와 시각은 그대로다(AC-1·AC-2). 번역기가 다른 수를 돌려주면
    조용히 맞추지 않고 실패한다 — 자막이 한 줄씩 밀리면 알아채기 어렵다.
    """
    items = [dict(segment) for segment in segments]
    indices = [i for i, segment in enumerate(items) if str(segment.get("text", "")).strip()]
    if not indices:
        for item in items:
            item["translated_text"] = ""
        return items

    texts = [str(items[i]["text"]).strip() for i in indices]
    translated: list[str] = []
    size = max(1, batch_size)
    for start in range(0, len(texts), size):
        chunk = texts[start : start + size]
        got = translator.translate(chunk, source, target)
        if len(got) != len(chunk):
            raise TranslationError(
                f"번역 결과 수가 맞지 않습니다: 요청 {len(chunk)}개, 응답 {len(got)}개"
            )
        translated.extend(got)

    for index, text in zip(indices, translated, strict=True):
        items[index]["translated_text"] = str(text).strip()
    for index, item in enumerate(items):
        item.setdefault("translated_text", "")
    return items


class NllbTranslator:
    """Meta NLLB-200(오픈소스, CC-BY-NC) 로컬 번역 — 키·토큰 불필요(AC-4).

    모델은 처음 쓸 때 한 번만 내려받고 이후에는 로컬 캐시를 쓴다.
    ``offline``이면 네트워크를 아예 쓰지 않는다(캐시에 없으면 실패).
    """

    name = "nllb"

    def __init__(
        self,
        model: str = "facebook/nllb-200-distilled-600M",
        *,
        device: str = "cpu",
        offline: bool = False,
        max_length: int = 512,
        num_beams: int = 2,
    ) -> None:
        self.model = model
        self.device = device
        self.offline = offline
        self.max_length = max_length
        self.num_beams = num_beams
        self._loaded = None

    def _load(self):
        if self._loaded is not None:
            return self._loaded
        if self.offline:
            enable_offline_mode()
        try:
            import torch
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        except ImportError as exc:  # 선택 의존성
            raise TranslationError(
                "NLLB 번역을 쓰려면 transformers·torch가 필요합니다: "
                "pip install -e '.[translate]'"
            ) from exc
        kwargs = {"local_files_only": self.offline}
        try:
            tokenizer = AutoTokenizer.from_pretrained(self.model, **kwargs)
            model = AutoModelForSeq2SeqLM.from_pretrained(self.model, **kwargs)
        except Exception as exc:  # 내려받기 실패·캐시 없음
            raise TranslationError(
                f"NLLB 모델을 불러오지 못했습니다({self.model}): {exc}"
            ) from exc
        model.eval()
        if self.device and self.device != "cpu":
            model.to(self.device)
        self._loaded = (tokenizer, model, torch)
        return self._loaded

    def translate(self, texts: list[str], source: str, target: str) -> list[str]:
        if source not in NLLB_CODES or target not in NLLB_CODES:
            supported = ", ".join(NLLB_CODES)
            raise TranslationError(f"NLLB가 지원하지 않는 언어입니다 (지원: {supported})")
        if source == target:
            # 같은 언어면 모델을 돌리지 않는다 — 결과가 원문과 같다.
            return list(texts)
        tokenizer, model, torch = self._load()
        tokenizer.src_lang = NLLB_CODES[source]
        forced = tokenizer.convert_tokens_to_ids(NLLB_CODES[target])
        encoded = tokenizer(
            list(texts),
            return_tensors="pt",
            padding=True,
            truncation=True,
            max_length=self.max_length,
        )
        if self.device and self.device != "cpu":
            encoded = {key: value.to(self.device) for key, value in encoded.items()}
        with torch.no_grad():
            generated = model.generate(
                **encoded,
                forced_bos_token_id=forced,
                max_length=self.max_length,
                num_beams=self.num_beams,
            )
        return [text.strip() for text in tokenizer.batch_decode(generated, skip_special_tokens=True)]


class LibreTranslateTranslator:
    """자체 호스팅 LibreTranslate(오픈소스, AGPL) 번역 — API 키 불필요.

    공개 SaaS에 붙이면 요금·쿼터 문제가 생기므로 ``url``은 로컬·사내 주소를
    전제한다. 문장 목록을 한 번에 보내 왕복을 줄인다.
    """

    name = "libretranslate"

    def __init__(self, url: str = "http://127.0.0.1:5000", *, timeout: float = 30.0) -> None:
        if not url.strip():
            raise TranslationError("LibreTranslate 주소가 비어 있습니다(VT_TRANSLATE_URL)")
        self.url = url.rstrip("/")
        self.timeout = timeout

    def translate(self, texts: list[str], source: str, target: str) -> list[str]:
        if source not in LIBRE_CODES or target not in LIBRE_CODES:
            raise TranslationError("LibreTranslate 경로가 지원하지 않는 언어입니다")
        if source == target:
            return list(texts)
        try:
            import httpx
        except ImportError as exc:  # dev 의존성에 들어 있다
            raise TranslationError("LibreTranslate를 쓰려면 httpx가 필요합니다") from exc
        payload = {
            "q": list(texts),
            "source": LIBRE_CODES[source],
            "target": LIBRE_CODES[target],
            "format": "text",
        }
        try:
            response = httpx.post(f"{self.url}/translate", json=payload, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            raise TranslationError(f"LibreTranslate 호출에 실패했습니다({self.url}): {exc}") from exc
        got = data.get("translatedText")
        if isinstance(got, str):
            got = [got]
        if not isinstance(got, list):
            raise TranslationError("LibreTranslate 응답에 translatedText가 없습니다")
        return [str(text).strip() for text in got]


def build_translator(settings) -> Translator:
    """설정으로 번역기를 고른다(AC-3 — 설정만 바꾸면 교체된다)."""
    name = (settings.translator or "").strip().lower()
    if name in {"", "none", "off"}:
        raise TranslationError("번역기가 꺼져 있습니다(VT_TRANSLATOR)")
    if name == "nllb":
        return NllbTranslator(
            settings.translate_model,
            device=_translate_device(settings.device),
            offline=settings.translate_offline,
        )
    if name == "libretranslate":
        return LibreTranslateTranslator(
            getattr(settings, "translate_url", ""),
            timeout=float(getattr(settings, "translate_timeout", 30.0)),
        )
    raise TranslationError(f"모르는 번역기입니다: {name} ({', '.join(TRANSLATORS)}, none)")


def _translate_device(device: str | None) -> str:
    """전사 장치 설정을 번역에 맞게 옮긴다(``auto``는 cpu — NLLB는 mps에서 느리다)."""
    if not device or device == "auto":
        return "cpu"
    if device in {"cuda", "cpu"}:
        return device
    return "cpu"


def translate_job(
    job,
    settings,
    target: str,
    source: str | None = None,
    *,
    translator: Translator | None = None,
) -> Translation:
    """작업의 세그먼트(없으면 전사문)를 번역한다.

    화자 구분이 없어 세그먼트가 비어 있으면 전사문 전체를 한 항목으로 번역한다 —
    번역할 것이 있는데 빈 결과를 주지 않는다.
    """
    target_code = check_language(target, field="target")
    source_code = resolve_source(source, getattr(job, "language", None))
    if source_code == target_code:
        raise SameLanguage("원문과 번역 언어가 같습니다")

    segments = [dict(s) for s in (getattr(job, "segments", None) or [])]
    if not segments:
        text = str(getattr(job, "transcript", "") or "").strip()
        if not text:
            raise TranslationError("번역할 전사문이 없습니다")
        duration = float(getattr(job, "duration_seconds", 0.0) or 0.0)
        segments = [{"start": 0.0, "end": duration, "text": text}]

    active = translator or build_translator(settings)
    translated = translate_segments(segments, active, source_code, target_code)

    # 화자 표시 이름은 원문 세그먼트 규칙을 그대로 따른다(내보내기와 같은 모양).
    labels = dict(getattr(job, "speaker_labels", None) or {})
    for segment in translated:
        speaker = segment.get("speaker")
        if speaker:
            segment["speaker_name"] = labels.get(speaker, speaker)

    return Translation(
        source=source_code,
        target=target_code,
        translator=active.name,
        segments=translated,
        model=getattr(active, "model", "") or "",
    )

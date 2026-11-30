"""고유명사 사전(Issue #21) — 저장·검증·후보 추출·힌트 합치기·누수 제거."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voicetotext.config import Settings
from voicetotext.hotwords import (
    MAX_WORD_LENGTH,
    HotwordError,
    add_hotword,
    build_prompt,
    candidates_from_text,
    default_path,
    get_hotwords,
    remove_hotword,
    set_hotwords,
)
from voicetotext.jobs import clean_transcript, hint_text, _merged_hints


# --- 저장·검증 -------------------------------------------------------------


def test_set_get_roundtrip(tmp_path):
    file = tmp_path / "hotwords.json"
    assert get_hotwords(file) == []
    assert set_hotwords(file, ["김경민", "VOTX", "Zoom"]) == ["김경민", "VOTX", "Zoom"]
    assert get_hotwords(file) == ["김경민", "VOTX", "Zoom"]
    # 파일은 data_dir 안의 hotwords.json 한 건이다.
    assert json.loads(file.read_text(encoding="utf-8")) == {
        "words": ["김경민", "VOTX", "Zoom"]
    }


def test_add_deduplicates_case_insensitively(tmp_path):
    file = tmp_path / "hotwords.json"
    set_hotwords(file, ["VOTX"])
    assert add_hotword(file, "votx") == ["VOTX"]
    assert add_hotword(file, "김경민") == ["VOTX", "김경민"]


def test_remove_missing_is_noop(tmp_path):
    file = tmp_path / "hotwords.json"
    set_hotwords(file, ["VOTX"])
    assert remove_hotword(file, "없음") == ["VOTX"]
    assert remove_hotword(file, "votx") == []


def test_rejects_oversized_word(tmp_path):
    file = tmp_path / "hotwords.json"
    with pytest.raises(HotwordError):
        set_hotwords(file, ["x" * (MAX_WORD_LENGTH + 1)])


def test_rejects_too_many_words(tmp_path):
    file = tmp_path / "hotwords.json"
    from voicetotext.hotwords import MAX_HOTWORDS

    with pytest.raises(HotwordError):
        set_hotwords(file, [f"w{i}" for i in range(MAX_HOTWORDS + 1)])


def test_default_path_is_data_dir_hotwords_json(tmp_path):
    settings = Settings(data_dir=str(tmp_path), work_dir=str(tmp_path))
    assert default_path(settings) == Path(tmp_path) / "hotwords.json"


# --- 힌트 문자열 -----------------------------------------------------------


def test_build_prompt_joins_and_caps():
    assert build_prompt([]) == ""
    assert build_prompt(["김경민", "VOTX"]) == "김경민, VOTX"
    long = build_prompt([f"w{i}" for i in range(200)], max_chars=40)
    assert len(long) <= 40


# --- 후보 추출 -------------------------------------------------------------


def test_candidates_rank_repeated_words():
    text = "김경민이 회의하고 VOTX VOTX VOTX 다음 김경민이 다음 위해"
    assert candidates_from_text(text) == ["VOTX", "김경민"]


def test_candidates_strips_korean_particles():
    # 조사형("수윤의")이 기본형으로 병합된다 — 흩어지지 않는다.
    text = "수윤의 공유에만 VOTX VOTX VOTX 수윤의 VOTX"
    assert candidates_from_text(text) == ["VOTX", "수윤"]


def test_candidates_ignores_function_words():
    assert candidates_from_text("문서 정리를 한 번 하고 다음 위해 통과했다") == []


def test_candidates_requires_minimum_count():
    assert candidates_from_text("김경민이 한 번 왔다") == []


# --- 전사 흐름 연결 --------------------------------------------------------


def test_merged_hints_combines_settings_and_dictionary(tmp_path):
    settings = Settings(
        data_dir=str(tmp_path),
        work_dir=str(tmp_path),
        language_hints="Zoom,Slack",
        hint_policy="always",
    )
    set_hotwords(default_path(settings), ["김경민"])
    merged = _merged_hints(settings)
    assert merged == ["Zoom", "Slack", "김경민"]
    assert hint_text(settings) == "Zoom, Slack, 김경민"


def test_dictionary_survives_off_policy(tmp_path):
    """정책 ``off``는 기본·설정 힌트만 끈다 — 사용자가 직접 등록한 사전은 쓴다."""
    settings = Settings(
        data_dir=str(tmp_path),
        work_dir=str(tmp_path),
        language_hints="Zoom",
        hint_policy="off",
    )
    set_hotwords(default_path(settings), ["김경민"])
    assert _merged_hints(settings) == ["김경민"]


def test_off_policy_without_dictionary_is_empty(tmp_path):
    settings = Settings(
        data_dir=str(tmp_path),
        work_dir=str(tmp_path),
        language_hints="Zoom",
        hint_policy="off",
    )
    assert _merged_hints(settings) == []


def test_clean_transcript_strips_dictionary_leak(tmp_path):
    """발화에 없던 사전 낱말이 문장 끝에 새어 나오면 걷어낸다(AC-1)."""
    settings = Settings(data_dir=str(tmp_path), work_dir=str(tmp_path))
    set_hotwords(default_path(settings), ["VOTX"])
    cleaned = clean_transcript("회의는 오늘 끝냅니다. VOTX.", settings)
    assert "회의는 오늘 끝냅니다" in cleaned
    assert cleaned.count("VOTX") == 0


def test_clean_transcript_keeps_spoken_hotword_inside_sentence(tmp_path):
    """문장 안에서 실제로 말한 사전 낱말은 지우지 않는다(AC-1의 앞선 절반)."""
    settings = Settings(data_dir=str(tmp_path), work_dir=str(tmp_path))
    set_hotwords(default_path(settings), ["김경민"])
    cleaned = clean_transcript("김경민이 회의록을 맡았습니다.", settings)
    assert cleaned == "김경민이 회의록을 맡았습니다."


def test_clean_transcript_strips_repeated_dictionary_leak(tmp_path):
    """반복으로 새어 나온 사전 낱말도 반복 접기로 사라진다."""
    settings = Settings(data_dir=str(tmp_path), work_dir=str(tmp_path), language_hints="none")
    set_hotwords(default_path(settings), ["VOTX"])
    cleaned = clean_transcript("VOTX VOTX VOTX VOTX 회의 시작합니다.", settings)
    assert cleaned.count("VOTX") <= 1
    assert "회의 시작합니다" in cleaned


# --- API -------------------------------------------------------------------


@pytest.fixture
def hw_client(tmp_path):
    from fastapi.testclient import TestClient

    from voicetotext.api import create_app

    settings = Settings(
        data_dir=str(tmp_path),
        work_dir=str(tmp_path),
        engine="faster-whisper",
        model_size="tiny",
        chunk_seconds=300,
        max_upload_bytes=50 * 1024 * 1024,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def test_api_hotwords_crud(hw_client):
    assert hw_client.get("/hotwords").json() == {"words": []}
    response = hw_client.put("/hotwords", json={"words": ["김경민", "VOTX"]})
    assert response.status_code == 200
    assert response.json() == {"words": ["김경민", "VOTX"]}
    response = hw_client.post("/hotwords", json={"word": "Zoom"})
    assert response.status_code == 201
    assert response.json()["words"] == ["김경민", "VOTX", "Zoom"]
    # 중복 추가는 그대로
    assert hw_client.post("/hotwords", json={"word": "votx"}).json()["words"] == [
        "김경민", "VOTX", "Zoom"
    ]
    response = hw_client.request("DELETE", "/hotwords", json={"word": "Zoom"})
    assert response.json()["words"] == ["김경민", "VOTX"]
    assert hw_client.get("/hotwords").json() == {"words": ["김경민", "VOTX"]}


def test_api_hotwords_rejects_empty_word(hw_client):
    response = hw_client.post("/hotwords", json={"word": "  "})
    assert response.status_code == 422


def test_api_hotwords_rejects_too_many(hw_client):
    from voicetotext.hotwords import MAX_HOTWORDS

    response = hw_client.put("/hotwords", json={"words": [f"w{i}" for i in range(MAX_HOTWORDS + 1)]})
    assert response.status_code == 422
    assert hw_client.get("/hotwords").json() == {"words": []}


def test_api_hotwords_candidates_from_record(tmp_path):
    """기록의 빈출 낱말을 후보로 주고, 이미 등록된 낱말은 뺀다."""
    from fastapi.testclient import TestClient

    from conftest import FakeEngine, make_tone
    from test_api import upload, wait_done
    from voicetotext.api import create_app

    settings = Settings(
        data_dir=str(tmp_path),
        work_dir=str(tmp_path),
        engine="faster-whisper",
        model_size="tiny",
        chunk_seconds=300,
        max_upload_bytes=50 * 1024 * 1024,
    )
    app = create_app(settings, engine=FakeEngine("김경민이 회의하고 VOTX를 보고 다음 김경민이 VOTX를"))
    with TestClient(app) as client:
        audio = make_tone(tmp_path / "a.wav", seconds=1.0)
        job_id = upload(client, audio).json()["id"]
        assert wait_done(client, job_id)["state"] == "done"
        words = client.get(f"/jobs/{job_id}/hotword-candidates").json()["words"]
        assert words == ["VOTX", "김경민"]
        # 등록한 낱말은 후보에서 빠진다.
        client.put("/hotwords", json={"words": ["VOTX"]})
        assert client.get(f"/jobs/{job_id}/hotword-candidates").json()["words"] == ["김경민"]


# --- 힌트 에코(AC-2) ---------------------------------------------------------


def test_hint_echo_detects_trailing_list():
    """전사문 끝에 힌트 2개 이상이 붙으면 에코로 본다(실측 케이스)."""
    from voicetotext.hintpolicy import hint_echo

    hints = ["김경민", "김수윤", "김희윤"]
    text_ = "소스 데이터를 옮겨오는 게 아니고 고려해야 될 게 있거든 김경민, 김수윤, 김수윤, 김희윤"
    assert hint_echo(text_, hints)


def test_hint_echo_ignores_single_trailing_hint():
    """힌트가 끝에 하나만 붙으면 실제 발화일 수도 있다 — 건드리지 않는다."""
    from voicetotext.hintpolicy import hint_echo

    hints = ["김경민", "김수윤"]
    assert not hint_echo("회의는 김경민이 주재합니다.", hints)
    assert not hint_echo("그리고 김경민", hints)


def test_hint_echo_ignores_middle_occurrences():
    """문장 중간에 여러 번 나와도 끝이 아니면 에코가 아니다."""
    from voicetotext.hintpolicy import hint_echo

    hints = ["김경민", "김수윤"]
    assert not hint_echo("김경민과 김수윤이 함께 왔고 회의는 끝났습니다.", hints)


def test_pick_prefers_plain_over_echo():
    """에코가 된 힌트 결과보다 힌트 없는 결과가 길어도 힌트 없이는 골라선 안 되고,
    에코는 usable에서 제외된다."""
    from voicetotext.hintpolicy import pick

    hints = ["김경민", "김수윤", "김희윤"]
    echoed = "짧은 결과 김경민, 김수윤, 김희윤"
    plain = "정체된 화면들은 관리사항이 중요한 포인트가 있다"
    hint, chosen = pick([("h", echoed), ("", plain)], hints)
    assert hint == "" and chosen == plain


def test_clean_transcript_pipeline_keeps_names_when_spoken(tmp_path):
    """실제 파이프라인: 발화한 이름은 남고, 끝에 붙은 에코 목록은 사라진다.

    ``auto`` 정책이 힌트 없이 재전사해 에코가 된 결과를 버리는 것(원천 차단)이
    첫 번째 보호이고, 여기서는 ``clean_transcript``가 그 결과를 받았을 때
    끝의 연속 힌트 에코를 걷어내는 것을 확인한다.
    """
    from voicetotext.jobs import clean_transcript

    settings = Settings(data_dir=str(tmp_path), work_dir=str(tmp_path))
    set_hotwords(default_path(settings), ["김경민", "김수윤", "김희윤"])
    echoed = "데이터를 옮겨오는 게 아니고 김수윤이 정의한 소스 하나를 써야 되거든. 김경민, 김수윤, 김희윤"
    cleaned = clean_transcript(echoed, settings)
    assert "김수윤이 정의한 소스" in cleaned
    assert not cleaned.rstrip().endswith(("김경민", "김수윤", "김희윤"))

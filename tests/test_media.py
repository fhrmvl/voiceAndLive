from pathlib import Path

from voicetotext.media import SUPPORTED, MediaError, extension_of, plan_chunks


def test_extension_of_lowercases():
    assert extension_of("Meeting.MP3") == ".mp3"


def test_supported_covers_the_six_audio_formats():
    for ext in (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".webm"):
        assert ext in SUPPORTED


def test_plan_chunks_short_file_is_one_chunk():
    assert plan_chunks(120.0, 300) == [(0.0, 120.0)]


def test_plan_chunks_splits_long_file_with_remainder():
    chunks = plan_chunks(800.0, 300)
    assert [start for start, _ in chunks] == [0.0, 300.0, 600.0]
    assert chunks[-1][1] == 200.0
    assert sum(length for _, length in chunks) == 800.0


def test_plan_chunks_rejects_bad_chunk_seconds():
    try:
        plan_chunks(10.0, 0)
    except ValueError as exc:
        assert "chunk_seconds" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("ValueError가 나야 한다")


def test_plan_chunks_many_chunks_cover_duration():
    chunks = plan_chunks(1800.0, 300)
    assert len(chunks) == 6
    assert chunks[-1] == (1500.0, 300.0)


def test_media_error_is_exception():
    assert issubclass(MediaError, Exception)


def test_probe_duration_reads_real_file(tmp_path: Path):
    from conftest import make_tone

    from voicetotext.media import probe_duration

    wav = make_tone(tmp_path / "a.wav", seconds=3.0)
    assert abs(probe_duration(wav) - 3.0) < 0.2

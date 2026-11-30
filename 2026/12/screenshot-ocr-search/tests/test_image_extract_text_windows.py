"""image_extract_text_windows.py の、出力先の決め方・飛ばし方・移動の計画・引数のテスト。

OCR のワーカーを実際に起動するのは、真っ白な BMP を読ませる 1 本だけ（Windows だけ）。
実行: フォルダ（README.md のあるところ）で `python -m pytest tests`（pytest が要る）
"""

from __future__ import annotations

import json
import os
import struct
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import image_extract_text_windows as m  # noqa: E402
from image_extract_text_windows import (  # noqa: E402
    OCR_DIR,
    SCHEMA,
    captured_at,
    check_ready,
    invoke,
    iter_images,
    join_line_text,
    main,
    make_plan,
    output_paths,
    plan_archive,
)


def touch(path: Path, data: bytes = b"x", mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def at(day: str) -> float:
    """yyyy-mm-dd の 10 時の timestamp。画像の更新日時（撮った日）に使う。"""
    return datetime.fromisoformat(f"{day}T10:00:00").timestamp()


def write_record(out: Path, image_name: str, mtime: float | None = None) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"schema": SCHEMA, "source": {"file_name": image_name}}), encoding="utf-8")
    if mtime is not None:
        os.utime(out, (mtime, mtime))


def test_output_paths_use_subfolder_and_keep_extension_on_collision(tmp_path):
    a, b, c = tmp_path / "foo.png", tmp_path / "FOO.jpg", tmp_path / "bar.png"
    paths = output_paths([a, b, c])
    assert paths[a] == tmp_path / OCR_DIR / "foo.png.json"
    assert paths[b] == tmp_path / OCR_DIR / "FOO.jpg.json"
    assert paths[c] == tmp_path / OCR_DIR / "bar.json"


def test_output_paths_never_share_a_json_across_name_combinations(tmp_path):
    # foo.png は foo.jpg とぶつかって foo.png.json になり、foo.png.bmp の基本の名前 foo.png.json ともぶつかる
    a, b, c = tmp_path / "foo.png", tmp_path / "foo.jpg", tmp_path / "FOO.PNG.bmp"
    paths = output_paths([a, b, c])
    assert paths[a] == tmp_path / OCR_DIR / "foo.png.json"
    assert paths[b] == tmp_path / OCR_DIR / "foo.jpg.json"
    assert paths[c] == tmp_path / OCR_DIR / "FOO.PNG.bmp.json"

    # 段を重ねても重ならない
    names = ["x.png", "x.jpg", "x.png.bmp", "x.png.gif", "x.png.bmp.tif", "y.png", "y.png.png"]
    imgs = [tmp_path / n for n in names] + [tmp_path / "sub" / "x.png"]
    outs = output_paths(imgs)
    assert len({str(o).casefold() for o in outs.values()}) == len(imgs)
    assert outs[tmp_path / "sub" / "x.png"] == tmp_path / "sub" / OCR_DIR / "x.json"
    assert outs[tmp_path / "y.png.png"] == tmp_path / OCR_DIR / "y.png.json"


def test_iter_images_skips_excluded_dirs_and_other_files(tmp_path):
    touch(tmp_path / "b.PNG")
    touch(tmp_path / "a.jpg")
    touch(tmp_path / "note.txt")
    touch(tmp_path / "2026-10" / "c.png")
    touch(tmp_path / "Originals" / "d.png")
    touch(tmp_path / "thumbnails" / "e.png")
    touch(tmp_path / OCR_DIR / "f.png")
    assert [p.name for p in iter_images(tmp_path, False)] == ["a.jpg", "b.PNG"]
    assert [p.name for p in iter_images(tmp_path, True)] == ["a.jpg", "b.PNG", "c.png"]


def test_join_line_text_removes_spaces_between_japanese():
    assert join_line_text(["設", "定", "を", "保", "存"]) == "設定を保存"
    assert join_line_text(["Build", "26100", "is", "ready"]) == "Build 26100 is ready"
    assert join_line_text(["Windows", "Update", "の", "確", "認"]) == "Windows Updateの確認"


def test_captured_at_uses_modified_time_not_file_name(tmp_path):
    when = datetime(2025, 3, 4, 5, 6, 7)
    for name in ("Title-GoogleChrome-2026-11-28_18h29_55.png", "shot_20260102.png", "capture_01.png"):
        img = touch(tmp_path / name)
        os.utime(img, (when.timestamp(), when.timestamp()))
        assert captured_at(img) == (when, "modified")


def test_archive_decides_by_modified_time(tmp_path):
    now = datetime(2026, 11, 30, 12, 0, 0)
    old = touch(tmp_path / "2026-11-29_10h00_00.png")  # 名前は新しいが、更新日時は 20 日前
    new = touch(tmp_path / "2020-01-01_10h00_00.png")  # 名前は古いが、更新日時は 1 日前
    for img, days in ((old, 20), (new, 1)):
        ts = (now - timedelta(days=days)).timestamp()
        os.utime(img, (ts, ts))
    ocr = {img: tmp_path / OCR_DIR / (img.stem + ".json") for img in (old, new)}
    moves, problems, waiting = plan_archive(tmp_path, [old, new], ocr, days=14, unit="month", now=now)
    assert [mv.image for mv in moves] == [old]
    assert moves[0].dest_image == tmp_path / "2026-11" / old.name
    assert moves[0].source == "modified"
    assert problems == [] and waiting == 0


def test_make_plan_skips_up_to_date_and_refuses_foreign(tmp_path):
    old = time.time() - 1000
    done = touch(tmp_path / "done.png", mtime=old)
    write_record(tmp_path / OCR_DIR / "done.json", "done.png")
    stale = touch(tmp_path / "stale.png")
    write_record(tmp_path / OCR_DIR / "stale.json", "stale.png", mtime=old)
    other = touch(tmp_path / "other.png", mtime=old)
    write_record(tmp_path / OCR_DIR / "other.json", "renamed.png")  # 別の画像の JSON が残っている
    foreign = touch(tmp_path / "foreign.png")
    touch(tmp_path / OCR_DIR / "foreign.json", b'{"hello": 1}')
    new = touch(tmp_path / "new.png")

    plan = make_plan([done, stale, other, foreign, new], overwrite=False, max_count=None)
    assert list(plan.done) == [done]
    assert [j.image for j in plan.jobs] == [stale, other, new]
    assert [p for p, _ in plan.failures] == [foreign]

    again = make_plan([done, new], overwrite=True, max_count=1)
    assert [j.image for j in again.jobs] == [done]
    assert again.deferred == 1


def test_make_plan_reports_broken_json_and_keeps_going(tmp_path):
    null_source = touch(tmp_path / "null.png")
    touch(tmp_path / OCR_DIR / "null.json", json.dumps({"schema": SCHEMA, "source": None}).encode())
    no_name = touch(tmp_path / "noname.png")
    touch(tmp_path / OCR_DIR / "noname.json", json.dumps({"schema": SCHEMA, "source": {}}).encode())
    garbage = touch(tmp_path / "garbage.png")
    touch(tmp_path / OCR_DIR / "garbage.json", b"{not json")
    new = touch(tmp_path / "new.png")

    plan = make_plan([null_source, no_name, garbage, new], overwrite=False, max_count=None)
    assert [p for p, _ in plan.failures] == [null_source, no_name, garbage]
    assert all("壊れている" in r for _, r in plan.failures)
    assert [j.image for j in plan.jobs] == [new]
    # --overwrite でも、壊れた JSON は上書きしない
    assert [p for p, _ in make_plan([null_source], overwrite=True, max_count=None).failures] == [null_source]


def test_make_plan_skips_online_only(tmp_path, monkeypatch):
    img = touch(tmp_path / "cloud.png")
    monkeypatch.setattr(m, "is_online_only", lambda p: True)
    assert make_plan([img], overwrite=False, max_count=None).online_only == 1
    assert len(make_plan([img], overwrite=False, max_count=None, include_online_only=True).jobs) == 1


def test_plan_archive(tmp_path):
    now = datetime(2026, 11, 28, 12, 0)
    old = touch(tmp_path / "2026-10-01_10h00_00.png", mtime=at("2026-10-01"))
    recent = touch(tmp_path / "2026-11-20_10h00_00.png", mtime=at("2026-11-20"))
    no_ocr = touch(tmp_path / "2026-09-01_10h00_00.png", mtime=at("2026-09-01"))
    clash = touch(tmp_path / "2026-10-02_10h00_00.png", mtime=at("2026-10-02"))
    touch(tmp_path / "2026-10" / "2026-10-02_10h00_00.png")
    ocr_json = {p: tmp_path / OCR_DIR / (p.stem + ".json") for p in (old, recent, clash)}

    moves, problems, waiting = plan_archive(
        tmp_path, [old, recent, no_ocr, clash], ocr_json, days=14, unit="month", now=now
    )
    assert [(mv.image, mv.dest_image, mv.dest_json) for mv in moves] == [
        (old, tmp_path / "2026-10" / old.name, tmp_path / "2026-10" / OCR_DIR / "2026-10-01_10h00_00.json")
    ]
    assert [p for p, _ in problems] == [clash]
    assert waiting == 1

    day_moves, _, _ = plan_archive(tmp_path, [old], ocr_json, days=14, unit="day", now=now)
    assert day_moves[0].dest_image == tmp_path / "2026-10-01" / old.name


def test_do_move_moves_image_and_json(tmp_path):
    img = touch(tmp_path / "2026-10-01_10h00_00.png", mtime=at("2026-10-01"))
    js = tmp_path / OCR_DIR / "2026-10-01_10h00_00.json"
    write_record(js, img.name)
    moves, _, _ = plan_archive(tmp_path, [img], {img: js}, days=14, unit="month", now=datetime(2026, 11, 28))
    m.do_move(moves[0])
    assert not img.exists() and not js.exists()
    assert (tmp_path / "2026-10" / img.name).exists()
    assert (tmp_path / "2026-10" / OCR_DIR / js.name).exists()


class FakeWorker:
    def __init__(self, language, priority):
        self.ready = {"type": "ready", "language": language}

    def ocr(self, i, img):
        return {"type": "result", "id": i, "width": 10, "height": 10, "lines": [], "elapsed_ms": 1}

    def close(self):
        pass


def test_archive_returns_paths_after_move(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(m, "Worker", FakeWorker)
    monkeypatch.setattr(m.sys, "platform", "win32")
    old = touch(tmp_path / "2020-10-01_10h00_00.png")
    keep = touch(tmp_path / "keep.png")
    os.utime(keep, None)
    monkeypatch.setattr(m, "captured_at", lambda p: (datetime(2020, 10, 1), "modified") if p.name == old.name else (datetime.now(), "modified"))
    folder = tmp_path.resolve()

    assert invoke(main, [str(tmp_path), "--archive", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    moved_json = folder / "2020-10" / OCR_DIR / "2020-10-01_10h00_00.json"
    assert sorted(data["outputs"]) == sorted([str(moved_json), str(folder / OCR_DIR / "keep.json")])
    assert data["moved"] == [str(folder / "2020-10" / old.name)]
    assert all(Path(p).exists() for p in data["outputs"])


def test_check_ready_shows_install_help_for_japanese():
    with pytest.raises(m.CommandError) as e:
        check_ready({"type": "fatal", "reason": "language_unavailable", "message": "no", "available": ["en-US"]}, "ja")
    assert "Add-WindowsCapability" in str(e.value) and "en-US" in str(e.value)
    assert check_ready({"type": "ready", "language": "ja"}, "ja") == "ja"


def test_dry_run_writes_nothing(tmp_path, capsys):
    shots = tmp_path / "shots"
    touch(shots / "2026-10-01_10h00_00.png", mtime=at("2026-10-01"))
    touch(shots / "Originals" / "x.presso")

    assert invoke(main, [str(shots), "--archive", "--dry-run", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["ocr"]) == 1
    assert data["moves"][0]["to"] == str((shots / "2026-10" / "2026-10-01_10h00_00.png").resolve())
    assert sorted(p.name for p in shots.iterdir()) == ["2026-10-01_10h00_00.png", "Originals"]


def test_exclude_dir_adds_to_defaults(tmp_path, capsys):
    touch(tmp_path / "a.png")
    touch(tmp_path / "private" / "b.png")
    touch(tmp_path / "Originals" / "c.png")
    assert invoke(main, [str(tmp_path), "-r", "--exclude-dir", "private", "--dry-run", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [Path(j["image"]).name for j in data["ocr"]] == ["a.png"]


def test_arguments(tmp_path):
    assert invoke(main, []) == 2  # FOLDER は必ず渡す
    assert invoke(main, [str(tmp_path / "missing")]) == 2
    assert invoke(main, [str(tmp_path), "--max-count", "0"]) == 2
    assert invoke(main, [str(tmp_path), "--archive-days", "-1"]) == 2


def blank_bmp(path: Path, width: int = 64, height: int = 32) -> None:
    row = b"\xff" * (width * 3)
    pad = b"\0" * ((4 - len(row) % 4) % 4)
    pixels = (row + pad) * height
    header = struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 2835, 2835, 0, 0)
    path.write_bytes(header + info + pixels)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows.Media.Ocr は Windows だけ")
def test_worker_reads_blank_bmp(tmp_path):
    img = tmp_path / "blank.bmp"
    blank_bmp(img)
    worker = m.Worker("en-US", "below-normal")
    try:
        if worker.ready.get("type") != "ready":
            pytest.skip(f"OCR を使えない環境: {worker.ready.get('message')}")
        res = worker.ocr(1, img)
        missing = worker.ocr(2, tmp_path / "missing.png")
    finally:
        worker.close()
    assert res["type"] == "result" and (res["width"], res["height"]) == (64, 32)
    assert res["lines"] == []
    assert missing["type"] == "error" and missing["id"] == 2

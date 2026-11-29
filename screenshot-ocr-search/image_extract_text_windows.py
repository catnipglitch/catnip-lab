"""image-extract-text-windows: フォルダの画像を Windows 標準の OCR で読み、画像ごとの JSON に書き出す。

--archive を付けると、日数のたった画像を月（か日）のフォルダへ JSON ごと移す。

Python の標準ライブラリだけで動く。OCR は同じフォルダの ocr_worker.ps1 を Windows PowerShell 5.1 で動かして行う。
使い方は同じフォルダの README.md と `python image_extract_text_windows.py --help` を参照。

動作上の制限:
- 確かめたのは Windows 11 だけ。OCR の言語（既定 ja）が Windows に入っていなければ、入れ方を出して止まる
- HEIC は対象にしない。WebP は「WebP 画像拡張機能」を外していれば、その画像だけ失敗になる
- OCR が受け付ける大きさ（長辺 10000px）を超える画像は縮めて読む。位置は元の画像の座標に戻す
- OneDrive の「オンラインだけ」のファイルは、--include-online-only を付けないと読まずに飛ばす
- --archive の移動は上書きしない。移す先に同じ名前があれば、その 1 枚は移さずに失敗として数える
- このスクリプトが書いたものではない JSON や壊れた JSON は、--overwrite でも上書きしない

SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import traceback
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

COMMAND = "image-extract-text-windows"
TOOL_VERSION = "1.0.0"
SCHEMA = "image-extract-text-windows/v1"

# Windows.Graphics.Imaging.BitmapDecoder が既定で読める形式。WebP は Windows 11 に最初から入っている
# 「WebP 画像拡張機能」で読む（外していれば、その画像だけ失敗として数える）。HEIC は別売りの拡張機能が要るので入れない
EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")

OCR_DIR = "ocr"  # JSON を置くサブフォルダ（画像と同じフォルダの中）
# サブフォルダを見るとき（-r）に入らないフォルダ。ocr は JSON の置き場、Originals と Thumbnails は Screenpresso が
# 自分で使うフォルダ（編集用の .presso と、サムネイルのキャッシュ）。--exclude-dir で足せる
DEFAULT_EXCLUDE_DIRS = (OCR_DIR, "Originals", "Thumbnails")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

WORKER = Path(__file__).with_name("ocr_worker.ps1")

PRIORITIES = {
    "idle": 0x00000040,  # IDLE_PRIORITY_CLASS
    "below-normal": 0x00004000,  # BELOW_NORMAL_PRIORITY_CLASS
    "normal": 0x00000020,  # NORMAL_PRIORITY_CLASS
}
CREATE_NO_WINDOW = 0x08000000
# OneDrive のファイル オンデマンドで、まだ手元に無い（読むとダウンロードが始まる）ファイルの属性
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
ONLINE_ONLY_MASK = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

# Screenpresso の既定の名前（2026-11-28_19h58_55.png）と、ウィンドウのタイトルなどを前に付けた名前
# （<タイトル>-<アプリ>-2026-11-28_19h58_55.png）の日時。区切りが - _ . 空白 の yyyy-mm-dd も拾う
NAME_DATETIME = re.compile(r"(\d{4})-(\d{2})-(\d{2})_(\d{2})h(\d{2})_(\d{2})")
NAME_DATE = re.compile(r"(?<!\d)(20\d{2})[-_. ]?(\d{2})[-_. ]?(\d{2})(?!\d)")

LANGUAGE_HELP = """\
日本語の OCR 言語が入っていません。次のどちらかで入れてから、もう一度実行してください（ダウンロードは Windows 自身が行います）。
  設定: [設定] > [時刻と言語] > [言語と地域] > [言語を追加する] で「日本語」を追加する
        （追加済みなら、日本語の [...] > [言語のオプション] で「光学式文字認識」などの言語機能を入れる）
  管理者の PowerShell:
        Get-WindowsCapability -Online -Name 'Language.OCR*ja-JP*'
        Add-WindowsCapability -Online -Name 'Language.OCR~~~ja-JP~0.0.1.0'
入れた後は、サインアウトしてから入り直すと確実です。"""

SCRIPT = "python image_extract_text_windows.py"
EXAMPLES = [
    f"{SCRIPT} D:\\Pictures\\Screenshots                      # フォルダの画像を読む",
    f"{SCRIPT} D:\\Pictures\\Screenshots -r --max-count 50    # サブフォルダも見る。1 回に 50 枚まで",
    f"{SCRIPT} D:\\Pictures\\Screenshots --archive --dry-run  # OCR と、14 日たった画像の月フォルダへの移動を、表示だけする",
    f"{SCRIPT} D:\\Pictures\\Screenshots --archive            # OCR してから、14 日たった画像を JSON ごと月フォルダへ移す",
]

DESCRIPTION = f"""\
フォルダの画像（主にスクリーンショット）を Windows 標準の OCR（Windows.Media.Ocr）で読み、
画像と同じフォルダの {OCR_DIR}\\ に JSON を書く。AI のモデル・外部サービス・ネット通信は使わない。
OCR では画像を読み取りだけで開き、変更しない。画像を動かすのは --archive を付けたときだけ。

FOLDER は必ず渡す（%USERPROFILE% などの環境変数と ~ を展開する）。
対象の拡張子: {" ".join(EXTENSIONS)}
出力: foo.png → {OCR_DIR}\\foo.json。同じフォルダに foo.png と foo.jpg のように拡張子だけ違う画像があるときは、
  その全部を {OCR_DIR}\\foo.png.json・{OCR_DIR}\\foo.jpg.json にする。JSON の形は同じフォルダの README.md にある。
処理済みは飛ばす: JSON があり、画像のほうが新しくなければ読まない（--overwrite で読み直す）。
  このコマンドが書いたものでない JSON（schema が違う）は上書きせず、失敗として数える。
OneDrive のオンラインだけのファイル（読むとダウンロードが始まるもの）は既定で飛ばす（--include-online-only で読む）。
-r のとき、{", ".join(DEFAULT_EXCLUDE_DIRS)} という名前のフォルダには入らない（--exclude-dir で足せる）。

--archive: OCR の後、FOLDER の直下にある画像のうち、撮った日から --archive-days 日たったものを
  FOLDER\\<yyyy-mm>\\（--archive-unit day なら <yyyy-mm-dd>\\）へ移し、JSON も <yyyy-mm>\\{OCR_DIR}\\ へ移す。
  撮った日はファイル名の日時（2026-11-28_19h58_55 など）、無ければファイルの作成日時。
  OCR が済んでいない画像（失敗・--max-count で次回に回したもの）は移さない。
  移す先に同じ名前のファイルがあれば上書きせず、失敗として数える。--dry-run で移す内容だけを表示する。

OCR は同梱の ocr_worker.ps1 を Windows PowerShell 5.1（powershell.exe）で 1 つだけ起動して行う
（WinRT は PowerShell 7 からはそのまま呼べないため）。プロセスの優先度は既定で「通常以下」にする。
日本語の OCR 言語が入っていなければ、入れ方を表示して終了コード 1 で止まる。

stdout: 書いた JSON と移した画像のパスを 1 行に 1 つ（--json では集計を JSON で）。
途中の 1 枚が失敗しても止めず、最後に失敗した枚数と理由を stderr に出す。
終了コード: 0 = 全部できた（処理するものが無くても 0）/ 1 = 1 枚でも失敗、または OCR を始められない / 2 = 引数エラー
"""


# ---- コマンドの共通部分（エラー・ログ・終了コード）


class CommandError(Exception):
    """実行エラー（終了コード 1）。メッセージだけを stderr に出す。"""


class UsageError(Exception):
    """argparse では判定できない引数エラー（終了コード 2）。"""


class HelpFormatter(argparse.RawDescriptionHelpFormatter, argparse.ArgumentDefaultsHelpFormatter):
    """epilog の改行を保ち、各オプションに既定値を表示する。"""


def log(message: str) -> None:
    """進捗・ログを stderr に出す。"""
    print(message, file=sys.stderr, flush=True)


def emit_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, indent=2, default=str), flush=True)


def _use_utf8() -> None:
    # Windows のコンソール既定（cp932）で日本語のパスが化けたり落ちたりしないようにする
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def invoke(main: Callable[[Sequence[str] | None], int | None], argv: Sequence[str] | None = None) -> int:
    """main を実行し、例外を終了コードに変えて返す（sys.exit しない。テストからも呼ぶ）。"""
    _use_utf8()
    args = sys.argv[1:] if argv is None else argv
    verbose = "-v" in args or "--verbose" in args
    try:
        code = main(argv)
        return EXIT_OK if code is None else code
    except SystemExit as e:  # argparse の引数エラー（2）と --help（0）
        if e.code is None:
            return EXIT_OK
        return e.code if isinstance(e.code, int) else EXIT_ERROR
    except UsageError as e:
        log(f"error: {e}")
        return EXIT_USAGE
    except CommandError as e:
        log(f"error: {e}")
        return EXIT_ERROR
    except KeyboardInterrupt:
        log("error: interrupted")
        return EXIT_ERROR
    except Exception as e:
        if verbose:
            print(traceback.format_exc(), file=sys.stderr, end="", flush=True)
        else:
            log(f"error: {type(e).__name__}: {e}（-v で詳細を表示）")
        return EXIT_ERROR


def expand_folder(text: str) -> Path:
    """%OneDrive% などの環境変数と ~ を展開する。"""
    return Path(os.path.expanduser(os.path.expandvars(text)))


# ---- 対象を集める


def is_online_only(path: Path) -> bool:
    attrs = getattr(path.stat(), "st_file_attributes", 0)
    return bool(attrs & ONLINE_ONLY_MASK)


def iter_images(folder: Path, recursive: bool, exclude_dirs: Sequence[str] = DEFAULT_EXCLUDE_DIRS) -> Iterator[Path]:
    """folder の画像を、フォルダごと・名前順に返す。"""
    excluded = {d.casefold() for d in exclude_dirs}
    entries = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
    subdirs = []
    for p in entries:
        if p.is_dir():
            if not p.is_symlink() and p.name.casefold() not in excluded:
                subdirs.append(p)
        elif p.is_file() and p.suffix.casefold() in EXTENSIONS:
            yield p
    if recursive:
        for d in subdirs:
            yield from iter_images(d, recursive, exclude_dirs)


def output_paths(images: Sequence[Path]) -> dict[Path, Path]:
    """画像ごとの JSON の置き場（<画像のフォルダ>/ocr/）を決める。どの画像の組み合わせでも名前を重ねない。

    名前は「拡張子を除いた名前 + .json」を基本にする。同じフォルダでその名前が別の画像とぶつかる画像は
    （`foo.png` と `foo.jpg`、`foo.png` を拡張子ごと残した `foo.png.json` と `foo.png.bmp` の `foo.png.json` など）、
    拡張子ごと残した名前（画像の名前 + .json）にする。ぶつからなくなるまで繰り返す。
    比べるときは大文字小文字を区別しない（Windows のファイル名と同じ）。
    それでも残るぶつかり（大文字小文字だけ違う画像が並ぶフォルダなど）は、名前順で 2 番目から `~2` `~3` を足す。
    """
    by_dir: dict[Path, list[Path]] = {}
    for img in images:
        by_dir.setdefault(img.parent, []).append(img)
    result: dict[Path, Path] = {}
    for parent, imgs in by_dir.items():
        full: set[Path] = set()  # 拡張子ごと残す画像
        while True:
            names = {img: (img.name if img in full else img.stem) for img in imgs}
            counts: dict[str, int] = {}
            for n in names.values():
                counts[n.casefold()] = counts.get(n.casefold(), 0) + 1
            grow = {img for img, n in names.items() if counts[n.casefold()] > 1 and img not in full}
            if not grow:
                break
            full |= grow
        used: set[str] = set()
        for img in sorted(imgs, key=lambda p: (p.name.casefold(), p.name)):
            base = names[img]
            name, i = base + ".json", 1
            while name.casefold() in used:
                i += 1
                name = f"{base}~{i}.json"
            used.add(name.casefold())
            result[img] = parent / OCR_DIR / name
    return {img: result[img] for img in images}


FOREIGN = "foreign"
BROKEN = "broken"


def read_existing(path: Path) -> dict | None | str:
    """既存の JSON を読む。無ければ None、このコマンドのものでなければ FOREIGN、形が崩れていれば BROKEN。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return BROKEN
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return FOREIGN
    source = data.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("file_name"), str):
        return BROKEN
    return data


def is_up_to_date(img: Path, out: Path, existing: dict) -> bool:
    same_source = existing["source"]["file_name"] == img.name
    return same_source and out.stat().st_mtime >= img.stat().st_mtime


@dataclass
class Job:
    image: Path
    output: Path


@dataclass
class Plan:
    jobs: list[Job] = field(default_factory=list)
    done: dict[Path, Path] = field(default_factory=dict)  # OCR 済みの画像 → JSON
    deferred: int = 0  # --max-count で次回に回したもの
    online_only: int = 0
    failures: list[tuple[Path, str]] = field(default_factory=list)


def make_plan(
    images: Sequence[Path], *, overwrite: bool, max_count: int | None, include_online_only: bool = False
) -> Plan:
    plan = Plan()
    for img, out in output_paths(images).items():
        try:
            existing = read_existing(out)
            if existing == FOREIGN:
                plan.failures.append((img, f"{OCR_DIR}\\{out.name} はこのコマンドが書いた JSON ではないので上書きしません"))
                continue
            if existing == BROKEN:
                plan.failures.append(
                    (img, f"{OCR_DIR}\\{out.name} が壊れている（読めない・source.file_name が無い）ので上書きしません")
                )
                continue
            if isinstance(existing, dict) and not overwrite and is_up_to_date(img, out, existing):
                plan.done[img] = out
                continue
            if not include_online_only and is_online_only(img):
                plan.online_only += 1
                continue
        except OSError as e:
            plan.failures.append((img, f"状態を確かめられません: {e}"))
            continue
        if max_count is not None and len(plan.jobs) >= max_count:
            plan.deferred += 1
            continue
        plan.jobs.append(Job(img, out))
    return plan


# ---- 撮った日と移す先


def captured_at(img: Path) -> tuple[datetime, str]:
    """撮った日時と、その出どころ（"name" か "created"）を返す。"""
    m = NAME_DATETIME.search(img.name)
    if m:
        try:
            return datetime(*map(int, m.groups())), "name"
        except ValueError:
            pass
    m = NAME_DATE.search(img.name)
    if m:
        try:
            return datetime(*map(int, m.groups())), "name"
        except ValueError:
            pass
    st = img.stat()
    created = getattr(st, "st_birthtime", None) or st.st_ctime
    return datetime.fromtimestamp(created), "created"


def date_folder(when: datetime, unit: str) -> str:
    return when.strftime("%Y-%m-%d" if unit == "day" else "%Y-%m")


@dataclass
class Move:
    image: Path
    json: Path
    dest_image: Path
    dest_json: Path
    captured: datetime
    source: str


def plan_archive(
    folder: Path,
    top_images: Sequence[Path],
    ocr_json: dict[Path, Path],
    *,
    days: int,
    unit: str,
    now: datetime,
) -> tuple[list[Move], list[tuple[Path, str]], int]:
    """移すものと、移せないもの（理由つき）と、OCR 待ちで今回は移さない枚数を返す。"""
    moves: list[Move] = []
    problems: list[tuple[Path, str]] = []
    waiting = 0
    cutoff = now - timedelta(days=days)
    for img in top_images:
        when, source = captured_at(img)
        if when > cutoff:
            continue
        out = ocr_json.get(img)
        if out is None:
            waiting += 1
            continue
        dest_dir = folder / date_folder(when, unit)
        dest_image = dest_dir / img.name
        dest_json = dest_dir / OCR_DIR / out.name
        clash = [p for p in (dest_image, dest_json) if p.exists()]
        if clash:
            problems.append((img, f"移す先に同じ名前のファイルがあるので移しません: {clash[0]}"))
            continue
        moves.append(Move(img, out, dest_image, dest_json, when, source))
    return moves, problems, waiting


def do_move(move: Move) -> None:
    """画像と JSON を移す。os.rename は移す先にファイルがあると失敗するので、上書きしない。"""
    move.dest_json.parent.mkdir(parents=True, exist_ok=True)
    os.rename(move.image, move.dest_image)
    try:
        os.rename(move.json, move.dest_json)
    except OSError:
        os.rename(move.dest_image, move.image)  # JSON を移せなければ、画像も戻す
        raise


# ---- JSON を作る


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def join_line_text(words: Sequence[str]) -> str:
    """OCR の単語を 1 行の文字列にする。日本語どうしの間には空白を入れない。

    Windows の OCR は日本語を 1 文字ずつの単語で返し、OcrLine.Text はその間に空白を挟む
    （「設 定」）。日本語の文字に接しない単語の間（英数字どうし）だけ空白を残す。
    """
    out = ""
    for w in words:
        if not w:
            continue
        if out and not (_is_cjk(out[-1]) or _is_cjk(w[0])):
            out += " "
        out += w
    return out


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3000 <= code <= 0x30FF  # 記号・ひらがな・カタカナ
        or 0x3400 <= code <= 0x9FFF  # 漢字
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFFEF  # 全角英数・半角カナ
        or 0x20000 <= code <= 0x2FFFF
    )


def build_record(img: Path, result: dict[str, Any], language: str, processed_at: datetime) -> dict[str, Any]:
    st = img.stat()
    lines = []
    for line in result.get("lines") or []:
        words = line.get("words") or []
        lines.append(
            {
                "text": join_line_text([w["text"] for w in words]) if words else line.get("text", ""),
                "bbox": line.get("bbox"),
                "words": words,
            }
        )
    when, source = captured_at(img)
    return {
        "schema": SCHEMA,
        "tool": {"name": COMMAND, "version": TOOL_VERSION},
        "source": {
            "file_name": img.name,
            "size_bytes": st.st_size,
            "modified": _iso(st.st_mtime),
            "captured": when.astimezone().isoformat(timespec="seconds"),
            "captured_from": source,
        },
        "image": {
            "width": result["width"],
            "height": result["height"],
            "decoder": result.get("decoder"),
            "ocr_scale": result.get("scale", 1.0),
        },
        "ocr": {
            "engine": "Windows.Media.Ocr",
            "language": language,
            "text_angle": result.get("text_angle"),
            "text": "\n".join(line["text"] for line in lines),
            "lines": lines,
        },
        "processed_at": processed_at.astimezone().isoformat(timespec="seconds"),
        "elapsed_ms": result.get("elapsed_ms"),
    }


def write_json(path: Path, data: dict[str, Any]) -> None:
    """一時ファイルに書いてから置き換える（途中で止まっても壊れた JSON を残さない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---- OCR のワーカー


def set_own_priority(priority: str) -> None:
    if sys.platform != "win32":
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), PRIORITIES[priority])


def powershell_exe() -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


class Worker:
    """ocr_worker.ps1 を 1 つ起動し、1 行 1 JSON でやりとりする。"""

    def __init__(self, language: str, priority: str):
        exe = powershell_exe()
        if not Path(exe).exists():
            raise CommandError(f"Windows PowerShell 5.1 が見つかりません: {exe}")
        self.proc = subprocess.Popen(
            [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(WORKER), "-Language", language],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            creationflags=PRIORITIES[priority] | CREATE_NO_WINDOW,
        )
        self.ready = self._read()

    def _read(self) -> dict[str, Any]:
        assert self.proc.stdout is not None
        while True:
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise CommandError(f"OCR のワーカーが止まりました: {err.strip() or '(stderr なし)'}")
            line = line.strip()
            if line.startswith("{"):
                return json.loads(line)

    def ocr(self, req_id: int, path: Path) -> dict[str, Any]:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"id": req_id, "path": str(path)}) + "\n")
        self.proc.stdin.flush()
        return self._read()

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.write("\n")
                self.proc.stdin.close()
                self.proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()


def check_ready(ready: dict[str, Any], language: str) -> str:
    """ワーカーの最初の返事を見て、使う言語を返す。使えなければ CommandError。"""
    if ready.get("type") == "ready":
        return ready.get("language", language)
    if ready.get("reason") == "language_unavailable":
        available = ", ".join(ready.get("available") or []) or "なし"
        msg = f"{ready.get('message')}（入っている OCR の言語: {available}）"
        if language.casefold().startswith("ja"):
            msg += "\n" + LANGUAGE_HELP
        raise CommandError(msg)
    raise CommandError(f"OCR を始められません: {ready.get('message')}")


# ---- main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=COMMAND,
        description=DESCRIPTION,
        epilog="examples:\n" + "\n".join(f"  {e}" for e in EXAMPLES),
        formatter_class=HelpFormatter,
    )
    parser.add_argument("folder", help="画像のあるフォルダ（スクリーンショットの保存先など）")
    parser.add_argument("-r", "--recursive", action="store_true", help="サブフォルダの画像も読む")
    parser.add_argument(
        "--exclude-dir",
        action="append",
        default=[],
        metavar="NAME",
        help=f"-r で入らないフォルダの名前を足す（何度でも指定できる。{', '.join(DEFAULT_EXCLUDE_DIRS)} は常に入らない）",
    )
    parser.add_argument(
        "--max-count", type=int, default=None, help="1 回に OCR する最大枚数（処理済みは数えない。省略時は無制限）"
    )
    parser.add_argument("--overwrite", action="store_true", help="処理済みの画像も読み直して JSON を書き直す")
    parser.add_argument(
        "--include-online-only", action="store_true", help="OneDrive のオンラインだけのファイルも読む（ダウンロードが始まる）"
    )
    parser.add_argument("--language", default="ja", help="OCR の言語（BCP-47。en-US など）")
    parser.add_argument(
        "--priority", choices=list(PRIORITIES), default="below-normal", help="このコマンドと OCR のプロセスの優先度"
    )
    parser.add_argument("--archive", action="store_true", help="OCR の後、日数のたった画像を日付のフォルダへ JSON ごと移す")
    parser.add_argument("--archive-days", type=int, default=14, help="--archive で移す画像の、撮った日からの日数")
    parser.add_argument(
        "--archive-unit", choices=["month", "day"], default="month", help="--archive の移す先のフォルダ（month = yyyy-mm、day = yyyy-mm-dd）"
    )
    parser.add_argument("--json", action="store_true", help="集計を JSON で stdout に出す")
    parser.add_argument("--dry-run", action="store_true", help="OCR も移動もせず、する予定のことだけを出す")
    parser.add_argument("-v", "--verbose", action="store_true", help="1 枚ごとの時間などを stderr に出す")
    return parser


def resolve_folder(text: str) -> Path:
    if not text.strip():
        raise UsageError("FOLDER を指定してください")
    folder = expand_folder(text)
    if not folder.is_dir():
        raise UsageError(f"フォルダがありません: {folder}")
    return folder.resolve()


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_count is not None and args.max_count < 1:
        raise UsageError("--max-count は 1 以上にしてください")
    if args.archive_days < 0:
        raise UsageError("--archive-days は 0 以上にしてください")
    folder = resolve_folder(args.folder)
    exclude_dirs = tuple(dict.fromkeys([*DEFAULT_EXCLUDE_DIRS, *args.exclude_dir]))
    if sys.platform != "win32" and not args.dry_run:
        raise CommandError("Windows でだけ動きます（Windows.Media.Ocr を使うため）")

    set_own_priority(args.priority)
    images = list(iter_images(folder, args.recursive, exclude_dirs))
    plan = make_plan(
        images, overwrite=args.overwrite, max_count=args.max_count, include_online_only=args.include_online_only
    )
    log(
        f"{folder}: 画像 {len(images)} 枚、OCR する {len(plan.jobs)} 枚、処理済み {len(plan.done)} 枚"
        + (f"、次回に回す {plan.deferred} 枚" if plan.deferred else "")
        + (f"、オンラインだけで飛ばす {plan.online_only} 枚" if plan.online_only else "")
    )
    top_images = [p for p in images if p.parent == folder]
    now = datetime.now()

    if args.dry_run:
        return dry_run(args, folder, plan, top_images, now)

    written: list[str] = []
    failures = list(plan.failures)
    times: list[float] = []
    language = args.language
    started = time.perf_counter()
    if plan.jobs:
        worker = Worker(args.language, args.priority)
        try:
            language = check_ready(worker.ready, args.language)
            if args.verbose:
                log(f"OCR: 言語 {language}、PowerShell {worker.ready.get('powershell')}、最大 {worker.ready.get('max_image_dimension')}px")
            for i, job in enumerate(plan.jobs, 1):
                res = worker.ocr(i, job.image)
                if res.get("type") != "result":
                    failures.append((job.image, res.get("message") or "不明なエラー"))
                    log(f"[{i}/{len(plan.jobs)}] 失敗: {job.image.name}: {res.get('message')}")
                    continue
                try:
                    write_json(job.output, build_record(job.image, res, language, datetime.now(timezone.utc)))
                except (OSError, KeyError, ValueError) as e:
                    failures.append((job.image, f"JSON を書けません: {e}"))
                    continue
                plan.done[job.image] = job.output
                written.append(str(job.output))
                times.append(float(res.get("elapsed_ms") or 0))
                if not args.json and not args.archive:  # --archive のときは移したあとのパスを後で出す
                    print(job.output, flush=True)
                if args.verbose:
                    log(f"[{i}/{len(plan.jobs)}] {job.image.name}: {res.get('elapsed_ms')} ms, {len(res.get('lines') or [])} 行")
        finally:
            worker.close()
    total = time.perf_counter() - started
    avg = sum(times) / len(times) if times else 0.0
    log(
        f"OCR {len(written)} 枚、{total:.1f} 秒"
        + (f"（OCR だけで 1 枚あたり平均 {avg:.0f} ms）" if times else "")
    )

    moved: list[str] = []
    moved_json: dict[str, str] = {}
    waiting = 0
    if args.archive:
        moves, problems, waiting = plan_archive(
            folder, top_images, plan.done, days=args.archive_days, unit=args.archive_unit, now=now
        )
        failures.extend(problems)
        for m in moves:
            try:
                do_move(m)
            except OSError as e:
                failures.append((m.image, f"移せません: {e}"))
                continue
            moved.append(str(m.dest_image))
            moved_json[str(m.json)] = str(m.dest_json)
            if not args.json:
                print(m.dest_image, flush=True)
        written = [moved_json.get(w, w) for w in written]  # 移した JSON は移したあとのパスで返す
        if not args.json:
            for w in written:
                print(w, flush=True)
        log(f"移動 {len(moved)} 枚" + (f"（OCR がまだで移さない {waiting} 枚）" if waiting else ""))

    if failures:
        log(f"失敗 {len(failures)} 枚:")
    for p, reason in failures:
        log(f"  {p}: {reason}")
    if args.json:
        emit_json(
            {
                "folder": str(folder),
                "outputs": written,
                "moved": moved,
                "up_to_date": len(plan.done) - len(written),
                "deferred": plan.deferred,
                "online_only_skipped": plan.online_only,
                "archive_waiting_for_ocr": waiting,
                "failures": [{"image": str(p), "reason": r} for p, r in failures],
                "language": language,
                "seconds": round(total, 3),
                "ocr_ms_average": round(avg, 1),
            },
        )
    return EXIT_ERROR if failures else EXIT_OK


def dry_run(args, folder: Path, plan: Plan, top_images: Sequence[Path], now: datetime) -> int:
    """OCR も移動もせず、する予定のことを出す。移す予定は、今回 OCR する画像も OCR できた前提で数える。"""
    failures = list(plan.failures)
    moves: list[Move] = []
    waiting = 0
    if args.archive:
        will_have = dict(plan.done)
        will_have.update({j.image: j.output for j in plan.jobs})
        moves, problems, waiting = plan_archive(
            folder, top_images, will_have, days=args.archive_days, unit=args.archive_unit, now=now
        )
        failures.extend(problems)
        by_dest: dict[str, int] = {}
        for m in moves:
            key = m.dest_image.parent.name
            by_dest[key] = by_dest.get(key, 0) + 1
        from_name = sum(1 for m in moves if m.source == "name")
        log(
            f"移す予定 {len(moves)} 枚（撮った日: ファイル名 {from_name} 枚、作成日時 {len(moves) - from_name} 枚）: "
            + (", ".join(f"{k}\\ へ {v} 枚" for k, v in sorted(by_dest.items())) or "なし")
            + (f"、OCR がまだで移さない {waiting} 枚" if waiting else "")
        )
    for p, reason in failures:
        log(f"  移せない・読めない: {p}: {reason}")
    if args.json:
        emit_json(
            {
                "dry_run": True,
                "folder": str(folder),
                "ocr": [{"image": str(j.image), "output": str(j.output)} for j in plan.jobs],
                "up_to_date": len(plan.done),
                "deferred": plan.deferred,
                "online_only_skipped": plan.online_only,
                "moves": [
                    {
                        "image": str(m.image),
                        "to": str(m.dest_image),
                        "json_to": str(m.dest_json),
                        "captured": m.captured.isoformat(timespec="seconds"),
                        "captured_from": m.source,
                    }
                    for m in moves
                ],
                "archive_waiting_for_ocr": waiting,
                "failures": [{"image": str(p), "reason": r} for p, r in failures],
            },
        )
    else:
        for j in plan.jobs:
            print(f"ocr\t{j.image}\t{j.output}")
        for m in moves:
            print(f"move\t{m.image}\t{m.dest_image}")
    return EXIT_ERROR if failures else EXIT_OK


if __name__ == "__main__":
    sys.exit(invoke(main))

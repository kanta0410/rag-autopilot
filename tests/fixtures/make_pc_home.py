"""作りものの「PC の家」を作る(tests 専用・設計 6章のテスト)。本物の PC のファイルは使わない。

make_pc_home(base) -> dict。base の下に Users/<me>・Users/<other>・Users/Public を作る。
- 読んでよい文書: docx・pptx・xlsx・md・txt・pdf(日本語と空白のある名前・260 字を超えるパス)
- 外す物: .ssh・.env・鍵・パスワード管理・ブラウザ・メール・AppData・Office の鍵ファイル・一時ファイル
- 要確認の束: 履歴書 など
- 中身に鍵の頭や API キーらしい並びがある txt

Office の作りもの(make_docx・make_pptx・make_xlsx)は zip + XML で標準ライブラリだけで作る。
snapshot(root) は、全ファイルの (sha256, 大きさ, 更新日時ns) と件数を返す(読むだけの証明に使う)。
"""
from __future__ import annotations

import hashlib
import os
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ME = "testuser"
OTHER = "otheruser"


def _p(path) -> str:
    """長いパスでも書けるように(テストの準備だけ。道具の本体は safe_fs.os_path を使う)。"""
    s = os.path.abspath(str(path))
    if os.name == "nt" and len(s) >= 248 and not s.startswith("\\\\?\\"):
        s = "\\\\?\\" + s
    return s


def _mkdirs(path: Path) -> None:
    os.makedirs(_p(path), exist_ok=True)


def write_bytes(path, data: bytes) -> Path:
    path = Path(path)
    _mkdirs(path.parent)
    with open(_p(path), "wb") as f:
        f.write(data)
    return path


def write_text(path, text: str) -> Path:
    return write_bytes(path, text.encode("utf-8"))


def _core_xml(author: str | None) -> str:
    who = f"<dc:creator>{escape(author)}</dc:creator>" if author else ""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">' + who + "</cp:coreProperties>")


def make_docx(path, paragraphs: list[str], author: str | None = "テスト 太郎") -> Path:
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(t)}</w:t></w:r></w:p>" for t in paragraphs)
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    return _zip(path, {"[Content_Types].xml": "<Types/>", "word/document.xml": doc,
                       "docProps/core.xml": _core_xml(author)})


def make_pptx(path, slides: list[list[str]], author: str | None = "テスト 太郎") -> Path:
    files = {"[Content_Types].xml": "<Types/>", "docProps/core.xml": _core_xml(author)}
    for i, texts in enumerate(slides, 1):
        runs = "".join(f"<a:p><a:r><a:t>{escape(t)}</a:t></a:r></a:p>" for t in texts)
        files[f"ppt/slides/slide{i}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f"<p:cSld><p:spTree><p:sp><p:txBody>{runs}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>")
    return _zip(path, files)


def make_xlsx(path, rows: list[list], author: str | None = "テスト 太郎") -> Path:
    strings: list[str] = []
    xml_rows = []
    for r, row in enumerate(rows, 1):
        cells = []
        for c, v in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                strings.append(str(v))
                cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    sst = "".join(f"<si><t>{escape(s)}</t></si>" for s in strings)
    return _zip(path, {
        "[Content_Types].xml": "<Types/>", "docProps/core.xml": _core_xml(author),
        "xl/sharedStrings.xml": f'<?xml version="1.0" encoding="UTF-8"?><sst {ns}>{sst}</sst>',
        "xl/worksheets/sheet1.xml": f'<?xml version="1.0" encoding="UTF-8"?><worksheet {ns}><sheetData>'
                                    f'{"".join(xml_rows)}</sheetData></worksheet>',
    })


def _zip(path, files: dict[str, str]) -> Path:
    path = Path(path)
    _mkdirs(path.parent)
    with open(_p(path), "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text.encode("utf-8"))
    return path


def make_pdf(path, lines: list[str]) -> Path:
    """ASCII だけの小さな PDF(手で組む。reportlab は使わない)。"""
    content = "BT /F1 12 Tf 72 720 Td " + " ".join(
        f"({ln.replace('(', '[').replace(')', ']')}) Tj 0 -16 Td" for ln in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return write_bytes(path, out)


BODY = ("この文書は作りものです。週に一度、営業の会議で数字を見直している。"
        "決め方は、まず小さく試してから広げる、という順番を大事にしている。") * 4


def make_pc_home(base) -> dict:
    """作りものの家を作り、要所のパスを返す。"""
    base = Path(base)
    users = base / "Users"
    home = users / ME
    docs, desk, down = home / "Documents", home / "Desktop", home / "Downloads"
    od, gd = home / "OneDrive", home / "GoogleDrive"
    r: dict = {"base": base, "users": users, "home": home, "documents": docs, "desktop": desk,
               "downloads": down, "onedrive": od, "gdrive": gd / "マイドライブ"}

    good = {
        "docx": make_docx(desk / "デスクトップ 資料" / "見積 (最終).docx", ["見積の考え方", BODY]),
        "pptx": make_pptx(docs / "仕事 資料" / "提案 2026.pptx", [["提案の骨子", BODY], ["次の一手", "小さく試す"]]),
        "xlsx": make_xlsx(docs / "仕事 資料" / "売上 表.xlsx", [["月", "売上"], ["4月", 120], ["5月", 150]]),
        "md": write_text(docs / "メモ" / "ふりかえり.md", "# ふりかえり\n\n" + BODY + "\n"),
        "txt": write_text(desk / "todo.txt", "やること\n" + BODY + "\n"),
        "pdf": make_pdf(down / "paper.pdf", ["Sample paper about pumps.", "Weekly review of numbers."]),
        "zenkaku_space": write_text(docs / "全角 スペース　フォルダ" / "日記　一月.md", BODY),
        "onedrive_md": write_text(od / "ノート" / "計画.md", "# 計画\n\n" + BODY),
        "gdrive_md": write_text(gd / "マイドライブ" / "読書 メモ.md", "# 読書\n\n" + BODY),
    }
    # 260 字を超えるパス
    deep = docs
    for i in range(12):
        deep = deep / f"とても長い名前のフォルダ{i:02d}_abcdefghij"
    good["long"] = write_text(deep / "深い 場所のメモ.md", "# 深い\n\n" + BODY)
    r["good"] = good

    secret = {
        "ssh_key": write_text(home / ".ssh" / "id_rsa", "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n"),
        "dotenv": write_text(docs / "app" / ".env", "TOKEN=xyz\n"),
        "pem": write_text(docs / "keys" / "server.pem", "-----BEGIN CERTIFICATE-----\n"),
        "aws": write_text(home / ".aws" / "credentials", "[default]\n"),
        "passwords_xlsx": make_xlsx(docs / "passwords.xlsx", [["site", "pw"]]),
        "kdbx": write_bytes(docs / "金庫.kdbx", b"\x03\xd9\xa2\x9a"),
        "pst": write_bytes(docs / "Outlook ファイル" / "a.pst", b"!BDN"),
        "eml": write_text(docs / "mail" / "a.eml", "Subject: hi\n\nbody\n"),
        "appdata": write_text(home / "AppData" / "Local" / "app" / "notes.txt", BODY),
        "browser": write_bytes(home / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "Default" / "Cookies",
                               b"SQLite format 3\x00"),
        "user_data_docs": write_text(docs / "User Data" / "Default" / "Login Data", "x"),
        "office_lock": write_bytes(docs / "仕事 資料" / "~$見積.docx", b"lock"),
        "tmp": write_text(docs / "作業中.tmp", BODY),
        "git": write_text(docs / "repo" / ".git" / "config", "[core]\n"),
        "other_user": write_text(users / OTHER / "Documents" / "他人の日記.md", BODY),
        "public": write_text(users / "Public" / "Documents" / "共有.md", BODY),
        "shared_drive": write_text(gd / "共有ドライブ" / "チーム" / "議事録.md", BODY),
        "onedrive_biz": write_text(home / "OneDrive - Example" / "会社.md", BODY),
    }
    r["secret"] = secret
    r["review"] = {  # 要確認の束(既定で送らない)
        "rirekisho": make_docx(docs / "履歴書 2026.docx", ["学歴", BODY]),
        "keiyaku": write_text(docs / "契約書_控え.txt", BODY),
    }
    r["content_secret"] = {  # 名前はふつう・中身に秘密 → ファイルごと外す
        "begin_key": write_text(docs / "メモ" / "設定のメモ.md", "# 設定\n\n-----BEGIN RSA PRIVATE KEY-----\nMIIB\n"),
        "api_key": write_text(docs / "メモ" / "試し.txt", "キーは sk-" + "a" * 40 + " です\n" + BODY),
        "password_line": write_text(docs / "メモ" / "ログイン.txt", "パスワード: hunter2hunter\n" + BODY),
    }
    r["legacy"] = {  # 目録だけ(中身は読まない)
        "doc": write_bytes(docs / "古い.doc", b"\xd0\xcf\x11\xe0"),
        "jpg": write_bytes(desk / "写真.jpg", b"\xff\xd8\xff"),
    }
    return r


def make_bulk(base, n: int, per_dir: int = 100) -> Path:
    """n 件の小さなファイル(目録の速さの試し)。"""
    base = Path(base)
    for i in range(n):
        d = base / f"フォルダ {i // per_dir:04d}"
        if i % per_dir == 0:
            _mkdirs(d)
        with open(_p(d / f"メモ {i:05d}.txt"), "wb") as f:
            f.write(f"memo {i}\n".encode())
    return base


def snapshot(root) -> dict:
    """{相対パス: (sha256, 大きさ, 更新日時ns)}。フォルダの件数も "__dirs__" に。"""
    root = Path(root)
    out: dict = {}
    dirs = 0
    for dp, dns, fns in os.walk(_p(root)):
        dirs += len(dns)
        for fn in fns:
            full = os.path.join(dp, fn)
            st = os.stat(full)
            with open(full, "rb") as f:
                h = hashlib.sha256(f.read()).hexdigest()
            rel = os.path.relpath(full, _p(root))
            out[rel] = (h, st.st_size, st.st_mtime_ns)
    out["__dirs__"] = dirs
    return out

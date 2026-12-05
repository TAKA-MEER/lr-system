import logging
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

logger = logging.getLogger(__name__)

# ---- スタイル定数 ----
COLOR_HEADER = "1F497D"   # 濃い青
HEADER_FILL  = PatternFill("solid", fgColor="D9E1F2")
FONT_NAME    = "游ゴシック"
_THIN        = Side(style="thin", color="000000")
BORDER       = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

# 列幅(A〜E)。協議事項の表(5列)に合わせ、他の表はセル結合で幅をそろえる
COL_WIDTHS = {"A": 6, "B": 22, "C": 30, "D": 30, "E": 12}


def generate_xlsx(minutes: dict, output_path: str):
    """
    minutes JSON を受け取り、一般的な議事録フォーマットの xlsx を生成する。
    社内テンプレートが決まり次第、この関数を差し替える。
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "議事録"
    for col, width in COL_WIDTHS.items():
        ws.column_dimensions[col].width = width

    # 印刷設定: A4縦・横幅1ページに収める
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.top = ws.page_margins.bottom = 2.0 / 2.54
    ws.page_margins.left = ws.page_margins.right = 2.5 / 2.54

    # ---- タイトル ----
    ws.merge_cells("A1:E1")
    c = ws["A1"]
    c.value = "お 立 会 試 験  議 事 録"
    c.font = Font(name=FONT_NAME, size=16, bold=True, color=COLOR_HEADER)
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    row = 3  # 2行目は空行

    # ---- 基本情報テーブル ----
    attendees = minutes.get("attendees", {})
    client_names  = "、".join(attendees.get("client", []))  or "（未入力）"
    our_names     = "、".join(attendees.get("our_side", [])) or "（未入力）"

    info_rows = [
        ("試験名",   minutes.get("trial_name", "")),
        ("日時",     minutes.get("date", "")),
        ("場所",     minutes.get("location", "")),
        ("参加者",   f"相手方: {client_names}\n自社: {our_names}"),
    ]
    for label, value in info_rows:
        _set_cell(ws, row, 1, 1, label, bold=True, header=True)
        _set_cell(ws, row, 2, 5, value)
        if "\n" in str(value):
            ws.row_dimensions[row].height = 15 * (str(value).count("\n") + 1) + 3
        row += 1

    row += 1

    # ---- 協議事項 ----
    row = _add_section_heading(ws, row, "１．協議事項")

    discussions = minutes.get("discussions", [])
    if discussions:
        headers = ["No", "議題", "相手方 要望・確認事項", "自社 回答・対応", "状態"]
        for j, h in enumerate(headers, 1):
            _set_cell(ws, row, j, j, h, bold=True, header=True, center=True)
        row += 1

        for idx, d in enumerate(discussions, 1):
            _set_cell(ws, row, 1, 1, str(idx), center=True)
            _set_cell(ws, row, 2, 2, d.get("topic", ""))
            _set_cell(ws, row, 3, 3, d.get("client_request") or "")
            _set_cell(ws, row, 4, 4, d.get("our_response") or "")
            _set_cell(ws, row, 5, 5, d.get("status", ""), center=True)
            row += 1
    else:
        _set_text(ws, row, "（協議事項なし）")
        row += 1

    row += 1

    # ---- アクションアイテム ----
    row = _add_section_heading(ws, row, "２．アクションアイテム")

    actions = minutes.get("action_items", [])
    if actions:
        # 対応内容は B〜C 列を結合して幅を取る
        _set_cell(ws, row, 1, 1, "No", bold=True, header=True, center=True)
        _set_cell(ws, row, 2, 3, "対応内容", bold=True, header=True, center=True)
        _set_cell(ws, row, 4, 4, "担当", bold=True, header=True, center=True)
        _set_cell(ws, row, 5, 5, "期限", bold=True, header=True, center=True)
        row += 1

        for idx, a in enumerate(actions, 1):
            owner_label = "自社" if a.get("owner") == "our_side" else "相手方" if a.get("owner") == "client" else a.get("owner", "")
            _set_cell(ws, row, 1, 1, str(idx), center=True)
            _set_cell(ws, row, 2, 3, a.get("content", ""))
            _set_cell(ws, row, 4, 4, owner_label, center=True)
            _set_cell(ws, row, 5, 5, a.get("deadline") or "", center=True)
            row += 1
    else:
        _set_text(ws, row, "（アクションアイテムなし）")
        row += 1

    row += 1

    # ---- 備考 ----
    row = _add_section_heading(ws, row, "３．備考")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
    notes = minutes.get("notes", "") or ""
    _set_text(ws, row, notes)
    ws.cell(row=row, column=1).alignment = Alignment(wrap_text=True, vertical="top")
    if notes:
        ws.row_dimensions[row].height = max(18, 15 * (notes.count("\n") + 1 + len(notes) // 50))
    row += 2

    # ---- 承認欄 ----
    row = _add_section_heading(ws, row, "４．承認")
    _set_cell(ws, row, 1, 3, "相手方 確認", bold=True, header=True, center=True)
    _set_cell(ws, row, 4, 5, "自社 確認",   bold=True, header=True, center=True)
    row += 1
    _set_cell(ws, row, 1, 3, "")
    _set_cell(ws, row, 4, 5, "")
    ws.row_dimensions[row].height = 50

    wb.save(output_path)
    logger.info(f"xlsx 生成完了: {output_path}")


# ------------------------------------------------------------------
# ヘルパー関数
# ------------------------------------------------------------------

def _add_section_heading(ws, row: int, text: str) -> int:
    c = ws.cell(row=row, column=1, value=text)
    c.font = Font(name=FONT_NAME, size=11, bold=True, color=COLOR_HEADER)
    return row + 1


def _set_text(ws, row: int, text: str):
    c = ws.cell(row=row, column=1, value=text)
    c.font = Font(name=FONT_NAME, size=10)


def _set_cell(ws, row: int, col_start: int, col_end: int, text: str,
              bold: bool = False, header: bool = False, center: bool = False):
    """表のセルを書く。col_start〜col_end が複数列なら結合し、罫線を付ける。"""
    if col_end > col_start:
        ws.merge_cells(start_row=row, start_column=col_start, end_row=row, end_column=col_end)
    c = ws.cell(row=row, column=col_start, value=text)
    c.font = Font(name=FONT_NAME, size=10, bold=bold)
    c.alignment = Alignment(horizontal="center" if center else "left", vertical="center", wrap_text=True)
    if header:
        c.fill = HEADER_FILL
    for col in range(col_start, col_end + 1):
        ws.cell(row=row, column=col).border = BORDER

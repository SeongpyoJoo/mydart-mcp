"""공시 원문 구조 읽기(document.py) — 목차, 장·절·주석 찾기, 글과 표 나누기, 원문 캐시.

XML 조각은 실제 사업보고서에서 본 모양을 줄여 옮겼다(삼성전자·컴투스 2019~2025).
"""

from __future__ import annotations

import os

import pytest

from mydart_mcp import dart, document, server

RCEPT = "20260310002820"

# 태그가 있는 최근 보고서: 절이 LIBRARY 안에 들어가 있고, 주석은 TABLE-GROUP 으로 묶였다.
TAGGED = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><DOCUMENT-NAME ACODE="11011">사업보고서</DOCUMENT-NAME><BODY>
<SECTION-1><TITLE ATOC="Y">II. 사업의 내용</TITLE>
<SECTION-2><TITLE>4. 매출 및 수주상황</TITLE>
<P><SPAN USERMARK="F-14 B">가. 매출실적</SPAN>2025년 매출은 333조원입니다.</P>
<TABLE BORDER="0"><TBODY><TR><TD>(단위 : 억원)</TD></TR></TBODY></TABLE>
<TABLE BORDER="1"><THEAD><TR><TH>부 문</TH><TH>품 목</TH><TH>제57기</TH></TR></THEAD>
<TBODY>
<TR><TD ROWSPAN="2">DX 부문</TD><TD>TV</TD><TD>1,879,673</TD></TR>
<TR><TD>스마트폰</TD><TD>1,264,744</TD></TR>
<TR><TD COLSPAN="2">합계</TD><TD>3,144,417</TD></TR>
</TBODY></TABLE>
<P>※ 내부거래 포함&cr;(1) 다음 줄</P>
</SECTION-2>
</SECTION-1>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>1. 요약재무정보</TITLE><P>요약</P></SECTION-2>
<LIBRARY>
<SECTION-2><TITLE>2. 연결재무제표</TITLE><P>재무상태표</P></SECTION-2>
</LIBRARY>
<LIBRARY>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<TABLE-GROUP ACLASS="{XBRL}NT_C_D810000"><TITLE>1. 일반적 사항 (연결)</TITLE>
<P>회사는 1969년 설립되었습니다.</P></TABLE-GROUP>
<TABLE-GROUP ACLASS="{XBRL}NT_C_D826380"><TITLE>8. 재고자산 (연결)</TITLE>
<TABLE BORDER="0"><TBODY><TR><TE COLSPAN="2">재고자산 세부내역</TE></TR>
<TR><TE>당기</TE><TE>(단위 : 백만원)</TE></TR></TBODY></TABLE>
<TABLE BORDER="1"><THEAD><TR><TH></TH><TH>평가전금액</TH></TR></THEAD>
<TBODY><TR><TE>제품</TE><TE ACODE="ifrs-full_Inventories" ADECIMAL="-6">13,982,644</TE></TR></TBODY></TABLE>
<TABLE BORDER="0"><TBODY><TR><TD></TD></TR></TBODY></TABLE>
<TABLE BORDER="0"><TBODY><TR><TE>재고자산의 원가에 대한 기술</TE></TR>
<TR><TE ACODE="ifrs-full_DescriptionOfInventories">당기 중 비용으로 인식한 재고자산의 금액은 199,140,734백만원입니다. 평가손실이 포함되어 있습니다.</TE></TR></TBODY></TABLE>
</TABLE-GROUP>
<TABLE-GROUP ACLASS="{XBRL}NT_C_D827580"><TITLE>16. 우발채무와 약정사항 (연결)</TITLE>
<TABLE BORDER="1"><THEAD><TR><TH>법적소송우발부채</TH><TH></TH></TR></THEAD>
<TBODY><TR><TE>의무의 성격에 대한 기술</TE><TE ACODE="ifrs-full_DescriptionOfNatureOfObligation">보고기간종료일 현재 연결회사는 다수의 소송이 진행 중에 있습니다.</TE></TR></TBODY></TABLE>
</TABLE-GROUP>
<TABLE-GROUP ACLASS="{XBRL}NT_C_U800100"><TITLE>20. 이연법인세 (연결)</TITLE><P>이연</P></TABLE-GROUP>
<TABLE-GROUP ACLASS="{XBRL}NT_C_D835110"><TITLE>29. 법인세비용 (연결)</TITLE><P>법인세비용 내역</P></TABLE-GROUP>
<TABLE-GROUP ACLASS="{XBRL}NT_C_D871100"><TITLE>30. 영업부문 (연결)</TITLE><P>부문</P></TABLE-GROUP>
</SECTION-2>
</LIBRARY>
<SECTION-2><TITLE>5. 재무제표 주석</TITLE>
<TABLE-GROUP ACLASS="{XBRL}NT_S_D826385"><TITLE>7. 재고자산</TITLE><P>별도 재고</P></TABLE-GROUP>
</SECTION-2>
</SECTION-1>
</BODY></DOCUMENT>"""

AUDIT = """<DOCUMENT><DOCUMENT-NAME>감사보고서</DOCUMENT-NAME><BODY>
<SECTION-1><TITLE>독립된 감사인의 감사보고서</TITLE><P>의견</P></SECTION-1>
</BODY></DOCUMENT>"""

# 태그가 없는 예전 보고서: 주석 제목이 문단이고 본문이 붙어 오거나 번호와 갈라져 온다.
UNTAGGED = """<DOCUMENT><DOCUMENT-NAME>사업보고서</DOCUMENT-NAME><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>1. 일반적 사항:</P><P>회사는 1998년 설립되었습니다.</P>
<P>2. 중요한 회계정책</P><P>2.1 작성기준</P>
<P>3. 재고자산(1) 당기말 현재 재고자산 내역은 다음과 같습니다.</P>
<TABLE BORDER="1"><TR><TH>구분</TH><TH>금액</TH></TR><TR><TD>제품</TD><TD>100</TD></TR></TABLE>
<P>5. 차입금</P><P>차입금 내역</P>
<P>6.
<SPAN>우</SPAN>
<SPAN>발</SPAN>
<SPAN>부</SPAN>
<SPAN>채와 약정사항 &cr;(1) 보증 내역입니다.</SPAN></P>
<P>3. 이건 목록이다</P>
</SECTION-2>
</SECTION-1>
</BODY></DOCUMENT>"""


def _doc(*xmls: str) -> document.Document:
    files = {f"{RCEPT}{'' if i == 0 else f'_0076{i - 1}'}.xml": x.encode("utf-8") for i, x in enumerate(xmls)}
    return document.Document.from_files(RCEPT, files)


@pytest.fixture
def tagged() -> document.Document:
    return _doc(TAGGED, AUDIT)


@pytest.fixture
def untagged() -> document.Document:
    return _doc(UNTAGGED)


# --- 목차 -------------------------------------------------------------------


def test_section_ids_keep_counting_through_library_wrappers(tagged):
    ids = {s.title: s.id for s in tagged.sections}
    assert ids["II. 사업의 내용"] == "1"
    assert ids["4. 매출 및 수주상황"] == "1.1"
    # LIBRARY 로 감싸도 번호가 처음부터 다시 시작하지 않는다
    assert [ids[t] for t in ("1. 요약재무정보", "2. 연결재무제표", "3. 연결재무제표 주석", "5. 재무제표 주석")] == [
        "2.1", "2.2", "2.3", "2.4",
    ]
    # 첨부 감사보고서는 문서 번호가 앞에 붙는다
    assert ids["독립된 감사인의 감사보고서"] == "1:1"
    assert tagged.names == ["사업보고서", "감사보고서"]


def test_toc_lists_notes_only_under_notes_sections(tagged):
    toc = {e["title"]: e for e in tagged.toc()}
    notes = toc["3. 연결재무제표 주석"]["notes"]
    assert notes[1] == {"no": 8, "title": "8. 재고자산 (연결)", "code": "NT_C_D826380"}
    assert toc["3. 연결재무제표 주석"]["notes_estimated"] is False
    # 주석을 품은 상위 장은 주석 절이 아니다
    assert "notes" not in toc["III. 재무에 관한 사항"]
    assert toc["4. 매출 및 수주상황"]["tables"] == 2


# --- 장·절 찾기 ---------------------------------------------------------------


def test_find_section_by_id_title_and_partial(tagged):
    assert tagged.find_section("1.1").title == "4. 매출 및 수주상황"
    assert tagged.find_section("매출 및 수주상황").id == "1.1"
    assert tagged.find_section("사업의 내용").id == "1"
    # "재무제표 주석"은 별도 주석과 정확히 같다 — 연결재무제표 주석과 헷갈리지 않는다
    assert tagged.find_section("재무제표 주석").id == "2.4"
    assert tagged.find_section("연결재무제표 주석").id == "2.3"


def test_find_section_reports_ambiguity_and_absence(tagged):
    with pytest.raises(dart.DartError, match="여러 개"):
        tagged.find_section("재무")
    with pytest.raises(dart.DartError, match="없습니다"):
        tagged.find_section("존재하지 않는 절")


# --- 주석 찾기 ---------------------------------------------------------------


def test_find_note_by_number_title_and_code(tagged):
    sec = tagged.default_notes_section()
    assert sec.title == "3. 연결재무제표 주석"
    assert document.find_note(sec, "8").code == "NT_C_D826380"
    assert document.find_note(sec, "재고자산").no == 8
    assert document.find_note(sec, "D826380").no == 8
    assert document.find_note(sec, "NT_C_D826380").no == 8


def test_find_note_uses_standard_codes_when_titles_differ(tagged):
    sec = tagged.default_notes_section()
    # 제목이 둘 걸리면(이연법인세·법인세비용) 표준 코드로 고른다
    assert document.find_note(sec, "법인세").title == "29. 법인세비용 (연결)"
    # 제목에 없으면 코드로 찾는다("부문" → 영업부문 D871100)
    assert document.find_note(sec, "부문").no == 30
    # 마지막으로 앞 두 글자(우발부채 → 우발채무와 약정사항)
    assert document.find_note(sec, "우발부채").no == 16


def test_separate_notes_use_their_own_codes(tagged):
    sec = tagged.find_section("재무제표 주석")
    # 별도 코드는 끝자리가 5다(D826385). 연결 코드로 찾아도 같은 주석이다.
    assert document.find_note(sec, "D826380").title == "7. 재고자산"


def test_find_note_errors_list_candidates(tagged):
    sec = tagged.default_notes_section()
    with pytest.raises(dart.DartError, match="8. 재고자산"):
        document.find_note(sec, "무형자산")


# --- 글과 표 ------------------------------------------------------------------


def test_section_blocks_split_text_and_tables(tagged):
    blocks = document.to_blocks(tagged.find_section("매출 및 수주상황").node)
    kinds = [b["type"] for b in blocks]
    assert kinds == ["heading", "text", "table", "text"]
    # 굵은 소제목 뒤에서 줄을 바꾼다
    assert blocks[1]["text"] == "가. 매출실적\n2025년 매출은 333조원입니다."
    # &cr; 는 줄바꿈이다
    assert blocks[3]["text"] == "※ 내부거래 포함\n(1) 다음 줄"


def test_table_unit_header_and_merged_cells(tagged):
    table = document.to_blocks(tagged.find_section("매출 및 수주상황").node)[2]
    assert table["unit"] == "억원"
    assert table["header_rows"] == 1
    assert table["rows"] == [
        ["부 문", "품 목", "제57기"],
        ["DX 부문", "TV", "1,879,673"],
        ["DX 부문", "스마트폰", "1,264,744"],  # rowspan 을 아래 행에도 채운다
        ["합계", "", "3,144,417"],  # 본문 행의 colspan 은 첫 칸에만
    ]


def test_note_blocks_caption_unit_and_text_inside_tables(tagged):
    sec = tagged.default_notes_section()
    blocks = document.note_blocks(sec, document.find_note(sec, "재고자산"))
    assert blocks[0] == {"type": "heading", "text": "8. 재고자산 (연결)", "code": "NT_C_D826380"}
    table = blocks[1]
    assert table["type"] == "table"
    assert table["caption"] == "재고자산 세부내역 / 당기"
    assert table["unit"] == "백만원"
    assert table["rows"][1] == ["제품", "13,982,644"]
    # 테두리 없는 표에 든 설명은 글이다
    assert blocks[2]["type"] == "text"
    assert blocks[2]["text"].startswith("재고자산의 원가에 대한 기술\n당기 중 비용으로")


def test_two_column_text_table_becomes_labeled_text(tagged):
    sec = tagged.default_notes_section()
    blocks = document.note_blocks(sec, document.find_note(sec, "16"))
    assert blocks[1] == {
        "type": "text",
        "text": "보고기간종료일 현재 연결회사는 다수의 소송이 진행 중에 있습니다.",
        "label": "법적소송우발부채 - 의무의 성격에 대한 기술",
    }


# 서식형 공시: 장·절이 없고 CSS가 들어 있으며, 머리 행에 가로 병합이 있다.
FORM = """<html><head><title>티에스아이/단일판매ㆍ공급계약체결/(2026.12.15)</title><style>.xforms * { font-family: 돋움체;}</style></head><body>
<P>티에스아이/단일판매ㆍ공급계약체결</P>
<TABLE BORDER="0"><TR><TD>(기준일 :</TD><TD>2026년 06월 30일</TD><TD>)</TD><TD>(단위 : 원, 주)</TD></TR></TABLE>
<TABLE BORDER="1">
<TR><TH ROWSPAN="2">구분</TH><TH COLSPAN="2">조기상환 청구기간</TH></TR>
<TR><TH>FROM</TH><TH>TO</TH></TR>
<TR><TD>1차</TD><TD>2028-11-08</TD><TD>2028-11-23</TD></TR>
<TR><TD COLSPAN="2">1. 사채의 종류</TD><TD>무보증 사모 전환사채</TD></TR>
<TR><TD COLSPAN="2">2. 대금지급 조건</TD><TD><span>1. 계약금 10% <br xmlns:java="x"> <br>2. 잔금 90%</span></TD></TR>
</TABLE></body></html>"""


def test_form_without_sections_becomes_one_section():
    doc = _doc(FORM)
    assert [(s.id, s.level) for s in doc.sections] == [("1", 1)]
    # DOCUMENT-NAME이 없으면 HTML 제목을 문서 이름으로 쓴다
    assert doc.names == ["티에스아이/단일판매ㆍ공급계약체결/(2026.12.15)"]
    assert doc.sections[0].title == doc.names[0]
    blocks = document.to_blocks(doc.sections[0].node)
    # CSS는 내용이 아니다
    assert all(".xforms" not in b.get("text", "") for b in blocks)
    table = next(b for b in blocks if b["type"] == "table")
    # 한 구절이 칸으로 나뉜 표 제목은 붙인다
    assert table["caption"] == "(기준일 : 2026년 06월 30일)"
    assert table["unit"] == "원, 주"
    assert table["header_rows"] == 2
    assert table["rows"] == [
        ["구분", "조기상환 청구기간", "조기상환 청구기간"],  # 머리 행의 가로 병합은 채운다
        ["구분", "FROM", "TO"],
        ["1차", "2028-11-08", "2028-11-23"],
        ["1. 사채의 종류", "", "무보증 사모 전환사채"],
        ["2. 대금지급 조건", "", "1. 계약금 10%\n2. 잔금 90%"],  # 칸 안의 줄바꿈은 살린다
    ]


# 표를 감싼 배치용 표(테두리 없음) 안에 설명 문장과 진짜 표가 들어 있다.
NESTED = """<DOCUMENT><DOCUMENT-NAME>분기보고서</DOCUMENT-NAME><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>10. 재고자산</P>
<TABLE BORDER="0"><TR><TD>
<P>(1) 재고자산의 내역은 다음과 같습니다.</P>
<TABLE BORDER="0"><TR><TD>(단위: 천원)</TD></TR></TABLE>
<TABLE BORDER="1">
<TR><TH>구분</TH><TH>당분기말</TH><TH>전기말</TH></TR>
<TR><TD>상품</TD><TD>1,000</TD><TD>900</TD></TR>
</TABLE>
</TD></TR></TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def test_layout_table_keeps_inner_table():
    doc = _doc(NESTED)
    blocks = document.to_blocks(doc.find_section("연결재무제표 주석").node)
    assert [b["type"] for b in blocks] == ["heading", "text", "table"]
    assert blocks[1]["text"] == "10. 재고자산\n(1) 재고자산의 내역은 다음과 같습니다."
    assert blocks[2]["unit"] == "천원"
    assert blocks[2]["rows"] == [["구분", "당분기말", "전기말"], ["상품", "1,000", "900"]]


def test_grid_ignores_rows_of_inner_tables():
    doc = _doc(NESTED)
    outer = doc.find_section("연결재무제표 주석").node.find_all("table")[0]
    rows, _, _ = document._grid(outer)
    assert len(rows) == 1  # 바깥 표 자신의 행만


# --- 태그 없는 예전 보고서 ------------------------------------------------------


def test_untagged_notes_are_estimated_from_numbered_paragraphs(untagged):
    sec = untagged.default_notes_section()
    notes = sec.notes()
    assert all(n.estimated and n.code is None for n in notes)
    # 4번이 빠져도(제목 없음) 짧은 제목이면 받는다. 6번 뒤의 "3. …"은 목록이라 무시한다.
    assert [n.title for n in notes] == [
        "1. 일반적 사항",
        "2. 중요한 회계정책",
        "3. 재고자산",
        "5. 차입금",
        "6. 우발부채와 약정사항",  # 글자마다 SPAN 으로 감싼 제목이 갈리지 않는다
    ]
    toc = {e["title"]: e for e in untagged.toc()}
    assert toc["3. 연결재무제표 주석"]["notes_estimated"] is True


def test_untagged_note_blocks_split_glued_title(untagged):
    sec = untagged.default_notes_section()
    blocks = document.note_blocks(sec, document.find_note(sec, "재고자산"))
    assert blocks[0] == {"type": "heading", "text": "3. 재고자산", "estimated": True}
    assert blocks[1] == {"type": "text", "text": "(1) 당기말 현재 재고자산 내역은 다음과 같습니다."}
    assert blocks[2]["type"] == "table"


# --- 나눠 돌려주기 ------------------------------------------------------------


def test_page_splits_large_tables_and_repeats_header():
    rows = [["구분", "금액"]] + [[f"항목{i}", f"{i:,}"] for i in range(400)]
    blocks = [{"type": "heading", "text": "큰 표"}, {"type": "table", "header_rows": 1, "rows": rows}]
    first = document.page(blocks, 2000, 0)
    assert first["total_blocks"] > 3
    assert first["next_block_offset"] is not None
    pieces = [b for b in document.split_large(blocks, 2000) if b["type"] == "table"]
    assert all(p["rows"][0] == ["구분", "금액"] for p in pieces)
    assert sum(len(p["rows"]) - 1 for p in pieces) == 400
    assert pieces[0]["part"] == f"1/{len(pieces)}"
    last = document.page(blocks, 2000, first["total_blocks"] - 1)
    assert last["next_block_offset"] is None


def test_decode_handles_old_cp949_documents():
    xml = "<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE></SECTION-1></BODY></DOCUMENT>"
    doc = document.Document.from_files(RCEPT, {f"/{RCEPT}.xml": xml.encode("cp949")})
    assert doc.sections[0].title == "III. 재무에 관한 사항"


# --- 원문 캐시 ---------------------------------------------------------------


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("MYDART_CACHE_DIR", str(tmp_path))
    document._parsed.clear()
    yield tmp_path
    document._parsed.clear()


def test_load_files_downloads_once_and_reuses_disk(cache, monkeypatch):
    calls = []

    def fake_get_zip(path, **params):
        calls.append(params["rcept_no"])
        # 오래된 공시는 ZIP 안 이름이 / 로 시작한다 — 캐시 폴더 밖에 쓰면 안 된다
        return {f"/{RCEPT}.xml": TAGGED.encode("utf-8")}

    monkeypatch.setattr(dart, "get_zip", fake_get_zip)
    first = document.load_files(RCEPT)
    second = document.load_files(RCEPT)
    assert calls == [RCEPT]
    assert list(first.values()) == list(second.values()) == [TAGGED.encode("utf-8")]
    # 디스크에는 이름만 남는다(앞의 / 는 버린다)
    assert list(second) == [f"{RCEPT}.xml"]
    assert [p.name for p in (cache / "documents" / RCEPT).iterdir()] == [f"{RCEPT}.xml"]


def test_load_rejects_bad_receipt_numbers(cache):
    for bad in ("../../etc", "2026031000282", "abcdefghijklmn", ""):
        with pytest.raises(dart.DartError, match="14자리"):
            document.load_files(bad)


def test_prune_removes_oldest_documents_over_limit(cache, monkeypatch):
    root = cache / "documents"
    for i, rcept in enumerate(("20200101000001", "20200101000002", "20200101000003")):
        folder = root / rcept
        folder.mkdir(parents=True)
        (folder / "a.xml").write_bytes(b"x" * 100)
        os.utime(folder, (1000 + i, 1000 + i))
    monkeypatch.setattr(document, "CACHE_LIMIT_BYTES", 250)
    document._prune(root)
    assert sorted(p.name for p in root.iterdir()) == ["20200101000002", "20200101000003"]


# --- 서버 도구 ---------------------------------------------------------------


@pytest.fixture
def served(cache, monkeypatch):
    monkeypatch.setattr(dart, "get_zip", lambda path, **p: {f"{RCEPT}.xml": TAGGED.encode("utf-8")})


def test_toc_tool(served):
    result = server.get_disclosure_toc(RCEPT)
    assert result["documents"] == ["사업보고서"]
    assert any(e.get("notes") for e in result["sections"])


def test_read_section_tool_with_note_only_defaults_to_consolidated_notes(served):
    result = server.read_disclosure_section(RCEPT, note="재고자산")
    assert result["section"] == {"id": "2.3", "title": "3. 연결재무제표 주석"}
    assert result["note"] == {"no": 8, "title": "8. 재고자산 (연결)", "code": "NT_C_D826380"}
    assert result["blocks"][1]["unit"] == "백만원"


def test_read_section_tool_requires_a_target(served):
    with pytest.raises(dart.DartError, match="section이나 note"):
        server.read_disclosure_section(RCEPT)


def test_disclosure_document_can_read_one_section(served):
    result = server.get_disclosure_document(RCEPT, section="매출 및 수주상황")
    assert result["section"]["id"] == "1.1"
    assert result["text"].startswith("4. 매출 및 수주상황\n가. 매출실적")
    assert "재고자산" not in result["text"]
    whole = server.get_disclosure_document(RCEPT)
    assert "재고자산" in whole["text"] and whole["total_chars"] > result["total_chars"]


@pytest.mark.parametrize(
    "rest, title",
    [
        ("보고기간 후 사건회사는 2024년 11월 15일 이사회", "보고기간 후 사건"),
        ("보고기간후사건연결회사는 2026년 1월 7일", "보고기간후사건"),
        ("보고기간 후 사건연결실체는 메타버스", "보고기간 후 사건"),
        ("자본금당사의 정관에 의하면", "자본금"),
        ("당기손익-공정가치 측정 금융자산(1) 당기말 및 전기말", "당기손익-공정가치 측정 금융자산"),
        ("종속기업, 관계기업 및 공동기업 투자", "종속기업, 관계기업 및 공동기업 투자"),
        ("재고자산", "재고자산"),
    ],
)
def test_note_title_cuts_off_glued_body_text(rest, title):
    # 태그 없는 주석에서 제목 뒤에 본문이 공백 없이 붙어 있는 경우
    assert document._note_title(rest) == title

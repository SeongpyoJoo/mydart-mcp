"""공시 원문(OpenDART document.xml)을 구조째 읽는다 — 캐시, 목차, 장·절·주석, 글과 표.

원문은 ZIP 하나로만 온다. 사업보고서는 XML이 10MB 가까이 되고 받는 데 50초쯤 걸린다
(변환은 0.1초). 그래서 접수번호별로 디스크에 저장해 두고 다시 쓴다. 정정공시는 접수번호가
새로 붙으므로, 한 접수번호의 원문은 바뀌지 않는다.

원문 XML의 구조
- 장·절·소절은 SECTION-1/2/3 이고 첫 자식 TITLE 이 제목이다. 2019년 보고서에도 있다.
- 주석은 2023~2025 사업연도 무렵부터(회사마다 다르다) 주석 하나가 TABLE-GROUP 하나로
  묶이고 ACLASS="{XBRL}NT_C_D826380" 같은 분류 코드와 TITLE 이 붙는다. 코드는 회사가
  달라도 같은 주석이면 같다(재고자산 D826380). NT_C 는 연결, NT_S 는 별도이고 별도 코드는
  끝자리가 5다(D826385). 그 전 보고서는 "8. 재고자산 :" 같은 문단만 있어 위치를 추정한다.
- 글은 표 밖의 P 문단으로 들어 있다. 다만 주석은 글까지 표 안에 넣는다 — 테두리 없는
  표(BORDER="0")는 표 제목·단위·설명 글, 테두리 있는 표는 진짜 표인 경우가 대부분이다.
- 2025 사업연도 보고서는 값이 든 칸에 ACODE(XBRL 항목)·ADECIMAL(숫자)이 붙어 있다.
  ACODE 만 있고 ADECIMAL 이 없으면 글이나 날짜다.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from . import dart

# --- 원문 캐시 ---------------------------------------------------------------

_RCEPT_RE = re.compile(r"^\d{14}$")
# 사업보고서 하나가 10MB 안팎이다. 디스크를 무한정 쓰지 않게 이만큼을 넘으면 오래된 것부터 지운다.
CACHE_LIMIT_BYTES = 500 * 1024 * 1024
_MEMORY_DOCS = 3  # 파싱해 둔 문서를 프로세스 안에 몇 개까지 들고 있을지

_lock = threading.Lock()
_parsed: OrderedDict[str, "Document"] = OrderedDict()


def _check_rcept_no(rcept_no: str) -> str:
    value = (rcept_no or "").strip()
    if not _RCEPT_RE.match(value):
        raise dart.DartError(f"접수번호는 14자리 숫자입니다: {rcept_no!r}")
    return value


def _doc_cache_dir(rcept_no: str) -> Path:
    return dart.cache_dir() / "documents" / rcept_no


def load_files(rcept_no: str) -> dict[str, bytes]:
    """원문 ZIP의 파일들을 돌려준다. 디스크에 있으면 받지 않는다."""
    rcept_no = _check_rcept_no(rcept_no)
    folder = _doc_cache_dir(rcept_no)
    cached = sorted(folder.glob("*.xml")) if folder.is_dir() else []
    if cached:
        try:
            folder.touch()  # 최근에 쓴 문서로 표시해 정리 대상에서 뒤로 민다
        except OSError:
            pass
        return {p.name: p.read_bytes() for p in cached}

    files = dart.get_zip("document.xml", rcept_no=rcept_no)
    try:
        _store(folder, files)
    except OSError:
        pass  # 캐시는 보조 수단이다. 못 써도 조회는 된다.
    return files


def _store(folder: Path, files: dict[str, bytes]) -> None:
    tmp = folder.with_name(folder.name + f".tmp{time.time_ns()}")
    tmp.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        # 오래된 공시는 ZIP 안 이름이 "/2016….xml" 처럼 / 로 시작한다. 이름만 쓴다.
        (tmp / Path(name).name).write_bytes(content)
    if folder.exists():
        for p in tmp.iterdir():
            p.unlink()
        tmp.rmdir()
        return
    tmp.rename(folder)
    _prune(folder.parent)


def _prune(root: Path, limit: int | None = None) -> None:
    """root 아래 접수번호 폴더들의 합계가 limit(기본 CACHE_LIMIT_BYTES)를 넘으면 가장 오래 안 쓴 폴더부터 지운다."""
    limit = CACHE_LIMIT_BYTES if limit is None else limit
    docs = [d for d in root.iterdir() if d.is_dir() and _RCEPT_RE.match(d.name)]
    sizes = {d: sum(p.stat().st_size for p in d.iterdir()) for d in docs}
    total = sum(sizes.values())
    for d in sorted(docs, key=lambda d: d.stat().st_mtime):
        if total <= limit:
            break
        for p in d.iterdir():
            p.unlink()
        d.rmdir()
        total -= sizes[d]


def decode(content: bytes) -> str:
    """원문 인코딩은 UTF-8이지만 2021년 이전 공시는 EUC-KR(cp949)인 경우가 많다."""
    for encoding in ("utf-8", "cp949", "euc-kr"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", "replace")


def load(rcept_no: str) -> "Document":
    """원문을 파싱한 Document. 같은 프로세스에서 다시 부르면 파싱도 건너뛴다."""
    rcept_no = _check_rcept_no(rcept_no)
    with _lock:
        if rcept_no in _parsed:
            _parsed.move_to_end(rcept_no)
            return _parsed[rcept_no]
    doc = Document.from_files(rcept_no, load_files(rcept_no))
    with _lock:
        _parsed[rcept_no] = doc
        while len(_parsed) > _MEMORY_DOCS:
            _parsed.popitem(last=False)
    return doc


# --- XML 트리 ---------------------------------------------------------------

_VOID = {"br", "img", "col", "pgbrk", "hr"}
# 거래소 공시 서식에는 CSS가 <style> 로 들어 있다. 내용이 아니라서 버린다.
_SKIP = {"style", "script"}


@dataclass(eq=False)  # 같은 객체인지로 비교한다. 값 비교는 트리 전체를 훑는다.
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list["Node | str"] = field(default_factory=list)

    def find_all(self, tag: str, stop_at: str | None = None) -> list["Node"]:
        """tag인 자손을 모두 찾는다. stop_at 태그 안으로는 들어가지 않는다(중첩 표 제외용)."""
        found: list[Node] = []
        stack: list[Node | str] = list(reversed(self.children))
        while stack:
            item = stack.pop()
            if isinstance(item, Node):
                if item.tag == tag:
                    found.append(item)
                if stop_at is not None and item.tag == stop_at:
                    continue
                stack.extend(reversed(item.children))
        return found

    def first(self, tag: str) -> "Node | None":
        for child in self.children:
            if isinstance(child, Node) and child.tag == tag:
                return child
        return None


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.stack = [self.root]
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP:
            self.skipping += 1
            return
        node = Node(tag, {k.upper(): (v or "") for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(Node(tag, {k.upper(): (v or "") for k, v in attrs}))

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self.skipping = max(0, self.skipping - 1)
            return
        if any(n.tag == tag for n in self.stack[1:]):
            while self.stack[-1].tag != tag:
                self.stack.pop()
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        # 원문 소스의 줄바꿈은 서식일 뿐이다(진짜 줄바꿈은 &cr;). 태그 사이에 줄바꿈만 있으면
        # 버리고 — 버리지 않으면 글자마다 SPAN 으로 감싼 제목이 "우 발 부 채"로 갈린다 —
        # 글자와 섞여 있으면 공백으로 바꾼다.
        if self.skipping or not data or (not data.strip() and "\n" in data):
            return
        self.stack[-1].children.append(data.replace("\r", "").replace("\n", " "))


_CR = "\u2028"  # &cr; 자리를 파싱하는 동안 잡아 두는 표시


def parse(text: str) -> Node:
    # &cr; 는 DART가 쓰는 줄바꿈 표시다. HTML 엔티티가 아니라 파서가 그대로 남긴다.
    builder = _TreeBuilder()
    builder.feed(text.replace("&cr;", _CR))
    builder.close()
    return builder.root


_BLOCK_TAGS = {"p", "tr", "title", "br", "table", "section-1", "section-2", "section-3", "table-group"}
_CELL_TAGS = {"td", "th", "te", "tu"}


def text_of(node: Node | str) -> str:
    """노드 안의 글자. 문단·행은 줄바꿈, 칸은 공백으로 나눈다."""
    parts: list[str] = []

    # SPAN 은 글자 모양만 바꾸는 인라인 태그라 앞뒤에 아무것도 넣지 않는다. 제목을 글자마다
    # 따로 SPAN 으로 감싼 공시가 있어(컴투스 2020 "우|발|부|채"), 넣으면 단어가 쪼개진다.
    def walk(item: Node | str) -> None:
        if isinstance(item, str):
            parts.append(item)
            return
        if item.tag in _BLOCK_TAGS:
            parts.append("\n")
        elif item.tag in _CELL_TAGS:
            parts.append(" ")
        children = item.children
        for k, child in enumerate(children):
            walk(child)
            if isinstance(child, Node) and _is_bold_span(child):
                # 굵은 글씨가 끝나는 곳에서만 줄을 바꾼다("가. 매출실적" | 본문).
                nxt = next((c for c in children[k + 1 :] if not (isinstance(c, str) and not c.strip())), None)
                if not (isinstance(nxt, Node) and _is_bold_span(nxt)):
                    parts.append("\n")
        if item.tag in _BLOCK_TAGS:
            parts.append("\n")

    walk(node)
    joined = "".join(parts).replace(_CR, "\n")
    lines = (re.sub(r"[ \t\r\f\v\u00a0]+", " ", line).strip() for line in joined.split("\n"))
    return "\n".join(line for line in lines if line)


def _is_bold_span(node: Node) -> bool:
    # 문단 첫머리의 굵은 글씨(USERMARK="F-14 B")는 "가. 매출실적" 같은 소제목이다.
    return node.tag == "span" and "B" in node.attrs.get("USERMARK", "").split()


def _inline(node: Node | str) -> str:
    return re.sub(r"\s+", " ", text_of(node)).strip()


# --- 목차 -------------------------------------------------------------------


@dataclass
class Note:
    no: int | None
    title: str
    code: str | None  # NT_C_D826380 (태그가 없는 보고서면 None)
    estimated: bool  # 태그 없이 문단 번호로 위치를 추정했으면 True
    node: Node | None = None  # 태그가 있으면 그 TABLE-GROUP
    block_range: tuple[int, int] | None = None  # 추정했으면 절 블록의 범위


@dataclass
class Section:
    id: str
    level: int
    title: str
    node: Node
    doc_name: str
    children: list["Section"] = field(default_factory=list)
    _notes: list[Note] | None = None

    @property
    def is_notes(self) -> bool:
        """주석 절인가. 상위 장("III. 재무에 관한 사항")은 주석을 품고 있어도 아니다."""
        if _norm(self.title).endswith("주석"):
            return True
        inner = {id(g) for child in self.children for g in _tagged_note_groups(child.node)}
        return any(id(g) not in inner for g in _tagged_note_groups(self.node))

    def notes(self) -> list[Note]:
        if self._notes is None:
            self._notes = _find_notes(self) if self.is_notes else []
        return self._notes


@dataclass
class Document:
    rcept_no: str
    names: list[str]  # ZIP 안 문서 이름(사업보고서, 감사보고서, 연결감사보고서 …)
    roots: list[Node]
    sections: list[Section]  # 모든 문서의 장·절을 평평하게

    @classmethod
    def from_files(cls, rcept_no: str, files: dict[str, bytes]) -> "Document":
        # 본문이 이름이 가장 짧다(20260310002820.xml, 그 다음 _00760, _00761 …)
        ordered = sorted(files, key=lambda n: (len(Path(n).name), Path(n).name))
        names, roots, sections = [], [], []
        for index, name in enumerate(ordered):
            root = parse(decode(files[name]))
            doc_name = _doc_name(root) or Path(name).stem
            names.append(doc_name)
            roots.append(root)
            prefix = "" if index == 0 else f"{index}:"
            sections.extend(_collect_sections(root, prefix, doc_name))
        return cls(rcept_no, names, roots, sections)

    def full_text(self) -> str:
        return "\n\n".join(text_of(root) for root in self.roots)

    def toc(self) -> list[dict[str, Any]]:
        out = []
        for sec in self.sections:
            body = text_of(sec.node)
            entry: dict[str, Any] = {
                "id": sec.id,
                "level": sec.level,
                "title": sec.title,
                "chars": len(body),
                "tables": len(sec.node.find_all("table")),
            }
            if sec.id.count(":") and sec.level == 1:
                entry["document"] = sec.doc_name
            notes = sec.notes()
            if notes:
                entry["notes"] = [
                    {k: v for k, v in (("no", n.no), ("title", n.title), ("code", n.code)) if v is not None}
                    for n in notes
                ]
                entry["notes_estimated"] = notes[0].estimated
            out.append(entry)
        return out

    def find_section(self, query: str) -> Section:
        q = (query or "").strip()
        if not q:
            raise dart.DartError("section이 비어 있습니다.")
        for sec in self.sections:
            if sec.id == q:
                return sec
        nq = _norm(q)
        exact = [s for s in self.sections if _norm(s.title) == nq]
        if len(exact) == 1:
            return exact[0]
        if exact:
            main = [s for s in exact if ":" not in s.id]  # 본문을 첨부 감사보고서보다 앞세운다
            if len(main) == 1:
                return main[0]
        partial = exact or [s for s in self.sections if nq and nq in _norm(s.title)]
        if len(partial) == 1:
            return partial[0]
        if not partial:
            raise dart.DartError(
                f"'{query}'에 해당하는 장·절이 없습니다. get_disclosure_toc로 목차를 보고 id나 제목을 넣으세요."
            )
        raise dart.DartError(
            f"'{query}'에 해당하는 장·절이 여러 개입니다: "
            + ", ".join(f"{s.title}(id {s.id})" for s in partial[:12])
            + ". id로 지정하세요."
        )

    def default_notes_section(self) -> Section:
        for wanted in ("연결재무제표주석", "재무제표주석"):
            for sec in self.sections:
                if ":" not in sec.id and _norm(sec.title) == wanted:
                    return sec
        raise dart.DartError("이 공시에는 재무제표 주석 절이 없습니다. section을 지정하세요.")


def _doc_name(root: Node) -> str:
    """문서 이름: DOCUMENT-NAME, 없으면(거래소 서식 공시) HTML의 <title>."""
    candidates = root.find_all("document-name")
    for head in root.find_all("head"):
        candidates += head.find_all("title")
    for node in candidates:
        name = _inline(node)
        if name:
            return name
    return ""


def _collect_sections(root: Node, prefix: str, doc_name: str) -> list[Section]:
    flat: list[Section] = []

    # 절이 LIBRARY 같은 다른 태그 안에 들어 있기도 하다. 번호는 감싼 태그와 상관없이
    # 같은 상위 절 안에서 이어서 센다.
    def walk(node: Node, path: list[int], parent: Section | None, counter: list[int]) -> None:
        for child in node.children:
            if not isinstance(child, Node):
                continue
            m = re.fullmatch(r"section-(\d)", child.tag)
            if m:
                counter[0] += 1
                count = counter[0]
                title_node = child.first("title")
                sec = Section(
                    id=prefix + ".".join(map(str, path + [count])),
                    level=int(m.group(1)),
                    title=_inline(title_node) if title_node else "",
                    node=child,
                    doc_name=doc_name,
                )
                flat.append(sec)
                if parent:
                    parent.children.append(sec)
                walk(child, path + [count], sec, [0])
            else:
                walk(child, path, parent, counter)

    walk(root, [], None, [0])
    if not flat:
        # 거래소 공시(단일판매ㆍ공급계약체결 등)는 장·절 태그 없이 서식 하나로 되어 있다.
        # 문서 전체를 장 하나로 잡아야 목차와 장·절 읽기를 똑같이 쓸 수 있다.
        body = root.find_all("body")
        flat.append(Section(id=prefix + "1", level=1, title=doc_name, node=body[0] if body else root, doc_name=doc_name))
    return flat


def _norm(title: str) -> str:
    """제목 비교용: 앞 번호(II. / 3. / 7-1.)·괄호표·공백·'(연결)'을 걷어낸다."""
    t = re.sub(r"^\s*(?:[IVX]+|\d+(?:[-.]\d+)*)\s*[.)]\s*", "", title or "")
    t = re.sub(r"[【】\[\]\s:：]", "", t)
    t = t.replace("(연결)", "").replace("-연결", "")
    return t.lower()


def _tagged_note_groups(node: Node) -> list[Node]:
    return [g for g in node.find_all("table-group") if g.attrs.get("ACLASS", "").startswith("{XBRL}NT_")]


_NOTE_HEAD_RE = re.compile(r"^(\d{1,2})\s*\.\s*(?!\d)(\S.*)$")
# 예전 보고서는 제목 뒤에 본문이 붙어 온다("7. 재고자산(1) 당기말 현재 …"). 이런 데서 제목을 끊는다.
# 제목 뒤에 본문이 붙은 곳을 자른다. "보고기간 후 사건회사는 …"처럼 본문 첫 주어
# ("회사는", "지배회사는", "연결실체는", "당사는")가 공백 없이 붙는 경우도 있다.
_TITLE_CUT_RE = re.compile(
    r"\s*(?:[:：]|\(\d+\)|\d+\.\d|[가-하]\.\s|당기말|당기|보고기간"
    r"|(?:지배|연결|종속)?(?:회사|기업|실체)(?:는|은)\s|당사(?:는|의)\s)"
)


def _note_title(rest: str) -> str:
    # 제목 첫머리의 "당기…"·"보고기간…"은 제목의 일부다. 그 뒤에서 처음 걸리는 곳을 자른다.
    for m in _TITLE_CUT_RE.finditer(rest):
        if m.start() > 0:
            return rest[: m.start()].strip()[:30]
    return rest.strip()[:30]


def _find_notes(sec: Section) -> list[Note]:
    groups = _tagged_note_groups(sec.node)
    if groups:
        notes = []
        for g in groups:
            title_node = g.first("title")
            title = _inline(title_node) if title_node else ""
            m = re.match(r"\s*(\d{1,3})\s*[.)]", title)
            code = g.attrs["ACLASS"][len("{XBRL}"):]
            notes.append(Note(int(m.group(1)) if m else None, title, code, False, node=g))
        return notes

    # 태그가 없는 예전 보고서: 1번부터 차례로 이어지는 "N. 제목" 문단을 주석 머리로 본다.
    # 번호 순서가 가장 강한 단서다. 제목이 빠진 번호도 있어(삼성전자 2019 별도 4·5번),
    # 짧은 제목 줄이면 번호를 두 개까지 건너뛰어도 받는다.
    blocks = to_blocks(sec.node, merge=False)
    heads: list[tuple[int, int, str]] = []  # (블록 위치, 번호, 제목)
    expected = 1
    def lead(block: dict[str, Any]) -> str:
        if block["type"] == "text":
            return block.get("text", "") or ""
        if block["type"] == "table":
            return block.get("caption", "") or ""
        return ""

    for i, block in enumerate(blocks):
        text = lead(block)
        if not text:
            continue
        lines = text.split("\n")
        first = lines[0].strip()
        # 번호와 제목이 갈라져 오기도 한다("11." / "재고자산", "6. 매" / "출채권 …").
        bare = re.match(r"^(\d{1,2})\s*\.\s*(\S{0,2})$", first)
        if bare:
            following = lines[1] if len(lines) > 1 else (lead(blocks[i + 1]).split("\n", 1)[0] if i + 1 < len(blocks) else "")
            first = (first + following.strip()).strip()
        m = _NOTE_HEAD_RE.match(first)
        if not m:
            continue
        no, rest = int(m.group(1)), m.group(2)
        short = len(rest) <= 30 and "다." not in rest
        if no == expected or (expected < no <= expected + 2 and short):
            heads.append((i, no, f"{no}. {_note_title(rest)}"))
            expected = no + 1
    notes = []
    for k, (start, no, title) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(blocks)
        notes.append(Note(no, title, None, True, block_range=(start, end)))
    return notes


# 사용자가 흔히 쓰는 이름 → 주석 분류 코드(연결 기준, 끝자리 0). 제목이 회사마다 달라
# ("부문별 보고" / "영업부문") 제목으로 못 찾을 때 코드로 찾는다. 6개사 2025 보고서에서 확인한 것만 넣었다.
NOTE_ALIASES = {
    "재고자산": "D826380",
    "유형자산": "D822100",
    "무형자산": "D823180",
    "차입금": "D822400",
    "사채": "D822450",
    "매출채권": "D822420",
    "범주별금융상품": "D822430",
    "금융상품": "D822430",
    "관계기업": "D825700",
    "공동기업": "D825700",
    "충당부채": "D827570",
    "우발부채": "D827580",
    "약정": "D827580",
    "법인세": "D835110",
    "주당이익": "D838000",
    "주당순이익": "D838000",
    "부문": "D871100",
    "영업부문": "D871100",
    "특수관계자": "D818000",
    "현금흐름": "D851100",
    "리스": "D832610",
    "일반사항": "D810000",
    "회사의개요": "D810000",
    "회계정책": "D800600",
    "사업결합": "D817000",
    "보고기간후사건": "D815000",
    "공정가치": "D823000",
    "재무위험": "D822380",
}


def _code_key(code: str) -> str:
    """NT_C_D826380 / NT_S_D826385 / D826380 → D82638 (연결·별도를 가리지 않고 비교)."""
    m = re.search(r"([DU]\d{5})\d$", code.upper())
    return m.group(1) if m else code.upper()


def find_note(sec: Section, query: str) -> Note:
    notes = sec.notes()
    if not notes:
        raise dart.DartError(
            f"'{sec.title}'에서 주석을 나눌 수 없습니다. note 없이 section만 넣어 절 전체를 읽으세요."
        )
    q = (query or "").strip()
    if re.fullmatch(r"\d{1,3}", q):
        hit = [n for n in notes if n.no == int(q)]
        if hit:
            return hit[0]
    if re.search(r"[DU]\d{6}$", q.upper()):
        hit = [n for n in notes if n.code and _code_key(n.code) == _code_key(q)]
        if hit:
            return hit[0]
    nq = _norm(q)
    exact = [n for n in notes if _norm(n.title) == nq]
    hit = exact or [n for n in notes if nq and nq in _norm(n.title)]
    if len(hit) == 1:
        return hit[0]
    alias = NOTE_ALIASES.get(nq)
    if alias:
        # 제목이 여럿 걸리면(이연법인세·법인세비용) 표준 코드로 고르고, 하나도 안 걸리면
        # (부문별 보고 ↔ 영업부문) 코드로 찾는다.
        by_code = [n for n in (hit or notes) if n.code and _code_key(n.code) == _code_key(alias)]
        if len(by_code) == 1:
            return by_code[0]
    if not hit and len(nq) >= 3:
        # 마지막 수단: 앞 두 글자(우발부채 → 우발채무와 약정사항). 하나만 걸릴 때만 쓴다.
        loose = [n for n in notes if nq[:2] in _norm(n.title)]
        if len(loose) == 1:
            return loose[0]
    if not hit:
        raise dart.DartError(
            f"'{query}'에 해당하는 주석이 없습니다. 이 절의 주석: "
            + ", ".join(n.title for n in notes[:60])
        )
    raise dart.DartError(
        f"'{query}'에 해당하는 주석이 여러 개입니다: " + ", ".join(n.title for n in hit) + ". 번호로 지정하세요."
    )


def note_blocks(sec: Section, note: Note) -> list[dict[str, Any]]:
    if note.node is not None:
        return to_blocks(note.node)
    start, end = note.block_range or (0, 0)
    blocks = [dict(b) for b in to_blocks(sec.node, merge=False)[start:end]]
    if blocks and blocks[0]["type"] == "text":
        # 첫 블록의 첫 줄이 주석 제목이다. 제목 뒤에 본문이 붙어 왔으면 떼어 낸다.
        first, _, rest = blocks[0]["text"].partition("\n")
        m = _NOTE_HEAD_RE.match(first.strip())
        if m:
            name = _note_title(m.group(2))  # rest 의 앞부분이다
            title = f"{m.group(1)}. {name}"
            glued = m.group(2)[len(name) :].strip(" :：")
        else:
            title, glued = first, ""
        body = "\n".join(x for x in (glued, rest) if x)
        heading = {"type": "heading", "text": title, "estimated": True}
        blocks = [heading] + ([{"type": "text", "text": body}] if body else []) + blocks[1:]
    return merge_text(blocks)


# --- 글·표 블록 ---------------------------------------------------------------

_UNIT_RE = re.compile(r"^\(?\s*단\s*위\s*[:：]\s*([^)]+?)\s*\)?$")
_NUMERIC_RE = re.compile(r"^[\(\-△+]?\s*[\d,]+(?:\.\d+)?\s*\)?\s*%?$")
LONG_TEXT = 40  # 이 글자 수를 넘는 칸은 '글'로 본다


def _is_numeric(text: str) -> bool:
    return bool(_NUMERIC_RE.match(text.replace(" ", "")))


def _grid(table: Node) -> tuple[list[list[str]], list[list[dict[str, str]]], int]:
    """표를 칸 격자로 편다. 병합 칸(rowspan/colspan)은 차지하는 모든 칸에 같은 값을 채운다."""
    rows: list[list[str]] = []
    attrs: list[list[dict[str, str]]] = []
    header_rows = 0
    pending: dict[tuple[int, int], tuple[str, dict[str, str]]] = {}
    in_header = True
    # 안에 든 표(중첩 표)의 행은 이 표의 행이 아니다.
    thead = {id(tr) for h in table.find_all("thead", stop_at="table") for tr in h.find_all("tr", stop_at="table")}
    for r, tr in enumerate(table.find_all("tr", stop_at="table")):
        cells = [c for c in tr.children if isinstance(c, Node) and c.tag in _CELL_TAGS]
        row: list[str] = []
        row_attrs: list[dict[str, str]] = []
        col = 0

        def fill_pending() -> None:
            nonlocal col
            while (r, col) in pending:
                value, a = pending.pop((r, col))
                row.append(value)
                row_attrs.append(a)
                col += 1

        is_header = id(tr) in thead or (bool(cells) and all(c.tag == "th" for c in cells))
        header_row = in_header and is_header
        fill_pending()
        for cell in cells:
            # 칸 안의 줄바꿈(<br>, &cr;, 문단)은 살린다. 원문에서 목록·항목을 줄로 나눈 칸이 많다.
            value = text_of(cell)
            try:
                rowspan = max(1, int(cell.attrs.get("ROWSPAN") or 1))
                colspan = max(1, int(cell.attrs.get("COLSPAN") or 1))
            except ValueError:
                rowspan = colspan = 1
            for dc in range(colspan):
                # 세로 병합은 행마다 값이 있어야 해서 채운다. 가로 병합은 머리 행에서만
                # 채운다(열 이름이 아래 칸에 붙어야 한다). 본문까지 채우면 서식형 표가
                # "1. 사채의 종류 | 1. 사채의 종류 | …"처럼 같은 말로 덮인다.
                fill = (value, cell.attrs) if dc == 0 or header_row else ("", {})
                row.append(fill[0])
                row_attrs.append(fill[1])
                for dr in range(1, rowspan):
                    pending[(r + dr, col + dc)] = fill
            col += colspan
            fill_pending()
        if header_row:
            header_rows += 1
        else:
            in_header = False
        rows.append(row)
        attrs.append(row_attrs)
    width = max((len(r) for r in rows), default=0)
    for row, row_attrs in zip(rows, attrs):
        row.extend([""] * (width - len(row)))
        row_attrs.extend([{}] * (width - len(row_attrs)))
    return rows, attrs, header_rows


def _dedupe(row: list[str]) -> list[str]:
    out: list[str] = []
    for value in row:
        if value and value not in out:
            out.append(value)
    return out


def _as_text_rows(rows: list[list[str]], attrs: list[list[dict[str, str]]], header_rows: int) -> list[dict[str, str]] | None:
    """'이름표 | 긴 설명' 꼴의 표면 글 블록으로 바꾼다. 아니면 None.

    주석은 "의무의 성격에 대한 기술 | 보고기간종료일 현재 연결회사는 …"처럼 설명 글을
    2열 표에 넣는다. 행과 열에 뜻이 있는 표(이사회 의결 안건처럼 열이 많은 표)는 그대로 둔다.
    """
    body = [(r, a) for r, a in zip(rows[header_rows:], attrs[header_rows:]) if any(r)]
    if not body or max(len(_dedupe(r)) for r, _ in body) > 3:
        return None
    prefix = " ".join(_dedupe([v for row in rows[:header_rows] for v in row]))
    out = []
    for row, row_attrs in body:
        values = _dedupe(row)
        long_ = [
            v for v in values
            if not _is_numeric(v)
            and (len(v) >= LONG_TEXT or any(a.get("ACODE") and "ADECIMAL" not in a for x, a in zip(row, row_attrs) if x == v))
            and len(v) >= 20
        ]
        if len(long_) != 1:
            return None
        label = " ".join(v for v in values if v != long_[0])
        if prefix:
            label = f"{prefix} - {label}" if label else prefix
        out.append({"label": label, "text": long_[0]})
    return out


def _join_caption(parts: list[str]) -> str:
    """표 위 문구 칸들을 잇는다. "(기준일 :" "2026년 06월 30일" ")"처럼 한 구절이 칸으로
    나뉜 곳은 붙이고, 서로 다른 문구 사이에는 " / "를 둔다."""
    out = ""
    for part in parts:
        if not out:
            out = part
        elif out.endswith((":", "：", "(")) or part.startswith(")"):
            out = f"{out} {part}" if not part.startswith(")") else out + part
        else:
            out = f"{out} / {part}"
    return out


def _table_block(table: Node) -> tuple[str, Any]:
    """('skip'|'caption'|'text'|'table', 내용)"""
    rows, attrs, header_rows = _grid(table)
    values = _dedupe([v for row in rows for v in row])
    if not values:
        return "skip", None
    bordered = table.attrs.get("BORDER", "") not in ("", "0")
    if not bordered:
        unit = None
        rest = []
        for v in _dedupe([_inline(v) for v in values]):  # 표 위 문구는 한 줄로
            m = _UNIT_RE.match(v)
            if m:
                unit = m.group(1).strip()
            else:
                rest.append(v)
        if unit is not None or (sum(map(len, rest)) <= 60 and all(len(v) < LONG_TEXT for v in rest)):
            return "caption", (_join_caption(rest), unit)
        text_rows = _as_text_rows(rows, attrs, header_rows)
        if text_rows:
            return "text", text_rows
        return "text", [{"label": "", "text": v} for v in rest]
    text_rows = _as_text_rows(rows, attrs, header_rows)
    if text_rows is not None:
        return "text", text_rows
    return "table", (rows, header_rows)


def to_blocks(node: Node, merge: bool = True) -> list[dict[str, Any]]:
    """노드 안의 내용을 원문 순서대로 글·표 블록 목록으로 바꾼다.

    - {"type": "heading", "text": …, ("code": 주석 분류 코드)}
    - {"type": "text", "text": …, ("label": 이름표)}
    - {"type": "table", "caption": …, "unit": …, "header_rows": n, "rows": [[…], …]}
    """
    blocks: list[dict[str, Any]] = []
    caption: tuple[str, str | None] | None = None

    def flush_caption() -> None:
        nonlocal caption
        if caption and caption[0]:
            blocks.append({"type": "text", "text": caption[0]})
        caption = None

    def walk(item: Node | str) -> None:
        nonlocal caption
        if isinstance(item, str):
            text = re.sub(r"\s+", " ", item).strip()
            if text:
                flush_caption()
                blocks.append({"type": "text", "text": text})
            return
        tag = item.tag
        if tag == "title":
            flush_caption()
            heading = {"type": "heading", "text": _inline(item)}
            blocks.append(heading)
            return
        if tag == "table-group":
            code = item.attrs.get("ACLASS", "")
            start = len(blocks)
            for child in item.children:
                walk(child)
            if code.startswith("{XBRL}NT_"):
                for b in blocks[start:]:
                    if b["type"] == "heading":
                        b["code"] = code[len("{XBRL}"):]
                        break
            return
        if tag == "p":
            text = text_of(item)
            if text:
                flush_caption()
                blocks.append({"type": "text", "text": text})
            return
        if tag == "table" and item.find_all("table"):
            # 표를 감싼 배치용 표: 그 안을 순서대로 읽어 안쪽 표가 표로 남게 한다.
            for child in item.children:
                walk(child)
            return
        if tag == "table":
            kind, content = _table_block(item)
            if kind == "caption":
                if caption:  # 제목 표가 연달아 오면 합친다(제목 → 당기·단위)
                    words = " / ".join(x for x in (caption[0], content[0]) if x)
                    caption = (words, content[1] or caption[1])
                else:
                    caption = content
            elif kind == "text":
                flush_caption()
                for row in content:
                    block = {"type": "text", "text": row["text"]}
                    if row.get("label"):
                        block["label"] = row["label"]
                    blocks.append(block)
            elif kind == "table":
                rows, header_rows = content
                block: dict[str, Any] = {"type": "table"}
                if caption:
                    if caption[0]:
                        block["caption"] = caption[0]
                    if caption[1]:
                        block["unit"] = caption[1]
                    caption = None
                block["header_rows"] = header_rows
                block["rows"] = rows
                blocks.append(block)
            return
        for child in item.children:
            walk(child)

    walk(node)
    flush_caption()
    return merge_text(blocks) if merge else blocks


def merge_text(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """이름표 없는 문단이 이어지면 한 글 블록으로 합친다."""
    out: list[dict[str, Any]] = []
    for block in blocks:
        prev = out[-1] if out else None
        if (
            block["type"] == "text"
            and "label" not in block
            and prev is not None
            and prev["type"] == "text"
            and "label" not in prev
        ):
            prev["text"] = prev["text"] + "\n" + block["text"]
        else:
            out.append(dict(block))
    return out


# --- 나눠 돌려주기 ------------------------------------------------------------


def _size(block: dict[str, Any]) -> int:
    return len(json.dumps(block, ensure_ascii=False))


def split_large(blocks: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """한 블록이 한 번에 돌려줄 양보다 크면 나눈다. 표는 머리 행을 조각마다 다시 붙인다."""
    out: list[dict[str, Any]] = []
    for block in blocks:
        if _size(block) <= limit:
            out.append(block)
            continue
        if block["type"] == "text":
            text = block["text"]
            step = max(1000, limit - 200)
            pieces = [text[i : i + step] for i in range(0, len(text), step)]
            for k, piece in enumerate(pieces):
                part = dict(block, text=piece, part=f"{k + 1}/{len(pieces)}")
                out.append(part)
        elif block["type"] == "table":
            head = block["rows"][: block["header_rows"]]
            body = block["rows"][block["header_rows"] :]
            chunks: list[list[list[str]]] = [[]]
            base = _size(dict(block, rows=head))
            used = base
            for row in body:
                row_size = len(json.dumps(row, ensure_ascii=False)) + 1
                if chunks[-1] and used + row_size > limit:
                    chunks.append([])
                    used = base
                chunks[-1].append(row)
                used += row_size
            for k, chunk in enumerate(chunks):
                out.append(dict(block, rows=head + chunk, part=f"{k + 1}/{len(chunks)}"))
        else:
            out.append(block)
    return out


def page(blocks: list[dict[str, Any]], max_chars: int, offset: int) -> dict[str, Any]:
    """블록 offset부터 max_chars 안에 드는 만큼. 적어도 한 블록은 돌려준다."""
    blocks = split_large(blocks, max_chars)
    chosen: list[dict[str, Any]] = []
    used = 0
    i = max(0, offset)
    while i < len(blocks):
        size = _size(blocks[i])
        if chosen and used + size > max_chars:
            break
        chosen.append(blocks[i])
        used += size
        i += 1
    return {
        "total_blocks": len(blocks),
        "block_offset": offset,
        "next_block_offset": i if i < len(blocks) else None,
        "blocks": chosen,
    }

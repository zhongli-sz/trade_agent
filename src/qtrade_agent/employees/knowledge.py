"""Published, immutable handbook editions and scoped section retrieval."""

import re
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from qtrade_agent.domain.models import new_id, now
from qtrade_agent.employees import okf
from qtrade_agent.employees.models import InvalidEmployee
from qtrade_agent.employees.prompt import MATH, TOTAL, compile_prompt, evaluate
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError

SEARCH = "knowledge_search"
MAX_BODY_CHARS = 64_000
SEARCH_CHARS = 2400
MAX_HITS = 3


Heading = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Aliases = Annotated[tuple[Heading, ...], Field(min_length=1, max_length=64)]


class Publication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["rag", "okf"] = "rag"
    aliases: dict[Heading, Aliases] = Field(default_factory=dict, max_length=1000)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    body: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_BODY_CHARS)
    ]


class Revision(Publication):
    version: int = Field(ge=1, strict=True)


class Edition(Revision):
    id: str
    published_at: datetime


@dataclass(frozen=True)
class Section:
    name: str
    text: str

    @cached_property
    def keywords(self):
        return tokens(self.name), tokens(self.text)


def sections(body: str, *, split=True, default_title="正文"):
    """Keep heading context. Split long prose without losing text."""
    title = default_title
    lines = []
    for line in [*body.splitlines(), "# END"]:
        heading = re.fullmatch(r"#{1,6}\s+(.{1,150})", line.strip())
        if heading:
            part = "\n".join(lines).strip()
            if part:
                size = 4000 if split else len(part)
                for i in range(0, len(part), size):
                    yield Section(title, part[i : i + size])
            title = heading[1].strip()
            lines = []
        else:
            lines.append(line)


def tokens(text: str):
    words = re.findall(r"[a-z0-9_]+|[一-鿿]+", text.casefold())
    return {
        token
        for word in words
        for token in (
            [word]
            if word.isascii() or len(word) < 2
            else [word[i : i + 2] for i in range(len(word) - 1)]
        )
        if len(token) > 1
    }


def _excerpt(text: str, keys: set[str], limit: int) -> str:
    """Use a contiguous window around the strongest match, not a document prefix."""
    if len(text) <= limit:
        return text
    size = limit - 2  # Reserve space for omission markers.
    starts = range(0, len(text) - size, size // 3)
    start = max(
        [*starts, len(text) - size],
        key=lambda i: len(keys & tokens(text[i : i + size])),
    )
    end = start + size
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _select(chapters, topic: str, data: dict[str, str]):
    keys = set() if topic else tokens(" ".join(data.values()))
    matches = []
    for key, version, title, chapter in chapters:
        if topic:
            if topic == chapter.name:
                score = 2
            elif topic in chapter.name or (chapter.name == "正文" and topic in chapter.text):
                score = 1
            else:
                continue
        else:
            heading, body = chapter.keywords
            score = 4 * len(keys & heading) + len(keys & body)
            if not score:
                continue
        matches.append(
            (
                score,
                {
                    "id": key,
                    "version": version,
                    "title": title,
                    "section": chapter.name,
                    "text": chapter.text,
                },
            )
        )
    if not matches:
        raise ValueError("未检索到适用制度，请人工核实，或补充知识库中的对应章节")
    matches.sort(key=lambda item: item[0], reverse=True)
    if topic:
        if len(matches) > 1 and matches[0][0] == matches[1][0]:
            raise ValueError("存在多个适用章节，请人工核实并明确章节名称")
        # Preserve the full section for local calculations and exception clauses.
        return [matches[0][1]]
    # Suppress weak incidental matches, keeping ties and competing sources.
    hits = [hit for score, hit in matches[:MAX_HITS] if score * 2 >= matches[0][0]]
    remaining = SEARCH_CHARS
    for i, hit in enumerate(hits):
        hit["text"] = _excerpt(hit["text"], keys, remaining // (len(hits) - i))
        remaining -= len(hit["text"])
    return hits


def retrieve(books, topic: str, data: dict[str, str]):
    return _select(
        ((b.id, b.version, b.title, part) for b in books for part in sections(b.body)),
        topic,
        data,
    )


def calculations(text: str, data: dict[str, str], outputs):
    """Numeric Markdown tables and standalone equations are optional, never run document code."""
    lines = []
    table = []
    limits = []
    source = text.splitlines()
    omit = set()
    for index, line in enumerate([*source, ""]):
        line = line.strip().rstrip("。")
        if line.startswith("|") and line.endswith("|"):
            table.append([c.strip() for c in line[1:-1].split("|")])
            continue
        if table:
            header = table[0]
            if len(header) > 1 and set(header[:-1]) <= data.keys():
                rows = []
                selected = [data[col].strip() for col in header[:-1]]
                for pos, row in enumerate(table[1:], index - len(table) + 1):
                    if all(re.fullmatch(r":?-{2,}:?", cell) for cell in row):
                        continue
                    if len(row) != len(header):
                        raise ValueError("请检查知识库表格列数")
                    if row[:-1] != selected:
                        omit.add(pos)
                    rows.append("、".join(row[:-1]) + "=" + row[-1])
                lines.append(f"取值：{header[-1]}（{'、'.join(header[:-1])}）=" + "；".join(rows))
            table = []
        if MATH.fullmatch(line) or TOTAL.fullmatch(line):
            lines.append("计算：" + line)
        elif match := re.fullmatch(r"(\w+)不得超过(\w+)", line):
            limits.append(match.groups())
    for left, right in limits:
        for slot in outputs:
            if slot.on_violation:
                lines.append(f"约束：{left} > {right} 则 {slot.name.strip()} = {slot.on_violation}")
    rules, _ = compile_prompt(
        "\n".join(lines), set(data), {s.name.strip(): s.choices for s in outputs}
    )
    facts, fixed = evaluate(rules, data)
    # Validate every row first. Only the relevant row is needed to explain the lookup.
    evidence = "\n".join(line for i, line in enumerate(source) if i not in omit)
    return facts, fixed, evidence


class Knowledge:
    def __init__(self, rt):
        self.rt = rt
        self.db = rt.repo.db
        self.db.execute("""CREATE TABLE IF NOT EXISTS knowledge_editions(
            id TEXT NOT NULL, version INTEGER NOT NULL, edition TEXT NOT NULL,
            PRIMARY KEY(id,version))""")

        # A rebuildable projection of the latest immutable edition only.
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS knowledge_sections(
                id TEXT NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL,
                position INTEGER NOT NULL, name TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(id,position));
            CREATE INDEX IF NOT EXISTS knowledge_topics ON knowledge_sections(id,name);
            CREATE TABLE IF NOT EXISTS knowledge_catalog(
                id TEXT PRIMARY KEY, version INTEGER NOT NULL, mode TEXT NOT NULL,
                title TEXT NOT NULL, published_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS knowledge_labels(
                id TEXT NOT NULL, label TEXT NOT NULL, position INTEGER NOT NULL,
                path TEXT NOT NULL, PRIMARY KEY(id,label));
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                id UNINDEXED, position UNINDEXED, heading, terms);
        """)
        with self.rt.repo.transaction():
            missing = self.db.execute("""
                SELECT id, MAX(version) FROM knowledge_editions GROUP BY id
                EXCEPT SELECT s.id,s.version FROM knowledge_sections s
                    JOIN knowledge_catalog c ON c.id=s.id AND c.version=s.version
                    WHERE s.position=0
            """).fetchall()
            for key, _ in missing:
                self._index(self.latest(key))

    def _index(self, edition):
        key = edition.id
        self.db.execute("DELETE FROM knowledge_labels WHERE id=?", (key,))
        if (
            edition.version > 1
            or self.db.execute("SELECT 1 FROM knowledge_catalog WHERE id=?", (key,)).fetchone()
        ):
            self.db.execute("DELETE FROM knowledge_fts WHERE id=?", (key,))
        self.db.execute("DELETE FROM knowledge_sections WHERE id=?", (key,))
        self.db.execute(
            "INSERT OR REPLACE INTO knowledge_catalog VALUES(?,?,?,?,?)",
            (key, edition.version, edition.mode, edition.title, edition.published_at.isoformat()),
        )
        if edition.mode == "okf":
            entries = okf.concepts(
                edition, sections(edition.body, split=False, default_title=edition.title)
            )
            parts = []
            for i, entry in enumerate(entries):
                meta, _ = okf.read_concept(entry.page)
                parts.append(Section(meta["title"], entry.page))
                self.db.executemany(
                    "INSERT INTO knowledge_labels VALUES(?,?,?,?)",
                    ((key, label, i, entry.path) for label in entry.labels),
                )
        else:
            if edition.aliases:
                raise InvalidEmployee("仅 OKF 文档支持章节别名")
            parts = list(sections(edition.body))
            self.db.executemany(
                "INSERT INTO knowledge_fts(id,position,heading,terms) VALUES(?,?,?,?)",
                (
                    (
                        key,
                        i,
                        " ".join(sorted(tokens(part.name))),
                        " ".join(sorted(tokens(part.text))),
                    )
                    for i, part in enumerate(parts)
                ),
            )
        if not parts:
            raise InvalidEmployee("请填写章节正文")
        self.db.executemany(
            "INSERT INTO knowledge_sections VALUES(?,?,?,?,?,?)",
            (
                (key, edition.version, edition.title, i, part.name, part.text)
                for i, part in enumerate(parts)
            ),
        )

    def summaries(self, query=""):
        sql = "SELECT id,title,version,mode,published_at FROM knowledge_catalog c"
        args = ()
        if query:
            sql += """ WHERE instr(lower(title),lower(?)) OR EXISTS (
                SELECT 1 FROM knowledge_sections s WHERE s.id=c.id
                AND (instr(lower(s.name),lower(?)) OR instr(lower(s.body),lower(?))))"""
            args = (query, query, query)
        return [
            {"id": key, "title": title, "version": version, "mode": mode, "published_at": date}
            for key, title, version, mode, date in self.db.execute(sql + " ORDER BY id", args)
        ]

    def modes(self, ids):
        marks = ",".join("?" for _ in ids)
        modes = dict(
            self.db.execute(f"SELECT id,mode FROM knowledge_catalog WHERE id IN ({marks})", ids)
        )
        if len(modes) != len(ids):
            raise InvalidEmployee("知识库文档不存在，请重新选择")
        return modes

    def version(self, key):
        row = self.db.execute(
            "SELECT version FROM knowledge_sections WHERE id=? AND position=0", (key,)
        ).fetchone()
        if row is None:
            raise InvalidEmployee("知识库文档不存在，请重新选择")
        return row[0]

    def _policy(self, ids, topic, data):
        # Match the directory first. Only open the Markdown page after disambiguation.
        if not ids:
            return None
        marks = ",".join("?" for _ in ids)
        sql = f"SELECT id,label,position,path FROM knowledge_labels WHERE id IN ({marks})"
        if topic:
            rows = self.db.execute(sql + " AND label=?", (*ids, okf.normalize(topic)))
        else:
            question = "\n".join(okf.normalize(value) for value in data.values())
            rows = self.db.execute(sql + " AND instr(?,label)>0", (*ids, question))
        matches = {(key, i, path) for key, _, i, path in rows}
        if len(matches) > 1:
            raise ValueError("存在多个适用的 OKF 条目，请明确事项或拆分问题后重试")
        if not matches:
            return None
        key, i, path = matches.pop()
        version, title, page = self.db.execute(
            "SELECT version,title,body FROM knowledge_sections WHERE id=? AND position=?",
            (key, i),
        ).fetchone()
        meta, text = okf.read_concept(page)
        return {
            "id": key,
            "version": version,
            "title": title,
            "section": meta["title"],
            "text": text,
        }, path

    def _candidates(self, ids, topic, data):
        if not ids:
            return
        marks = ",".join("?" for _ in ids)
        if not topic:
            terms = sorted(tokens(" ".join(data.values())))[:128]
            if not terms:
                return
            query = " OR ".join(f'"{term}"' for term in terms)
            rows = self.db.execute(
                f"""
                WITH ranked AS (
                    SELECT id,position,bm25(knowledge_fts,0,0,4,1) AS score FROM knowledge_fts
                    WHERE knowledge_fts MATCH ? AND id IN ({marks})
                    ORDER BY score,id,position LIMIT 24
                )
                SELECT s.id,s.version,s.title,s.name,s.body FROM ranked r
                JOIN knowledge_sections s ON s.id=r.id AND s.position=r.position
                ORDER BY r.score,s.id,s.position
            """,
                (query, *ids),
            )
            for key, version, title, name, body in rows:
                yield key, version, title, Section(name, body)
            return
        # For named work, preserve exact matching and detect conflicts before calculations.
        for condition, params in [
            ("name=?", (topic,)),
            ("instr(name,?) OR (name='正文' AND instr(body,?))", (topic, topic)),
        ]:
            rows = self.db.execute(
                f"SELECT id,version,title,name,body FROM knowledge_sections WHERE id IN ({marks}) AND ({condition}) LIMIT 2",
                (*ids, *params),
            ).fetchall()
            if rows:
                for key, version, title, name, body in rows:
                    yield key, version, title, Section(name, body)
                return

    def export_okf(self, key, version):
        row = self.db.execute(
            "SELECT edition FROM knowledge_editions WHERE id=? AND version=?", (key, version)
        ).fetchone()
        if not row:
            raise InvalidEmployee("知识库文档版本不存在")
        edition = Edition.model_validate_json(row[0])
        if edition.mode != "okf":
            raise InvalidEmployee("仅 OKF 版本支持导出知识包")
        return okf.bundle(edition, sections(edition.body, split=False, default_title=edition.title))

    def history(self, key):
        return [
            Edition.model_validate_json(row[0])
            for row in self.db.execute(
                "SELECT edition FROM knowledge_editions WHERE id=? ORDER BY version DESC", (key,)
            )
        ]

    def latest(self, key):
        row = self.db.execute(
            "SELECT edition FROM knowledge_editions WHERE id=? ORDER BY version DESC LIMIT 1",
            (key,),
        ).fetchone()
        if not row:
            raise InvalidEmployee("知识库文档不存在，请重新选择")
        return Edition.model_validate_json(row[0])

    def list(self):
        return [
            self.latest(k) for (k,) in self.db.execute("SELECT DISTINCT id FROM knowledge_editions")
        ]

    def publish(self, doc: Publication, key=None, expected=0):
        with self.rt.lifecycle.atomic():
            key = key or new_id()
            row = self.db.execute(
                "SELECT MAX(version) FROM knowledge_editions WHERE id=?", (key,)
            ).fetchone()
            if (row[0] or 0) != expected:
                raise LifecycleError("文档已更新，请刷新核对最新版本")
            mode, aliases = doc.mode, doc.aliases
            if expected and (
                "mode" not in doc.model_fields_set or "aliases" not in doc.model_fields_set
            ):
                previous = Edition.model_validate_json(
                    self.db.execute(
                        "SELECT edition FROM knowledge_editions WHERE id=? AND version=?",
                        (key, expected),
                    ).fetchone()[0]
                )
                if "mode" not in doc.model_fields_set:
                    mode = previous.mode
                if mode == "okf" and "aliases" not in doc.model_fields_set:
                    aliases = previous.aliases
            edition = Edition(
                mode=mode,
                aliases=aliases,
                id=key,
                title=doc.title,
                body=doc.body,
                version=expected + 1,
                published_at=now(),
            )
            self.db.execute(
                "INSERT INTO knowledge_editions VALUES (?,?,?)",
                (key, edition.version, edition.model_dump_json()),
            )
            self._index(edition)
            self.rt.repo.append_event(
                event_type="knowledge.published", payload={"id": key, "version": edition.version}
            )
            return edition

    def lookup(self, profile, data):
        profile = profile.for_input(data)
        topic = profile.topic
        ids = profile.knowledge
        modes = self.modes(ids)
        policy = self._policy([k for k in ids if modes[k] == "okf"], topic, data)
        if policy:
            hit, path = policy
            hits = [hit]
            trace = {"mode": "okf", "path": path}
        else:
            rag = [k for k in ids if modes[k] == "rag"]
            hits = _select(self._candidates(rag, topic, data), topic, data)
            trace = {"mode": "rag"}
        facts, fixed = {}, {}
        if topic:
            facts, fixed, evidence = calculations(hits[0]["text"], data, profile.outputs)
            if profile.kind != "scorecard":
                hits[0]["text"] = evidence
        return {**trace, "passages": hits, "facts": facts, "fixed": fixed}

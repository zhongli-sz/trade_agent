"""Build an OKF 0.3 bundle from a published policy and read its individual concepts."""

import re
import unicodedata
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import yaml

from qtrade_agent.employees.models import InvalidEmployee


def normalize(label: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", label).casefold().split())


def markdown(metadata, body):
    header = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False, width=256)
    return f"---\n{header}---\n\n{body}\n"


def read_concept(page):
    header, separator, text = page.removeprefix("---\n").partition("\n---\n")
    if not separator or not page.startswith("---\n"):
        raise InvalidEmployee("OKF 条目缺少文档头")
    meta = yaml.safe_load(header)
    if not isinstance(meta, dict) or not meta.get("type") or not text.strip():
        raise InvalidEmployee("OKF 条目缺少类型或正文")
    return meta, text.strip()


@dataclass(frozen=True)
class Concept:
    path: str
    labels: tuple[str, ...]
    page: str


def concepts(edition, chapters):
    """One complete policy per file. Never silently split or shadow a policy."""
    seen = set()
    remaining = set(edition.aliases)
    for chapter in chapters:
        title = chapter.name
        if len(chapter.text) > 4000:
            raise InvalidEmployee(f"OKF 条目「{title}」超过 4000 字符，请拆成不同标题的条目")
        remaining.discard(title)
        aliases = edition.aliases.get(title, ())
        labels = tuple(normalize(label) for label in (title, *aliases))
        for label in labels:
            if not label or label in seen:
                raise InvalidEmployee(f"OKF 标题或别名为空或重复：{label}")
            seen.add(label)
        # Stable across reordering. User-supplied titles never become file paths.
        path = "concepts/" + sha256(labels[0].encode()).hexdigest()[:24] + ".md"
        meta = {
            "type": "Policy",
            "title": title,
            "description": chapter.text.splitlines()[0][:120],
            "x-qtrade-document": edition.id,
            "x-qtrade-version": edition.version,
        }
        if aliases:
            meta["tags"] = list(aliases)
        yield Concept(path, labels, markdown(meta, chapter.text))
    if remaining:
        raise InvalidEmployee("别名对应的 OKF 标题不存在：" + "、".join(sorted(remaining)))


def bundle(edition, chapters):
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        links = ["# 制度条目", ""]
        for entry in concepts(edition, chapters):
            archive.writestr(entry.path, entry.page)
            metadata, _ = read_concept(entry.page)
            title = metadata["title"]
            label = re.sub(r"([\\\[\]])", r"\\\1", title)
            links.append(f"* [{label}]({entry.path}) - {metadata['description']}")
        meta = {"okf_version": "0.3", "title": edition.title, "x-qtrade-version": edition.version}
        archive.writestr("index.md", markdown(meta, "\n".join(links)))
    return stream.getvalue()

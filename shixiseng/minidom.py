"""极简 DOM：只用标准库把 HTML 建成一棵树，供采集模块按 class 取字段。

为什么不用 BeautifulSoup / lxml：
实习僧的列表页和详情页都是服务端渲染，结构稳定，需要的查询只有
"某个 class 的节点里的文本"，用 100 行 HTMLParser 就够了，
这样采集功能零第三方依赖，装不上包也能用。
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Iterable

# 这些标签没有结束标签，遇到就当场闭合，避免把后续内容吞成子节点
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}

# 这些标签遇到同名开始标签时隐式闭合（够用的最小集合）
AUTO_CLOSE = {"p": {"p"}, "li": {"li"}, "td": {"td", "th"}, "tr": {"tr"}}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None, parent: "Node | None" = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[Node | str] = []
        self.parent = parent

    # --- 查询
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def has_class(self, name: str) -> bool:
        return name in self.classes()

    def iter(self) -> Iterable["Node"]:
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.iter()

    def find_all(self, *, cls: str | None = None, tag: str | None = None, attrs: dict[str, str] | None = None) -> list["Node"]:
        out: list[Node] = []
        for node in self.iter():
            if tag and node.tag != tag:
                continue
            if cls and not node.has_class(cls):
                continue
            if attrs and any(node.attrs.get(k) != v for k, v in attrs.items()):
                continue
            out.append(node)
        return out

    def find(self, **kwargs) -> "Node | None":
        found = self.find_all(**kwargs)
        return found[0] if found else None

    # --- 取文本
    def text(self) -> str:
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                parts.append(child.text())
        return "".join(parts)

    def clean_text(self) -> str:
        return " ".join(self.text().split())

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<{self.tag} class={' '.join(sorted(self.classes()))}>"


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack: list[Node] = [self.root]

    @property
    def current(self) -> Node:
        return self.stack[-1]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if tag in AUTO_CLOSE and self.current.tag in AUTO_CLOSE[tag]:
            self.handle_endtag(self.current.tag)
        node = Node(tag, attr_map, self.current)
        self.current.children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        node = Node(tag, attr_map, self.current)
        self.current.children.append(node)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self.current.children.append(data)


def parse(html: str) -> Node:
    builder = _Builder()
    builder.feed(html)
    builder.close()
    return builder.root

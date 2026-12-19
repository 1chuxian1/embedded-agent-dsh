"""KiCad 原理图读取器：纯标准库解析 .kicad_sch（S-expression）。

支持：元件与引脚提取、镜像（mirror x/y）、多 unit 符号按实例 unit 过滤、
层次化 sheet 递归加载（global_label 跨页同名合并）、导线/标签/电源符号的
坐标连通性合并。旋转支持 0/90/180/270。
"""

from __future__ import annotations

from pathlib import Path

_TOL = 0.001
POWER_PREFIX = "power:"
_MAX_SHEET_DEPTH = 8


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            i += 1
            buf = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                else:
                    buf.append(text[i])
                    i += 1
            tokens.append("".join(buf))
            i += 1
        elif ch.isspace():
            i += 1
        else:
            start = i
            while i < n and not text[i].isspace() and text[i] not in "()":
                i += 1
            tokens.append(text[start:i])
    return tokens


def _parse_sexpr(tokens: list[str]) -> list:
    pos = 0

    def _read():
        nonlocal pos
        token = tokens[pos]
        pos += 1
        if token != "(":
            return token
        node: list = []
        while pos < len(tokens) and tokens[pos] != ")":
            node.append(_read())
        pos += 1
        return node

    result = []
    while pos < len(tokens):
        result.append(_read())
    return result


def _children(node, head: str) -> list:
    return [c for c in node if isinstance(c, list) and c and c[0] == head]


def _first(node, head: str):
    found = _children(node, head)
    return found[0] if found else None


def _text(node, head: str, default: str = "") -> str:
    child = _first(node, head)
    if child and len(child) > 1 and not isinstance(child[1], list):
        return child[1]
    return default


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _rotate(dx: float, dy: float, angle: float) -> tuple[float, float]:
    angle = int(round(angle)) % 360
    if angle == 90:
        return -dy, dx
    if angle == 180:
        return -dx, -dy
    if angle == 270:
        return dy, -dx
    return dx, dy


def _property(node, name: str) -> str:
    for prop in _children(node, "property"):
        if len(prop) > 2 and prop[1] == name:
            return prop[2]
    return ""


def _unit_of(sub_name) -> int | None:
    """子符号名形如 <lib>_<unit>_<style>，取 unit 段；无法解析返回 None。"""
    parts = str(sub_name).rsplit("_", 2)
    if len(parts) == 3 and parts[1].isdigit():
        return int(parts[1])
    return None


class _UnionFind:
    def __init__(self):
        self.parent: dict = {}

    def find(self, key):
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _key(file_id: int, x: float, y: float):
    return (file_id, round(x / _TOL), round(y / _TOL))


class _Parser:
    def __init__(self):
        self.uf = _UnionFind()
        self.labels: dict[tuple, str] = {}
        self.power_names: dict[tuple, str] = {}
        self.components: dict[str, dict] = {}
        self.pin_points: list[tuple] = []
        self.global_labels: dict[str, list[tuple]] = {}
        self.warnings: list[str] = []
        self.has_hierarchical_label = False
        self._visited: set[Path] = set()

    def load(self, path: Path, file_id: int, depth: int) -> None:
        if path in self._visited or depth > _MAX_SHEET_DEPTH:
            return
        self._visited.add(path)
        text = path.read_text(encoding="utf-8", errors="replace")
        if not text.lstrip().startswith("("):
            raise ValueError(f"不是 KiCad S-expression 格式: {path}")
        root = _parse_sexpr(_tokenize(text))[0]
        self._load_root(root, file_id)
        for sheet in _children(root, "sheet"):
            sheetfile = _property(sheet, "Sheetfile")
            if not sheetfile:
                self.warnings.append("sheet 缺少 Sheetfile 属性，子页未加载")
                continue
            child = (path.parent / sheetfile).resolve()
            if not child.is_file():
                self.warnings.append(f"子页文件不存在: {sheetfile}")
                continue
            self.load(child, file_id + len(self._visited), depth + 1)

    def _load_root(self, root, file_id: int) -> None:
        lib_pins: dict[str, list] = {}
        lib_symbols = _first(root, "lib_symbols")
        if lib_symbols:
            for sym in _children(lib_symbols, "symbol"):
                name = sym[1] if len(sym) > 1 else ""
                pins = []
                for sub in _children(sym, "symbol"):
                    for pin in _children(sub, "pin"):
                        at = _first(pin, "at")
                        px = _num(at[1]) if at and len(at) > 2 else 0.0
                        py = _num(at[2]) if at and len(at) > 2 else 0.0
                        pins.append(
                            {
                                "number": _text(pin, "number"),
                                "name": _text(pin, "name"),
                                "type": pin[1] if len(pin) > 1 else "unspecified",
                                "x": px,
                                "y": py,
                                "unit": _unit_of(sub[1]) if len(sub) > 1 else None,
                            }
                        )
                lib_pins[name] = pins

        for wire in _children(root, "wire"):
            pts = _first(wire, "pts")
            if not pts:
                continue
            xy = _children(pts, "xy")
            if len(xy) >= 2:
                self.uf.union(
                    _key(file_id, _num(xy[0][1]), _num(xy[0][2])),
                    _key(file_id, _num(xy[1][1]), _num(xy[1][2])),
                )

        for junction in _children(root, "junction"):
            at = _first(junction, "at")
            if at and len(at) > 2:
                self.uf.find(_key(file_id, _num(at[1]), _num(at[2])))

        for label_head in ("label", "hierarchical_label"):
            for label in _children(root, label_head):
                at = _first(label, "at")
                if at and len(at) > 2 and len(label) > 1 and not isinstance(label[1], list):
                    self.labels[_key(file_id, _num(at[1]), _num(at[2]))] = label[1]
                    if label_head == "hierarchical_label":
                        self.has_hierarchical_label = True

        for label in _children(root, "global_label"):
            at = _first(label, "at")
            if at and len(at) > 2 and len(label) > 1 and not isinstance(label[1], list):
                point = _key(file_id, _num(at[1]), _num(at[2]))
                self.labels[point] = label[1]
                self.global_labels.setdefault(label[1], []).append(point)

        for sym in _children(root, "symbol"):
            lib_id = _text(sym, "lib_id")
            at = _first(sym, "at")
            ix, iy = (_num(at[1]), _num(at[2])) if at and len(at) > 2 else (0.0, 0.0)
            angle = _num(at[3]) if at and len(at) > 3 else 0.0
            unit_node = _first(sym, "unit")
            unit = int(_num(unit_node[1], 1)) if unit_node and len(unit_node) > 1 else 1
            mirror_node = _first(sym, "mirror")
            mirror = mirror_node[1] if mirror_node and len(mirror_node) > 1 else None
            reference = _property(sym, "Reference")
            value = _property(sym, "Value")
            if not reference:
                continue
            is_power = lib_id.startswith(POWER_PREFIX)
            if reference in self.components:
                self.warnings.append(f"位号 {reference} 在多页中重复，仅保留首次出现")
                continue
            comp = self.components.setdefault(
                reference,
                {
                    "designator": reference,
                    "value": value,
                    "footprint": _property(sym, "Footprint"),
                    "description": "",
                    "parameters": {"lib_id": lib_id},
                    "pins": [],
                },
            )
            if value and not comp["value"]:
                comp["value"] = value

            for pin_def in lib_pins.get(lib_id, []):
                if pin_def["unit"] not in (None, 0) and pin_def["unit"] != unit:
                    continue
                dx, dy = pin_def["x"], pin_def["y"]
                if mirror == "x":
                    dy = -dy
                elif mirror == "y":
                    dx = -dx
                dx, dy = _rotate(dx, dy, angle)
                point = _key(file_id, ix + dx, iy + dy)
                self.pin_points.append((reference, pin_def, point))
                if is_power:
                    comp["pins"].append(
                        {
                            "pin": pin_def["number"],
                            "pin_name": pin_def["name"],
                            "pin_type": "POWER",
                            "net": value,
                        }
                    )
                    self.uf.find(point)
                    if value:
                        self.power_names[point] = value

    def build_nets(self) -> tuple[list[dict], list[dict]]:
        for points in self.global_labels.values():
            for other in points[1:]:
                self.uf.union(points[0], other)

        net_members: dict[tuple, list] = {}
        for reference, pin_def, point in self.pin_points:
            root_key = self.uf.find(point)
            net_members.setdefault(root_key, []).append((reference, pin_def, point))

        nets: list[dict] = []
        used_names: dict[str, int] = {}
        for root_key, members in net_members.items():
            name = ""
            for _ref, _pin, point in members:
                if point in self.power_names:
                    name = self.power_names[point]
                    break
                if point in self.labels:
                    name = self.labels[point]
                    break
            if not name:
                for key, label in self.labels.items():
                    if self.uf.find(key) == root_key:
                        name = label
                        break
            if not name:
                for key, pname in self.power_names.items():
                    if self.uf.find(key) == root_key:
                        name = pname
                        break
            auto = not name
            if auto:
                ref0, pin0, _ = members[0]
                name = f"Net_{ref0}_{pin0['number']}"
            if name in used_names:
                used_names[name] += 1
                name = f"{name}_{used_names[name]}"
            else:
                used_names[name] = 0
            terminals = []
            for reference, pin_def, _point in members:
                terminals.append(
                    {
                        "designator": reference,
                        "pin": pin_def["number"],
                        "pin_name": pin_def["name"],
                        "pin_type": (pin_def["type"] or "unspecified").upper(),
                    }
                )
                comp = self.components.get(reference)
                if comp is not None:
                    comp["pins"].append(
                        {
                            "pin": pin_def["number"],
                            "pin_name": pin_def["name"],
                            "pin_type": (pin_def["type"] or "unspecified").upper(),
                            "net": name,
                        }
                    )
            terminals.sort(key=lambda item: (item["designator"], item["pin"]))
            nets.append({"name": name, "auto_named": auto, "terminals": terminals})

        for comp in self.components.values():
            comp["pins"].sort(key=lambda item: item["pin"])
        if self.has_hierarchical_label:
            self.warnings.append(
                "存在层次化标签：跨页连接依赖 sheet 引脚几何对齐，当前版本仅按页内与 global_label 处理"
            )
        if not self.components:
            self.warnings.append("未解析到任何元件")
        nets.sort(key=lambda item: item["name"])
        return (
            sorted(self.components.values(), key=lambda c: c["designator"]),
            nets,
        )


def parse(path: str) -> dict:
    source = Path(path)
    parser = _Parser()
    parser.load(source.resolve(), 0, 0)
    components, nets = parser.build_nets()
    return {
        "components": components,
        "nets": nets,
        "warnings": parser.warnings,
        "meta": {},
    }

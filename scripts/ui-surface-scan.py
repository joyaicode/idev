#!/usr/bin/env python3
"""Scan a Vue front end and name what the user can act on.

The inventory lists, per file: pages, text labels and hooks, and the four
things a playbook has to cover — dialogs, forms and their inputs, buttons —
plus where access is decided in the template. On kafka-project the first
version produced 1499 tokens and not one of them was a dialog, a form or a
button: 32 dialogs, 27 forms and 130 buttons were invisible to coverage.

Nothing is marked required unless --all is given; the conductor or the
person decides what a wave owes.

    ui-surface-scan.py --root <frontend package root> [--out PATH|-] [--product NAME] [--all]
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

CLASS_KEEP = re.compile(
    r"^(?:btn-|create-|search-|platform-|app-|filter-|op-|more-|name-|id-|"
    r"detail-|access-|field-|agent-|task-|disk-|plan-|risk-|"
    r".*(?:-select|-modal|-panel|-toolbar|-input|-link)$)"
)
CLASS_DROP = re.compile(r"^(?:ivu-|el-|v-|fa |icon-|col-|row-|span-|mt-|mb-|ml-|mr-)")
CJK = re.compile(r"[一-鿿]")
TEXT = re.compile(r">\s*([^<>{}]{2,30})\s*<")
ATTR = re.compile(
    r"""(?:data-testid|data-test|data-qa|placeholder|title)=["']([^"']{1,80})["']"""
)
CLASS_ATTR = re.compile(r"""class=["']([^"']+)["']""")
LABEL = re.compile(r"""label=["']([^"']{1,40})["']""")
QUOTED_CJK = re.compile(r"""['"]([一-鿿][^'"]{0,28})['"]""")
BARE_HOOK = re.compile(r"""['"]((?:[a-z0-9]+-)+(?:modal|select|panel|toolbar|input|link|btn)[a-z0-9-]*)['"]""")

# Vue components by tag. The UI libraries spell them with the same suffix, so
# the suffix is matched and the prefix (a-, el-, i-, h- or none) is not.
DIALOG_TAG = re.compile(r"<([A-Za-z]*-?(?:Modal|Drawer|Dialog))\b([^>]*)>(.*?)</\1>", re.S | re.I)
FORM_TAG = re.compile(r"<([A-Za-z]*-?Form)\b([^>]*)>(.*?)</\1>", re.S | re.I)
INPUT_TAGS = ("Input", "Select", "DatePicker", "TimePicker", "InputNumber", "RadioGroup",
              "CheckboxGroup", "Switch", "Upload", "Cascader", "Textarea")
INPUT_RE = re.compile(r"<([A-Za-z]*-?(?:%s))\b([^>]*?)/?>" % "|".join(INPUT_TAGS), re.I)
# A button's content is read up to its own closing tag. `.*?` with a
# back-reference would run on to the next button's closing tag when this one
# is self-closed, so the content may not hold a "<" that opens the same tag.
BUTTON_RE = re.compile(r"<([A-Za-z]*-?Button)\b([^>]*)>([^<]*(?:<(?![A-Za-z]*-?Button\b)[^<]*)*)</\1>", re.S | re.I)
I18N_CALL = re.compile(r"\$t\(\s*['\"`]([\w.]+)['\"`]\s*\)")
RULES_RE = re.compile(r":?rules\s*=\s*['\"]([\w.]+)['\"]")
VALIDATE_RE = re.compile(r"((?:[\\w-]*(?:validat|required|pattern|min|max|range)[\\w-]*))\s*=\s*['\"]?([^'\"/\s>]{1,40})", re.I)
PERMISSION_RE = re.compile(r"v-if\s*=\s*['\"]([^'\"]{1,160})['\"]", re.I)
PERMISSION_WORDS = re.compile(
    r"(?i)perm|role|auth|admin|owner|can[A-Z]|has[A-Z]|allow|deny|access|scope|"
    r"see|edit|create|delete|manage|public|visible")


def template_of(src: str) -> str:
    m = re.search(r"<template\b[^>]*>(.*)</template>", src, re.S | re.I)
    return m.group(1) if m else src


def iter_views(root: Path) -> list[Path]:
    src = root / "src"
    if not src.is_dir():
        return []
    views = [p for p in src.rglob("*.vue") if "views" in p.parts]
    if not views:
        views = list(src.rglob("*.vue"))
    return sorted(views)


def iter_i18n(root: Path) -> list[Path]:
    src = root / "src"
    if not src.is_dir():
        return []
    names = {"zh-cn.js", "zh-cn.json", "zh_CN.js", "zh_CN.json", "zh.js"}
    return sorted(p for p in src.rglob("*") if p.name in names)


def keep_class(name: str) -> bool:
    name = name.strip()
    if not name or CLASS_DROP.match(name):
        return False
    return bool(CLASS_KEEP.match(name))


def keep_text(text: str) -> bool:
    t = " ".join(text.split())
    if len(t) < 2 or len(t) > 30:
        return False
    if t.startswith("{{") or t.startswith("$t") or t in {"div", "span", "template"}:
        return False
    if any(ch in t for ch in "{}()"):
        return False
    return bool(CJK.search(t)) or t.replace("-", "").isalnum()


def scan_file(path: Path, root: Path) -> list[dict]:
    src = path.read_text(encoding="utf-8")
    tpl = template_of(src)
    rel = str(path.relative_to(root))
    out: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, value: str) -> None:
        value = " ".join(value.split())
        if not value or value.startswith("$") or "{{" in value:
            return
        key = f"{kind}:{value}"
        if key in seen:
            return
        seen.add(key)
        out.append(
            {
                "id": value if kind in {"testid", "class"} else "",
                "text": value,
                "kind": kind,
                "page": rel,
                "view": rel,
                "required": False,
                "wave": "",
                "writes": False,
                "api": "",
            }
        )

    for m in ATTR.finditer(tpl):
        add("testid" if "data-" in m.group(0) else "attr", m.group(1))
    for m in LABEL.finditer(tpl):
        if keep_text(m.group(1)):
            add("label", m.group(1))
    for m in TEXT.finditer(tpl):
        if keep_text(m.group(1)):
            add("text", m.group(1))
    for m in CLASS_ATTR.finditer(tpl):
        for cls in m.group(1).split():
            if keep_class(cls):
                add("class", cls)
    for m in QUOTED_CJK.finditer(src):
        if keep_text(m.group(1)):
            add("text", m.group(1))
    for m in BARE_HOOK.finditer(src):
        add("class", m.group(1))
    return out


def i18n_map(root: Path) -> dict[str, str]:
    """Key path to text for every zh-cn file, with the whole path as the key.

    The files are nested objects and the same leaf name repeats: on
    kafka-project `title` alone is 24 different strings. A key is therefore
    resolved by its full path, and by its last two segments as a fallback for
    a prefix the template writes differently. Node evaluates the file, which
    is an ES module; without node the leaf names are all that can be read,
    and they are returned under a separate key so nothing is guessed.
    """
    words: dict[str, str] = {}
    for path in iter_i18n(root):
        flat = _evaluate_i18n(path)
        for key, value in flat.items():
            words.setdefault(key, value)
            tail = ".".join(key.split(".")[-2:])
            words.setdefault("…" + tail, value)
    return words


def _evaluate_i18n(path: Path) -> dict[str, str]:
    """Flatten one zh-cn module with node; an empty dict when node is missing."""
    import subprocess  # noqa: PLC0415

    program = (
        "const fs=require('fs');"
        "let src=fs.readFileSync(process.argv[1],'utf8').replace(/^\\s*export\\s+default\\s*/m,'module.exports = ');"
        "const m={exports:{}};try{new Function('module','exports',src)(m,m.exports);}catch(e){console.log('{}');process.exit(0)}"
        "const flat={};(function walk(o,p){for(const k of Object.keys(o||{})){const v=o[k];const q=p?p+'.'+k:k;"
        "if(v&&typeof v==='object')walk(v,q);else flat[q]=String(v);}})(m.exports,'');"
        "console.log(JSON.stringify(flat));"
    )
    try:
        done = subprocess.run(["node", "-e", program, str(path)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return {}
    if done.returncode != 0:
        return {}
    try:
        import json  # noqa: PLC0415

        flat = json.loads(done.stdout)
    except ValueError:
        return {}
    return flat if isinstance(flat, dict) else {}


def literal_or_i18n(expr: str, words: dict[str, str]) -> str:
    """The text of a bound attribute: the i18n call it holds, else a literal.

    `titleText || $t('a.deleteTips')` holds one i18n call beside a variable;
    the call is what can be resolved, so that is the name used.
    """
    expr = expr.strip()
    for key in I18N_CALL.findall(expr):
        return i18n_text(key, words)
    if "{{" in expr or expr in ("", "true", "false"):
        return ""
    return " ".join(expr.split()) if CJK.search(expr) else ""


def i18n_text(key: str, words: dict[str, str]) -> str:
    """The text of one i18n key, by full path, else by its last two segments."""
    if key in words:
        return words[key]
    return words.get("…" + ".".join(key.split(".")[-2:]), "")


def words_in(body: str, words: dict[str, str]) -> list[str]:
    """The text a template piece shows: i18n calls resolved, and literal text."""
    out: list[str] = []
    for key in I18N_CALL.findall(body):
        value = i18n_text(key, words)
        if value:
            out.append(value.strip())
    for value in re.findall(r">\s*([^<>{}]{2,30})\s*<", body) + re.findall(r"^\s*([^<>{}]{2,30})\s*$", body):
        value = " ".join(value.split())
        if CJK.search(value):
            out.append(value)
    return out


def tag_name(attrs: str, inner: str, words: dict[str, str]) -> str:
    """What a tag is called: its title, label or placeholder, else its own text.

    `:title="$t('a.b.c')"` holds quotes inside quotes, so the attribute's
    value is read whole — up to the quote that closes it — and the i18n call
    inside it is resolved. A dialog is then named by its title and not by
    the first field written in it.
    """
    for attr in ("title", "label", "placeholder"):
        m = re.search(r"""(?<![\w-]):?%s\s*=\s*("[^"]*"|'[^']*')""" % attr, attrs)
        if not m:
            continue
        value = m.group(1)[1:-1]
        names = words_in(value, words) or [literal_or_i18n(value, words)]
        if names and names[0]:
            return " ".join(names[0].split())
        # a plain literal: label="保留位点"; the quotes around it are markup
        if CJK.search(value):
            return " ".join(value.strip("\"' ").split())
    names = words_in(inner, words)
    return " ".join(names[0].split()) if names else ""


def validate_rules(attrs: str, inner: str, item_attrs: str = "") -> str:
    """The validation bindings named on a tag: `required`, `rules="formRules"`, `:min="1"`.

    An input's rules are partly on its FormItem (`required`, `prop`), so the
    item's attributes are passed in beside the input's own.
    """
    names = ["required"] if re.search(r"(?<![\w-])required(?![\w-])", item_attrs + " " + attrs) else []
    for whole, key in VALIDATE_RE.findall(attrs):
        names.append(key)
    hit = RULES_RE.search(attrs) or RULES_RE.search(inner)
    if hit:
        names.append(hit.group(1))
    return ",".join(dict.fromkeys(n for n in names if n))[:80]


def structural_tokens(src: str, root: Path, rel: str, words: dict[str, str]) -> list[dict]:
    """Dialogs, forms, inputs and buttons, each named by what the user sees."""
    tpl = template_of(src)
    out: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, name: str, **extra) -> None:
        name = " ".join(name.split())
        if not name or len(name) > 40 or name.startswith("$") or "{{" in name:
            return
        key = f"{kind}:{name}"
        if key in seen:
            return
        seen.add(key)
        row = {
            "id": "", "text": name, "kind": kind, "page": rel, "view": rel,
            "required": False, "wave": "", "writes": kind == "button", "api": "",
        }
        row.update({k: v for k, v in extra.items() if v})
        out.append(row)

    for m in DIALOG_TAG.finditer(tpl):
        # Only a bound or literal title names a dialog. Its first line of
        # text is a field label or a warning, not what the dialog is called.
        attrs = m.group(2)
        title = re.search(r"""(?<![\w-]):?title\s*=\s*("[^"]*"|'[^']*')""", attrs)
        name = tag_name(attrs, "", words) if title else ""
        if not name and title:
            # bound to a variable: the variable is where the title comes from
            name = "（标题取自 " + title.group(1).strip("\"' ") + "）"
        add("dialog", name or "（未命名：" + os.path.basename(rel) + "）", component=os.path.basename(rel))
    # A form usually has no title of its own; it takes the name of the
    # dialog that holds it, so "创建消费者组" names both. Its first field
    # is not its name.
    dialogs = [(m.start(), m.end(), tag_name(m.group(2), m.group(3), words))
               for m in DIALOG_TAG.finditer(tpl)]
    for m in FORM_TAG.finditer(tpl):
        rules = validate_rules(m.group(2), m.group(3))
        holder = next((d for d in dialogs if d[0] <= m.start() < d[1]), None)
        name = tag_name(m.group(2), "", words) or (holder[2] if holder else "")
        add("form", name or "（未命名的表单）", rules=rules)
    # An input is named by the FormItem it sits in ("用户名称"), or by its
    # own placeholder; its type alone does not tell a playbook what to type.
    # Its rules are partly on that item (`required`, `prop`), so the item's
    # attributes are kept with its span.
    form_item = re.compile(r"<([A-Za-z]*-?FormItem)\b([^>]*)>(.*?)</\1>", re.S | re.I)
    items: list[tuple[int, int, str, str, str]] = []
    for m in form_item.finditer(tpl):
        label = tag_name(m.group(2), m.group(3), words)
        prop = re.search(r"\bprop\s*=\s*['\"]([\w.]+)['\"]", m.group(2))
        items.append((m.start(), m.end(), label, prop.group(1) if prop else "", m.group(2)))
    for m in INPUT_RE.finditer(tpl):
        name = tag_name(m.group(2), "", words)
        kind = re.sub(r"^[A-Za-z]+-", "", m.group(1))
        owner = next((row for row in items if row[0] <= m.start() < row[1]), None)
        if not name and owner:
            name = owner[2] or owner[3]
        add("input", name or "（未命名:" + kind + "）", input=kind,
            rules=validate_rules(m.group(2), "", owner[4] if owner else ""),
            prop=owner[3] if owner else "")
    for m in BUTTON_RE.finditer(tpl):
        names = words_in(m.group(3), words)
        # A button whose text is an i18n key that could not be resolved is
        # still a button the playbook has to click; it is named by the key
        # so the gap is visible, not hidden behind the component's name.
        key = I18N_CALL.search(m.group(3))
        add("button", names[0] if names else ("$t:" + key.group(1) if key else "（未命名的按钮）"),
            component=os.path.basename(rel))
    return out


def access_tokens(src: str, root: Path, rel: str) -> list[dict]:
    """Where access is decided in the template.

    `v-if="canSeeOps"` hides a block for a role: the condition is what a
    permission test has to exercise, so it is the token's text.
    """
    tpl = template_of(src)
    out: list[dict] = []
    seen: set[str] = set()
    for m in PERMISSION_RE.finditer(tpl):
        expr = " ".join(m.group(1).split())
        if len(expr) > 80 or not re.search(r"[A-Za-z]{3,}", expr):
            continue
        if not PERMISSION_WORDS.search(expr):
            continue
        # `editing`, `hasActiveFilters` are display state: one word that
        # happens to match is not a permission. A permission is a call
        # (`canManage()`), a comparison (`item.role ===`), or an expression
        # with an operator in it.
        if re.fullmatch(r"[A-Za-z_$][\w$]*", expr):
            continue
        if expr in seen:
            continue
        seen.add(expr)
        out.append({
            "id": "", "text": expr, "kind": "access", "page": rel, "view": rel,
            "required": False, "wave": "", "writes": False, "api": "",
        })
    return out


def merge_prior_backfill(tokens: list[dict], prior_path: Path | None) -> list[dict]:
    """Carry a previous inventory's wave/required/writes/api onto the rescan.

    ui.fix_deposit backfills wave/required by hand after a fix; the rescan
    used to reset those to blank, and the only thing standing between the
    backfill and the loss was a prose rule in idev-verifier.md. A token is
    the same surface when kind, text and view all match — the view keeps
    two same-named dialogs on different pages apart. A prior token whose
    view no longer exists is dropped with the page it went with: that
    surface is gone, its wave assignment should go too.
    """
    if prior_path is None or not prior_path.is_file():
        return tokens
    try:
        prior = json.loads(prior_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return tokens
    carried: dict[tuple[str, str, str], dict] = {}
    for row in (prior.get("tokens") or []):
        if not isinstance(row, dict):
            continue
        backfill = {key: row.get(key) for key in ("wave", "required", "writes", "api")
                    if row.get(key) not in (None, "", False)}
        if backfill:
            carried[(str(row.get("kind") or ""), str(row.get("text") or ""), str(row.get("view") or ""))] = backfill
    if not carried:
        return tokens
    for row in tokens:
        hit = carried.get((str(row.get("kind") or ""), str(row.get("text") or ""), str(row.get("view") or "")))
        if hit:
            row.update(hit)
    return tokens


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--root", required=True, help="frontend package root")
    p.add_argument("--out", default="-", help="inventory json path or -")
    p.add_argument("--product", default="")
    p.add_argument("--all", action="store_true",
                   help="mark every dialog, form, input, button and access rule required")
    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    views = iter_views(root)
    words = i18n_map(root)
    tokens: list[dict] = []
    pages = []

    def structural(path: Path) -> list[dict]:
        src = path.read_text(encoding="utf-8", errors="replace")
        rel = str(path.relative_to(root))
        rows = structural_tokens(src, root, rel, words) + access_tokens(src, root, rel)
        if args.all:
            for row in rows:
                row["required"] = True
        return rows

    for view in views:
        rel = str(view.relative_to(root))
        pages.append({"id": view.stem, "path": "", "view": rel})
        tokens.extend(scan_file(view, root))
        tokens.extend(structural(view))
    # Every .vue file, not only the ones under views/: a dialog that is its
    # own component is no less a dialog.
    for path in sorted(root.rglob("*.vue")):
        if path not in views and "node_modules" not in path.parts:
            tokens.extend(structural(path))
    for loc in iter_i18n(root):
        tokens.extend(scan_file(loc, root))
    doc = {
        "product": args.product or root.name,
        "root": str(root),
        "pages": pages,
        "tokens": merge_prior_backfill(tokens, Path(args.out) if args.out != "-" else None),
    }
    text = json.dumps(doc, ensure_ascii=False, indent=2)
    if args.out == "-":
        print(text)
    else:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {out} pages={len(pages)} tokens={len(tokens)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

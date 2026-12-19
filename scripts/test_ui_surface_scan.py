#!/usr/bin/env python3
"""ui-surface-scan.py: what the inventory names, and that it names it by what
the user sees.

The first version of the scan produced 1499 tokens on kafka-project and not
one of them was a dialog, a form or a button. The cases here are the shapes
that were got wrong while adding them:

- an i18n file is a nested object and the same leaf repeats (`title` alone
  is 24 strings on kafka): the key is resolved by its whole path
- `:title="$t('a.b')"` holds quotes inside quotes
- an input is named by the FormItem it sits in, not by its type
- a permission is the `v-if` that hides a block, and `v-if="editing"` is
  not one
- `--all` marks the five kinds required and leaves text labels alone

    python3 scripts/test_ui_surface_scan.py
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("uss", HERE / "ui-surface-scan.py")
uss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(uss)

VIEW = """<template>
  <div>
    <Modal v-model="visible" :title="$t('kafkaInstance_I18N.detail.consumerGroup.modal.create.title')" :mask-closable="false" @on-cancel="close">
      <Form ref="form" :model="form" :rules="ruleValidate">
        <FormItem :label="$t('kafkaInstance_I18N.detail.consumerGroup.modal.create.groupName')" prop="groupName" required>
          <Input v-model="form.groupName" placeholder="$t('kafkaInstance_I18N.groupNamePlaceholder')" />
        </FormItem>
        <FormItem :label="$t('kafkaInstance_I18N.detail.consumerGroup.modal.create.app')" prop="app">
          <Select v-model="form.app" />
        </FormItem>
        <FormItem label="保留位点" prop="offset">
          <InputNumber v-model="form.offset" :min="0" :max="offsetMax" />
        </FormItem>
      </Form>
      <Button type="primary" :loading="submitting" @click="submit">{{ $t('kafkaInstance_I18N.create') }}</Button>
      <Button @click="close">{{ $t('kafkaInstance_I18N.cancel') }}</Button>
    </Modal>
    <Modal :title="diagnoseTitle">
      <p>这里的字不是标题</p>
    </Modal>
    <div v-if="canSeeOps && item.ticket">
      <Button size="small" @click="openTicket">打开工单</Button>
    </div>
    <div v-if="editing">
      <Input v-model="draft" />
    </div>
  </div>
</template>
"""

I18N = """export default {
  kafkaInstance_I18N: {
    home: { title: '首页' },
    create: '创建',
    cancel: '取消',
    groupNamePlaceholder: '请输入消费组名称',
    detail: {
      consumerGroup: {
        modal: {
          create: { title: '创建消费者组', groupName: '消费组名称', app: '关联应用' },
        },
      },
    },
  },
}
"""


def front_end(root: Path) -> Path:
    """A front end with one view and one zh-cn module, in the shape kafka uses."""
    package = root / "kafka-web" / "kafka-frontend"
    (package / "src" / "modules" / "instance" / "views").mkdir(parents=True)
    (package / "src" / "modules" / "instance" / "views" / "create-modal.vue").write_text(VIEW, encoding="utf-8")
    (package / "src" / "modules" / "instance" / "scripts" / "i18n").mkdir(parents=True)
    (package / "src" / "modules" / "instance" / "scripts" / "i18n" / "zh-cn.js").write_text(I18N, encoding="utf-8")
    return package


class Inventory(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = front_end(Path(tmp.name).resolve())
        self.out = Path(tmp.name).resolve() / "inventory.json"

    def scan(self, *more: str) -> dict:
        # argparse reads the program name first and takes no options after --
        argv = ["--root", str(self.root), "--out", str(self.out), *more]
        code = uss.main(argv)
        self.assertEqual(code, 0)
        return json.loads(self.out.read_text(encoding="utf-8"))

    def rows(self, doc: dict, kind: str) -> list[dict]:
        return [t for t in doc["tokens"] if t["kind"] == kind]

    def test_a_dialog_is_named_by_its_title_and_not_by_its_first_field(self) -> None:
        names = [t["text"] for t in self.rows(self.scan(), "dialog")]
        self.assertIn("创建消费者组", names)
        self.assertNotIn("消费组名称", names)
        self.assertIn("（标题取自 diagnoseTitle）", names)

    def test_the_same_leaf_in_two_places_is_told_apart(self) -> None:
        # `title` is '首页' under home and '创建消费者组' under the modal.
        dialog = next(t for t in self.rows(self.scan(), "dialog") if t["text"] == "创建消费者组")
        self.assertEqual(dialog["page"], "src/modules/instance/views/create-modal.vue")
        self.assertNotIn("首页", [t["text"] for t in self.rows(self.scan(), "dialog")])

    @unittest.skipUnless(shutil.which("node"), "node is needed to evaluate the i18n module")
    def test_an_i18n_key_is_resolved_by_its_whole_path(self) -> None:
        # `title` is '首页' under home and '创建消费者组' under the modal;
        # the leaf name alone cannot tell them apart.
        words = uss.i18n_map(self.root)
        self.assertEqual(words["kafkaInstance_I18N.detail.consumerGroup.modal.create.title"], "创建消费者组")
        self.assertEqual(uss.i18n_text("kafkaInstance_I18N.home.title", words), "首页")
        self.assertEqual(uss.i18n_text("kafkaInstance_I18N.detail.consumerGroup.modal.create.title", words), "创建消费者组")

    def test_an_input_is_named_by_the_form_item_it_sits_in(self) -> None:
        inputs = self.rows(self.scan(), "input")
        self.assertEqual([t["text"] for t in inputs],
                         ["请输入消费组名称", "关联应用", "保留位点", "（未命名:Input）"])

    def test_validation_rules_are_collected_from_the_item_and_the_input(self) -> None:
        rules = {t["text"]: t.get("rules", "") for t in self.rows(self.scan(), "input")}
        self.assertEqual(rules["请输入消费组名称"], "required")
        self.assertEqual(rules["关联应用"], "")
        # the values of :min and :max are what the rule is
        self.assertEqual(rules["保留位点"], "0,offsetMax")

    def test_a_form_carries_its_rules_binding(self) -> None:
        forms = self.rows(self.scan(), "form")
        self.assertEqual([t["text"] for t in forms], ["创建消费者组"])
        self.assertEqual(forms[0]["rules"], "ruleValidate")

    def test_a_button_is_named_by_its_text_and_writes(self) -> None:
        buttons = {t["text"]: t for t in self.rows(self.scan(), "button")}
        self.assertEqual(sorted(buttons), sorted(["取消", "创建", "打开工单"]))
        self.assertTrue(buttons["创建"]["writes"])
        self.assertTrue(buttons["打开工单"]["writes"])

    def test_a_permission_is_the_condition_that_hides_a_block(self) -> None:
        access = [t["text"] for t in self.rows(self.scan(), "access")]
        self.assertEqual(access, ["canSeeOps && item.ticket"])

    def test_nothing_is_required_unless_all_is_given(self) -> None:
        self.assertEqual(sum(1 for t in self.scan()["tokens"] if t["required"]), 0)
        doc = self.scan("--all")
        required = [t for t in doc["tokens"] if t["required"]]
        self.assertEqual(sorted({t["kind"] for t in required}),
                         ["access", "button", "dialog", "form", "input"])
        self.assertTrue(all(t["required"] for t in self.rows(doc, "dialog")))

    def test_a_component_dialog_outside_views_is_found_too(self) -> None:
        (self.root / "src" / "components").mkdir(parents=True)
        (self.root / "src" / "components" / "tag-modal.vue").write_text(
            '<template><Modal title="编辑标签"><Button @click="close">关闭</Button></Modal></template>\n', encoding="utf-8")
        rows = self.rows(self.scan(), "dialog")
        self.assertIn("编辑标签", [t["text"] for t in rows])

    def test_a_rescan_carries_the_prior_backfill(self) -> None:
        # ui.fix_deposit backfills wave/required by hand; a rescan must not
        # wipe it (2026-12-17: the merge was only a prose rule before).
        doc = self.scan()
        dialog = self.rows(doc, "dialog")[0]
        dialog["wave"] = "wave-99-regression"
        dialog["required"] = True
        dialog["api"] = "/v1/instance/x/topics"
        button = self.rows(doc, "button")[0]
        button["wave"] = "wave-04"
        gone = self.rows(doc, "text")[0]
        gone["wave"] = "wave-88-vanished"
        self.out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        again = self.scan()
        dialogs = self.rows(again, "dialog")
        self.assertEqual(dialogs[0]["wave"], "wave-99-regression")
        self.assertTrue(dialogs[0]["required"])
        self.assertEqual(dialogs[0]["api"], "/v1/instance/x/topics")
        self.assertEqual(self.rows(again, "button")[0]["wave"], "wave-04")
        # a token the rescan still finds keeps its backfill...
        self.assertTrue(any(t.get("wave") == "wave-88-vanished" for t in again["tokens"]))
        # ...and the rescan itself still emits blank fields for fresh tokens
        fresh = [t for t in again["tokens"] if t.get("wave") not in ("wave-99-regression", "wave-04", "wave-88-vanished")]
        self.assertTrue(all(not t.get("wave") for t in fresh))


if __name__ == "__main__":
    unittest.main()

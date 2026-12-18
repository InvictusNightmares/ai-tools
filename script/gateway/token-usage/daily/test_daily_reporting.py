"""Regression checks for multi-tenant team DB reporting and fail-closed SSH parsing."""
import contextlib
import csv
import io
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sub2api_daily_person_token_usage as usage


def db_row(
    key,
    person,
    owner="",
    *,
    email_prefix="",
    is_shared_key="0",
    **overrides,
):
    result = dict.fromkeys(usage.DB_USAGE_COLUMNS, "0")
    result.update(
        usage_date="2026-12-17",
        api_key_id=str(key),
        person_name=person,
        person_user_id=str(owner),
        email_prefix=email_prefix,
        is_shared_key=str(is_shared_key),
        key_name="我的密钥",
        models="gpt-6.3-astra",
        request_count="2",
        input_tokens="10",
        output_tokens="4",
        total_tokens="14",
        total_tokens_with_image="14",
        actual_cost="0.125",
    )
    result.update(overrides)
    return result


def row(
    key,
    person,
    owner="",
    *,
    team_key="wcan",
    business_group="研发-wcan",
    email_prefix="",
    is_shared_key="0",
    **overrides,
):
    result = db_row(
        key,
        person,
        owner,
        email_prefix=email_prefix,
        is_shared_key=is_shared_key,
        **overrides,
    )
    result["team_key"] = team_key
    result["business_group"] = business_group
    return result


def db_csv_text(rows=()):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=usage.DB_USAGE_COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def framed_output(server, rows_by_team=None):
    rows_by_team = rows_by_team or {}
    parts = []
    for team in server.team_databases:
        parts.append(f"{usage.MULTI_DB_BEGIN_PREFIX}{team.team_key}\n")
        parts.append(db_csv_text(rows_by_team.get(team.team_key, ())))
        parts.append(f"{usage.MULTI_DB_END_PREFIX}{team.team_key}\n")
    return "".join(parts)


class QueryBoundaryTests(unittest.TestCase):
    def query(self, stdout, returncode=0, server_key="west"):
        completed = subprocess.CompletedProcess([], returncode, stdout, "")
        with patch.object(usage.subprocess, "run", return_value=completed):
            return usage.query_server(usage.SERVERS[server_key], "echo test", 10)[1]

    def test_empty_stdout_is_not_zero_usage(self):
        with self.assertRaisesRegex(RuntimeError, "CSV 表头"):
            self.query("")

    def test_bastion_exit_zero_with_docker_error_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "CSV 表头"):
            self.query("Error response from daemon: No such container: team-gw-postgres\n")

    def test_missing_one_team_db_block_is_rejected(self):
        west = usage.SERVERS["west"]
        partial = (
            f"{usage.MULTI_DB_BEGIN_PREFIX}wcan\n"
            + db_csv_text()
            + f"{usage.MULTI_DB_END_PREFIX}wcan\n"
            + f"{usage.MULTI_DB_BEGIN_PREFIX}dpad\n"
            + db_csv_text()
            + f"{usage.MULTI_DB_END_PREFIX}dpad\n"
        )
        with self.assertRaisesRegex(RuntimeError, "ecube"):
            self.query(partial)

    def test_unclosed_team_block_is_rejected(self):
        truncated = f"{usage.MULTI_DB_BEGIN_PREFIX}wcan\n" + db_csv_text()
        with self.assertRaisesRegex(RuntimeError, "缺少结束标记"):
            self.query(truncated)

    def test_incomplete_header_inside_one_db_is_rejected(self):
        bad = (
            f"{usage.MULTI_DB_BEGIN_PREFIX}wcan\n"
            "usage_date,api_key_id\n"
            f"{usage.MULTI_DB_END_PREFIX}wcan\n"
        )
        with self.assertRaisesRegex(RuntimeError, "CSV 表头"):
            self.query(bad)

    def test_genuine_empty_day_across_all_team_dbs_is_valid(self):
        self.assertEqual(self.query(framed_output(usage.SERVERS["west"])), [])

    def test_valid_multi_db_rows_attach_team_and_preserve_cost(self):
        wcan_r = db_row(1, "陈志豪", 1, email_prefix="chenzhihao", key_name="代码,测试")
        ecube_r = db_row(1, "钟宇星", "", email_prefix="guhouquan", is_shared_key="1", key_name="钟宇星")
        stdout = framed_output(
            usage.SERVERS["west"],
            {"wcan": [wcan_r], "ecube": [ecube_r]},
        )
        parsed = self.query(stdout)
        self.assertEqual(len(parsed), 2)
        self.assertEqual((parsed[0]["team_key"], parsed[0]["business_group"]), ("wcan", "研发-wcan"))
        self.assertEqual((parsed[1]["team_key"], parsed[1]["business_group"]), ("ecube", "研发-ecube"))
        self.assertEqual(parsed[0]["key_name"], "代码,测试")
        self.assertEqual(parsed[1]["actual_cost"], "0.125")

    def test_truncated_row_is_rejected(self):
        bad = (
            f"{usage.MULTI_DB_BEGIN_PREFIX}wcan\n"
            + db_csv_text()
            + "2026-12-17,1\n"
            + f"{usage.MULTI_DB_END_PREFIX}wcan\n"
        )
        with self.assertRaisesRegex(RuntimeError, "CSV 行不完整"):
            self.query(bad)

    def test_extra_field_is_rejected(self):
        r = db_row(1, "陈志豪", 1, email_prefix="chenzhihao")
        bad = (
            f"{usage.MULTI_DB_BEGIN_PREFIX}wcan\n"
            + db_csv_text([r]).rstrip()
            + ",extra\n"
            + f"{usage.MULTI_DB_END_PREFIX}wcan\n"
        )
        with self.assertRaisesRegex(RuntimeError, "CSV 行不完整"):
            self.query(bad)

    def test_nonzero_exit_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "退出码 1"):
            self.query(framed_output(usage.SERVERS["west"]), returncode=1)

    def test_remote_script_never_queries_cn_model_pool(self):
        for server in usage.SERVERS.values():
            script = usage.build_usage_sql(
                "2026-12-17", "2026-12-17", "Asia/Shanghai", ["张成"], server=server, group_by_model=True
            )
            self.assertNotIn("cn_model_pool", script)
            self.assertNotIn("cn-model-pool", script)
            for team in server.team_databases:
                self.assertIn(f"-d {team.postgres_database}", script)


class IdentityTests(unittest.TestCase):
    def report(self, west=(), tokyo=(), aliases=None, excluded_people=("张成",)):
        results = {
            "west": (usage.SERVERS["west"], list(west)),
            "tokyo": (usage.SERVERS["tokyo"], list(tokyo)),
        }
        return usage.build_reports(
            results,
            {},
            set(usage.ALWAYS_EXCLUDED_GROUPS),
            excluded_people=set(excluded_people),
            name_aliases=aliases or {},
        )

    def test_same_key_id_in_different_team_dbs_does_not_collide(self):
        result = self.report([
            row(1, "陈志豪", 1, team_key="wcan", business_group="研发-wcan", email_prefix="chenzhihao"),
            row(1, "樊卓熙", 1, team_key="dpad", business_group="研发-dpad", email_prefix="fanzhuoxi"),
        ])
        west = next(r for r in result["summary"] if r["server"] == "美西")
        self.assertEqual(west["group_count"], 2)
        self.assertEqual(west["key_count"], 2)
        self.assertEqual(west["person_count"], 2)
        self.assertEqual(len(result["per_group"]), 2)
        self.assertEqual(result["unmapped"], [])

    def test_shared_key_merges_with_personal_account_in_same_group(self):
        result = self.report([
            row(4, "钟宇星", 4, team_key="ecube", business_group="研发-ecube", email_prefix="zhongyuxing"),
            row(3, "钟宇星", "", team_key="ecube", business_group="研发-ecube", email_prefix="guhouquan", is_shared_key="1", key_name="钟宇星"),
        ])
        self.assertEqual(len(result["per_person"]), 1)
        person = result["per_person"][0]
        self.assertEqual((person["business_group"], person["person_name"], person["key_count"]), ("研发-ecube", "钟宇星", 2))
        self.assertEqual(person["total_tokens"], 28)

    def test_shared_key_splits_teammates_under_one_admin_account(self):
        result = self.report(tokyo=[
            row(10, "夏雨雨", "", team_key="iot", business_group="嵌入式", email_prefix="liuxiaolong", is_shared_key="1", key_name="夏雨雨"),
            row(11, "王峰", "", team_key="iot", business_group="嵌入式", email_prefix="liuxiaolong", is_shared_key="1", key_name="王峰"),
        ])
        self.assertEqual(len(result["per_person"]), 2)
        self.assertEqual({p["person_name"] for p in result["per_person"]}, {"夏雨雨", "王峰"})

    def test_pinyin_aliases_beautify_and_merge_duplicate_accounts(self):
        aliases = {
            "jijie": "季杰",
            "jijie2": "季杰",
            "wangzhengyan": "王政彦",
            "wangzhenyan": "王政彦",
            "caominmin": "曹敏敏",
        }
        result = self.report(
            west=[
                row(4, "季杰", 4, team_key="wcan", business_group="研发-wcan", email_prefix="jijie"),
                row(17, "jijie2", 17, team_key="wcan", business_group="研发-wcan", email_prefix="jijie2"),
            ],
            tokyo=[
                row(1, "wangzhengyan", 1, team_key="ops", business_group="端边与运营", email_prefix="wangzhengyan"),
                row(21, "wangzhenyan", 21, team_key="ops", business_group="端边与运营", email_prefix="wangzhenyan"),
                row(16, "caominmin", 16, team_key="pm", business_group="产品", email_prefix="caominmin"),
                row(99, "newcomer01", 99, team_key="pm", business_group="产品", email_prefix="newcomer01"),
            ],
            aliases=aliases,
        )
        names = {(p["business_group"], p["person_name"]): p["key_count"] for p in result["per_person"]}
        self.assertEqual(names[("研发-wcan", "季杰")], 2)
        self.assertEqual(names[("端边与运营", "王政彦")], 2)
        self.assertEqual(names[("产品", "曹敏敏")], 1)
        self.assertEqual(names[("产品", "newcomer01")], 1)

    def test_different_native_cjk_accounts_with_same_name_are_not_merged(self):
        result = self.report([
            row(101, "同名用户", 11, team_key="wcan", business_group="研发-wcan", email_prefix="tongming1"),
            row(102, "同名用户", 12, team_key="wcan", business_group="研发-wcan", email_prefix="tongming2"),
        ])
        self.assertEqual(len(result["per_person"]), 2)
        west = next(r for r in result["summary"] if r["server"] == "美西")
        self.assertEqual(west["person_count"], 2)

    def test_excluded_person_by_chinese_name_or_email_alias(self):
        aliases = {"zhangcheng": "张成"}
        result = self.report(
            west=[
                row(1, "张成", 1, team_key="wcan", business_group="研发-wcan", email_prefix="zhangcheng"),
                row(2, "zhangcheng", 2, team_key="dpad", business_group="研发-dpad", email_prefix="zhangcheng"),
                row(3, "陈志豪", 3, team_key="wcan", business_group="研发-wcan", email_prefix="chenzhihao"),
            ],
            aliases=aliases,
        )
        self.assertEqual([p["person_name"] for p in result["per_person"]], ["陈志豪"])

    def test_totals_reconcile_between_key_person_group_and_server(self):
        result = self.report(
            west=[
                row(1, "陈志豪", 1, team_key="wcan", business_group="研发-wcan"),
                row(2, "陈志豪", 1, team_key="wcan", business_group="研发-wcan"),
                row(1, "樊卓熙", 1, team_key="dpad", business_group="研发-dpad"),
            ],
            tokyo=[
                row(1, "高飞", 1, team_key="bd", business_group="架构与大数据"),
            ],
        )
        for section in ["key_daily", "per_person", "per_group", "summary"]:
            self.assertEqual(sum(r["total_tokens"] for r in result[section]), 56)
            self.assertEqual(sum(r["actual_cost"] for r in result[section]), Decimal("0.500"))


class ModelSummaryTests(unittest.TestCase):
    def test_mixed_models_on_one_key_preserve_totals_and_identity(self):
        import email_daily_report as mail

        reports = usage.build_reports(
            {
                "west": (
                    usage.SERVERS["west"],
                    [
                        row(1, "甲", 11, models="gpt-6.3-astra"),
                        row(1, "甲", 11, models="openai/gpt-6.1-sol"),
                        row(1, "甲", 11, models="codex-auto-review"),
                        row(1, "甲", 11, models="anthropic/claude-sonnet-5"),
                        row(
                            1,
                            "甲",
                            11,
                            models="deepseek-flash",
                            request_count="1",
                            input_tokens="4",
                            output_tokens="6",
                            cache_read_tokens="3",
                            image_input_tokens="5",
                            total_tokens="13",
                            total_tokens_with_image="18",
                            actual_cost="0.075",
                        ),
                    ],
                )
            },
            {},
            set(usage.ALWAYS_EXCLUDED_GROUPS),
            excluded_people={"张成"},
        )
        models = mail.build_model_summary(reports["key_daily"])
        by_family = {item["model_family"]: item for item in models}
        self.assertEqual(set(by_family), {"GPT 系列", "DeepSeek"})
        self.assertEqual(by_family["GPT 系列"]["total_tokens"], 56)
        self.assertEqual(by_family["GPT 系列"]["request_count"], 8)
        self.assertEqual(by_family["GPT 系列"]["actual_cost"], Decimal("0.500"))
        self.assertEqual(by_family["DeepSeek"]["total_tokens_with_image"], 18)
        self.assertEqual(mail._sum_rows(models), mail._sum_rows(reports["summary"]))
        self.assertEqual(reports["summary"][0]["key_count"], 1)
        self.assertEqual(reports["summary"][0]["person_count"], 1)
        self.assertEqual(reports["per_person"][0]["total_tokens"], 69)

    def test_unknown_models_remain_in_the_reconciled_total(self):
        import email_daily_report as mail

        records = [
            {**row(1, "甲", models=""), "server": "美西", "business_group": "研发-wcan"},
            {**row(2, "乙", models="gemini-3-pro"), "server": "美西", "business_group": "研发-wcan"},
            {**row(3, "丙", models="deepseek/chat"), "server": "东京", "business_group": "测试"},
        ]
        models = mail.build_model_summary(records)
        self.assertEqual(mail._sum_rows(models), mail._sum_rows(records))
        west = next(item for item in models if item["server"] == "美西")
        self.assertEqual(west["model_family"], "其他")
        self.assertEqual(west["total_tokens"], 28)

    def test_incomplete_model_breakdown_stops_email_rendering(self):
        import email_daily_report as mail

        with tempfile.TemporaryDirectory() as directory:
            payload = {
                "summary": [{**row(1, "甲"), "server": "美西"}],
                "per_model": [],
            }
            with patch.object(mail, "_draw_table") as draw:
                with self.assertRaisesRegex(RuntimeError, "模型用量与节点总量不一致"):
                    mail.render_report_images(payload, Path(directory))
                draw.assert_not_called()


class SummaryDisplayTests(unittest.TestCase):
    def display(self, west_rows, tokyo_rows):
        import email_daily_report as mail

        reports = usage.build_reports(
            {
                "west": (usage.SERVERS["west"], west_rows),
                "tokyo": (usage.SERVERS["tokyo"], tokyo_rows),
            },
            {},
            set(usage.ALWAYS_EXCLUDED_GROUPS),
            excluded_people={"张成"},
        )
        per_model = mail.build_model_summary(reports["key_daily"])
        total = mail._sum_rows(reports["summary"])
        total.update({
            "server": "合计 / Total",
            "group_count": sum(
                int(item.get("group_count") or 0) for item in reports["summary"]
            ),
        })
        return mail._build_summary_display(reports["summary"], per_model, total)

    def test_grand_total_is_followed_by_gpt_and_deepseek_rows(self):
        display, total_row = self.display(
            [
                row(1, "甲", 11, team_key="wcan", business_group="研发-wcan", models="gpt-6.3-astra"),
                row(2, "乙", 12, team_key="ecube", business_group="研发-ecube", models="deepseek-flash"),
            ],
            [
                row(3, "丙", 13, team_key="bd", business_group="架构与大数据", models="openai/gpt-6.1-sol"),
                row(4, "丁", 14, team_key="qa", business_group="测试", models="deepseek-v4-pro"),
            ],
        )
        self.assertEqual(display[total_row]["model_family"], "全部")
        self.assertEqual(display[total_row]["server"], "合计 / Total")
        gpt = display[total_row + 1]
        deepseek = display[total_row + 2]
        self.assertEqual((gpt["model_family"], deepseek["model_family"]), ("GPT 系列", "DeepSeek"))
        self.assertEqual((gpt["server"], deepseek["server"]), ("", ""))
        self.assertEqual(
            gpt["total_tokens"] + deepseek["total_tokens"],
            display[total_row]["total_tokens"],
        )
        self.assertEqual(
            gpt["actual_cost"] + deepseek["actual_cost"],
            display[total_row]["actual_cost"],
        )

    def test_other_total_row_only_appears_when_models_are_unknown(self):
        display, total_row = self.display(
            [row(1, "甲", 11, models="gpt-6.3-astra")],
            [row(2, "乙", 12, team_key="qa", business_group="测试", models="gemini-3-pro")],
        )
        families = [item["model_family"] for item in display[total_row + 1:]]
        self.assertEqual(families, ["GPT 系列", "DeepSeek", "其他"])
        other = display[-1]
        self.assertEqual(
            other["total_tokens"],
            display[total_row]["total_tokens"] - display[total_row + 1]["total_tokens"],
        )


class EmailFailureTests(unittest.TestCase):
    def test_query_failure_never_renders_or_sends_mail(self):
        import email_daily_report as mail

        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(
                start_date="2026-12-17",
                end_date="2026-12-17",
                timezone="Asia/Shanghai",
                config_file=Path(directory) / "unused",
                test_recipient=None,
                test=False,
                mapping_file=Path(directory) / "unused",
                name_aliases_file=Path(directory) / "missing-aliases.csv",
                timeout_seconds=10,
                work_dir=Path(directory),
                dry_run=False,
            )
            with contextlib.ExitStack() as stack:
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                stack.enter_context(patch.object(mail, "parse_args", return_value=args))
                stack.enter_context(patch.object(mail, "load_email_config", return_value=object()))
                query = stack.enter_context(
                    patch.object(mail, "_query_with_retry", side_effect=RuntimeError("invalid CSV"))
                )
                render = stack.enter_context(patch.object(mail, "render_report_images"))
                send = stack.enter_context(patch.object(mail, "send_email"))
                self.assertEqual(mail.main(), 1)
                self.assertEqual(query.call_count, 2)
                render.assert_not_called()
                send.assert_not_called()
                west_script = next(c.args[1] for c in query.call_args_list if c.args[0].key == "west")
                tokyo_script = next(c.args[1] for c in query.call_args_list if c.args[0].key == "tokyo")
                self.assertIn("sub2api_wcan", west_script)
                self.assertIn("sub2api_dpad", west_script)
                self.assertIn("sub2api_ecube", west_script)
                self.assertIn("guhouquan", west_script)
                self.assertNotIn("cn_model_pool", west_script)
                for db in ("sub2api_bd", "sub2api_iot", "sub2api_pm", "sub2api_ops", "sub2api_qa"):
                    self.assertIn(db, tokyo_script)
                self.assertIn("liangbo01", tokyo_script)
                self.assertIn("liuxiaolong", tokyo_script)
                self.assertNotIn("cn_model_pool", tokyo_script)


if __name__ == "__main__":
    unittest.main()

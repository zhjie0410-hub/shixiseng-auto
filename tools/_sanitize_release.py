"""发布前去个人化：清掉包内的具体公司点名、空掉默认黑名单。

由 tools/build_release.ps1 调用：
    python tools/_sanitize_release.py <打包目录>
"""

import json
import pathlib
import sys


def main() -> int:
    if len(sys.argv) < 2:
        print("用法：python _sanitize_release.py <打包目录>")
        return 1
    dist = pathlib.Path(sys.argv[1])
    if not dist.is_dir():
        print(f"目录不存在：{dist}")
        return 1

    # 1) 默认配置里不点名具体公司
    config_py = dist / "shixiseng" / "config.py"
    text = config_py.read_text(encoding="utf-8")
    old = '        "red_flag_companies": ["万宝盛华", "外服", "FESCO", "任仕达", "科锐国际", "人瑞人才", "中智"],'
    new = (
        "        # 想警惕哪些公司自己填（人力资源服务商/外包公司名称），留空表示不启用\n"
        '        "red_flag_companies": [],'
    )
    if old in text:
        config_py.write_text(text.replace(old, new), encoding="utf-8")
        print("  · config.py：默认黑名单已置空")

    # 2) 测试用中性公司名
    test_py = dist / "tests" / "test_core.py"
    text = test_py.read_text(encoding="utf-8")
    if "万宝盛华" in text:
        text = text.replace("万宝盛华大中华", "某人力资源公司").replace("万宝盛华", "某人力资源公司")
        test_py.write_text(text, encoding="utf-8")
        print("  · test_core.py：公司名已中性化")

    # 3) 配置模板同样置空
    example = dist / "config.example.json"
    if example.exists():
        data = json.loads(example.read_text(encoding="utf-8"))
        if data.get("match", {}).get("red_flag_companies"):
            data["match"]["red_flag_companies"] = []
            example.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print("  · config.example.json：黑名单已置空")

    # 4) 概览生成器里的举例改成中性表述
    overview_py = dist / "tools" / "build_overview.py"
    if overview_py.exists():
        text = overview_py.read_text(encoding="utf-8")
        if "万宝盛华" in text:
            text = text.replace("（万宝盛华等", "（如人力资源服务商")
            text = text.replace("万宝盛华", "人力资源服务商")
            overview_py.write_text(text, encoding="utf-8")
            print("  · build_overview.py：举例已中性化")

    # 5) 说明文档里的黑名单改成占位
    doc = dist / "关键词与投递说明.md"
    if doc.exists():
        text = doc.read_text(encoding="utf-8")
        text = text.replace("- 公司黑名单：`飞未云科`、`万宝盛华`", "- 公司黑名单：`exclude_companies`（按需自填）")
        text = text.replace("`飞未云科`、`万宝盛华`", "（按需自填）")
        doc.write_text(text, encoding="utf-8")
        print("  · 关键词与投递说明.md：黑名单已改为占位")
    return 0


if __name__ == "__main__":
    sys.exit(main())

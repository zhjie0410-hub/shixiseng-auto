# 实习僧工具 · Agent 排查手册

> 给 AI Agent 用：出错时把本文件 + 一段报错日志丢给它，让它按流程定位。
> 也可以只复制文末的「排查提示词」。

---

## 零、排查提示词（复制这段给 agent）

```
你在排查 shixiseng-auto 这个项目的问题：实习僧自动搜索投递助手
（Python 纯标准库采集 + Playwright 只用于登录/投递，走站点内部接口投递）。

## 现在的现象
【贴报错信息 / 命令输出 / 日志最后 30 行】
【什么时候发生的：采集时 / 打分筛选时 / 登录时 / 投递时】

## 排查要求
1. 先做证据收集，不要一上来就改代码：
   - run.bat doctor                       （环境自检：Python / Playwright / 简历 / 数据库）
   - run.bat status                       （岗位池规模、结论分布、今日投递数）
   - python -m unittest discover -s tests （47 个离线测试，确认代码本身没坏）
   - 采集问题：run.bat collect --pages 1 --no-export
   - 筛选问题：run.bat rescore && run.bat list --verdict 推荐 --limit 10
   - 投递问题：run.bat apply --dry-run
2. 按分层判断，从上往下排，不要跳步：
   ① 网络层：能否直连实习僧（系统代理是最大的坑）
   ② 采集层：列表页是否拿到 20 条；详情页字段是否解析出来
   ③ 解析层：薪资/标题/天数是否被字体混淆成乱码
   ④ 打分层：分数是否合理、拦截原因是什么
   ⑤ 存储层：SQLite 是否可写、有没有锁
   ⑥ 投递层：登录态、简历分组、接口返回码
3. 每一步都要写清"执行了什么 / 看到什么 / 因此判断什么"，不要只给结论。
4. 找到原因再给方案，优先改配置（config.json），必须改代码时说明改哪一行、为什么。
5. 最后给回归验证步骤。

## 禁止事项
- 不要删除 data/jobs.db（岗位池与投递记录在里面）
- 不要删除 data/browser-profile/（登录态，删了要重新扫码）
- 不要调用 login 或 apply（这是敏感操作，我自己来）
- 不要调大 apply.max_per_day、不要调小 apply.min_delay_sec / max_delay_sec
- 不要修改 shixiseng/ 下的 .py（除非我明确要求改功能）
- 遇到验证码/风控提示，停下来告诉我，不要反复重试
```

---

## 一、先跑自检

```bat
run.bat doctor
run.bat status
python -m unittest discover -s tests
```

| 检查 | 正常表现 | 不正常时 |
|---|---|---|
| doctor | Python 版本、Playwright 已安装、简历存在、数据库路径 | 简历不存在 → 会自动从 `resume.example.md` 生成，去填内容 |
| status | 岗位总数 > 0、结论分布有推荐 | 全是 0 → 还没采集 |
| 单元测试 | `Ran 47 tests ... OK` | 有 FAIL → 代码被改坏了 |

---

## 二、症状索引

| 症状 | 跳到 |
|---|---|
| `WinError 10061 目标计算机积极拒绝` | [3.1](#31-网络请求被拒-winerror-10061) |
| 薪资/标题显示成怪字符 | [3.2](#32-薪资标题乱码) |
| 采集到 0 条 | [3.3](#33-采集到-0-条) |
| 采集到很多但推荐很少 | [3.4](#34-推荐很少) |
| 分数异常（满分/极低） | [3.5](#35-分数异常) |
| 投递全部失败 | [3.6](#36-投递失败) |
| 提示"附件简历不可投" | [3.7](#37-附件简历不可投) |
| 登录态总是过期 | [3.8](#38-登录态过期) |
| 报表导不出 / PermissionError | [3.9](#39-报表导不出) |

---

## 3.1 网络请求被拒 `WinError 10061`

**最常见的原因：Windows 系统代理指向了一个没启动的代理软件（如 Clash 的 127.0.0.1:7890）。**

**让 agent 执行**

```bat
:: 1. 看代理开关
reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable
reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer

:: 2. 看代理端口有没有在听（把 7890 换成实际端口）
netstat -ano | findstr 7890

:: 3. 直连测试（绕开代理）
python -c "import urllib.request,ssl;op=urllib.request.build_opener(urllib.request.ProxyHandler({}));print(op.open('https://www.shixiseng.com/interns',timeout=15).status)"
```

**判断**

| 现象 | 原因 | 修复 |
|---|---|---|
| ProxyEnable=1、端口没在听 | 代理软件没启动 | 启动代理软件，或关掉系统代理 |
| 直连返回 200 | 只是代理问题 | 确认 `config.json` 里 `network.bypass_proxy` 为 `true`（默认就是） |
| 直连也失败 | 真没网 / DNS | 检查网络，不要改代码 |

> 项目已内置绕过：`network.bypass_proxy: true` 时采集用 `ProxyHandler({})`，浏览器加 `--no-proxy-server`。

---

## 3.2 薪资/标题乱码

**这是站点的字体混淆，不是编码问题。**

实习僧把列表页的部分数字和汉字换成了私用区字符（HTML 里长这样：`&#xe88c;` `&#xf246;`）。
浏览器里能正常显示（因为加载了自定义字体），但抓 HTML 得到的是 PUA 码位。

**判断**

```bat
:: 抓一个详情页，看薪资字段是不是干净中文/数字
python -c "import sys;sys.path.insert(0,'.');from shixiseng.collector import HttpClient;from shixiseng import htmlsite;h=HttpClient(min_delay=1,max_delay=1);print(htmlsite.parse_detail(h.get('https://www.shixiseng.com/intern/inn_xxx')))"
```

| 现象 | 说明 | 修复 |
|---|---|---|
| 列表页薪资是 `\ue88c` 之类 | 正常现象 | **不要修列表页**，薪资一律以详情页为准（代码已这么做） |
| 详情页薪资也乱码 | 站点改版 | 需要更新 `site.py` 里的抽取规则 |
| 标题有乱码字 | 列表页标题被混淆 | 用详情页标题，或公司主页接口（明文） |

> 识别方法：把字符串按码位打印，落在 `U+E000`~`U+F8FF` 的就是 PUA 混淆字符。

---

## 3.3 采集到 0 条

**让 agent 执行**

```bat
run.bat collect --keyword 数据分析 --pages 1 --no-export
```

| 现象 | 原因 | 修复 |
|---|---|---|
| 报"网络请求失败" | 见 3.1 | 先修网络 |
| 报"检测到风控/验证" | 被限流 | 停一段时间，降低 `search.pages` |
| 列表页 0 条 | 关键词在该城市无结果 | 换关键词 / 把 `search.city` 改 `全国` |
| 列表页有 20 条但全"已存在" | 正常（都采过了） | 用 `--pages 2` 往后翻，或换关键词 |
| 详情抓不到 | `--max-details` 太小 | 调大 `--max-details` |

---

## 3.4 推荐很少

这是**筛选配置**问题。让 agent 把漏斗打出来：

```bat
run.bat list --verdict 跳过 --limit 30
```

看每条岗位的"拦截"和"理由"，统计哪种原因最多：

| 最多出现的拦截 | 调哪个配置 |
|---|---|
| 日薪下限低于… | `match.min_day_salary` / `match.salary_tolerance` |
| 日薪上限不到… | 同上；或 `match.salary_compare` 改 `max` |
| 标题不是目标方向 | `match.direction_words` 加词（注意还要加 `direction_exceptions`） |
| 岗位类型不符：运营/产品 | `match.exclude_roles` 删词，或加进 `strong_direction_words` |
| 关键词命中排除词 | `match.exclude_keywords` |
| 学历要求高于… | `profile.degree` |
| 岗位描述里没有可识别技能 | 正常（无法评估）→ `unknown_skills_watch` 控制结论 |

改完**不用重新采集**：

```bat
run.bat rescore
run.bat list --verdict 推荐
```

---

## 3.5 分数异常

| 现象 | 原因 | 排查 |
|---|---|---|
| 全部 100 分以上 | 加分项叠加（大厂 +6、薪资 +15…），**分数不封顶是设计如此** | 看"理由"里加了几项 |
| 某个技能词命中太多 | 同义词重复计分 | 检查 `match.skills` 权重（如 `power bi` 与 `powerbi` 应为同一权重并去重） |
| 全部低分 | 简历里技能词没抽到 | `run.bat doctor` 看"技能："那行有没有正常列出 |
| 明显该推荐的被跳过 | 硬性拦截 | `run.bat list --verdict 跳过` 看拦截原因 |

> 分数只是排序参考，**硬性拦截**才决定投不投。

---

## 3.6 投递失败

**让 agent 执行**

```bat
run.bat apply --dry-run
```

| 输出 | 原因 | 修复 |
|---|---|---|
| `未检测到登录` / 跳登录页 | 登录态失效 | 本人 `run.bat login` 扫码一次 |
| `没有可投的岗位` | 过滤后为空 | 见 3.4 |
| `附件简历不可投` | 见 3.7 | |
| `can_deliver: false` | 该岗位不收简历（已下线/招满） | 跳过，正常 |
| `code:100 但没有 deliver_uuid` | **不能算成功** | 代码已按"必须有 deliver_uuid 或投递成功"判定 |
| 连续失败 | 可能被限流 | 立刻停，隔几小时 |

> 验证是否真的投上了：`run.bat list --verdict 推荐` 看不到状态；去实习僧「我的投递」核实最可靠。

---

## 3.7 附件简历不可投

站点提示：`请完善中&英文简历后投递`。

- 原因：该岗位要求中英文简历都有，附件简历只有中文版
- 方案 A：补一份英文简历挂到账号上
- 方案 B：`config.json` 里 `apply.resume_fallback: true`，附件不可投时自动退到在线简历

---

## 3.8 登录态过期

| 原因 | 说明 |
|---|---|
| 强杀浏览器进程 | Cookie 可能没落盘，**这是最常见的**。让浏览器自然退出 |
| profile 被另一个进程占用 | 同时开了两个实例，`data/browser-profile` 锁冲突 |
| 站点主动失效 | 隔太久没用，需要重新扫码 |

```bat
run.bat login --wait 300
```

登录成功后程序会自动关浏览器，等它自己退，别用任务管理器结束。

---

## 3.9 报表导不出

`PermissionError: [WinError 32]` = **目标 xlsx 正被 Excel/WPS 打开**。

- 关掉那个文件再跑 `run.bat report`
- 或让报表换个名字（代码按时间戳命名，重跑一次即可）

---

## 四、Agent 排查的硬性规则

1. **先证据后改动**：至少要 `doctor` + `status` + 一次最小复现命令。
2. **先跑单元测试**：`python -m unittest discover -s tests`，47 个用例能立刻区分"代码坏了"还是"环境/配置问题"。
3. **一次只改一个配置**，改完 `run.bat rescore` 立即验证。
4. **不碰运行数据**：`data/jobs.db`、`data/browser-profile/`。
5. **不代跑投递**：`apply` 前必须人确认。
6. **不确定就问**：涉及清库、重新登录、放宽薪资门槛这类有副作用的操作。

---

## 五、让人帮你排查时，把这些贴出来

```
1. run.bat doctor 的完整输出
2. run.bat status 的输出
3. python -m unittest discover -s tests 的结果
4. 出错命令的完整输出（最后 30 行）
5. config.json 的内容（把个人信息删掉再贴）
6. 什么时候开始出问题的（改了哪个配置之后）
```

> **不要**贴 `data/browser-profile/`（等于交出登录态）、也不要贴 `resume.md`（含你的手机/邮箱）。

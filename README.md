# 实习僧自动搜索投递助手

按你的简历，自动搜索实习僧的实习岗位 → 打分排序 → 挑出值得投的 → 用你的浏览器账号投递。

以你给的那条搜索链接为默认起点：

```
https://www.shixiseng.com/interns?page=1&type=intern&keyword=数据分析&city=全国
```

---

## 它怎么工作

分三层，每层都可以单独跑：

| 层 | 做什么 | 需要登录 | 需要装包 |
|---|---|---|---|
| `collect` 采集 | 抓搜索列表 → 逐条打开详情 → 按简历打分 → 入库 | 不需要 | 不需要（纯标准库） |
| `list` / `report` 查看 | 终端查看、导出 Excel / CSV | 不需要 | 不需要 |
| `apply` 投递 | 打开岗位页 → 点"投个简历" → 处理弹窗 → 确认 | 需要 | 需要 Playwright |

去重、断点续跑、每日投递限额都记在本地 SQLite（`data/jobs.db`）里，重复运行不会重复投。

---

## 快速开始

**第 1 步：写简历**

`resume.md` 现在是你的真实简历（从 `张浩杰-实习简历-可实习六个月.pdf` 转过来的，已校对过段落）。
简历更新后可以用脚本重新转一次：

```bat
run.bat import-resume --pdf "路径\简历.pdf" --force
run.bat rescore
```

也支持直接把 `config.json` 里的 `resume.path` 指向 `.pdf` / `.docx`（需要 pypdf / python-docx），
但转成 `resume.md` 更好维护——可以顺手补上 PDF 里没写全的关键词。

**第 2 步：采集 + 打分**（不需要登录，也不需要装任何东西）

```bat
run.bat collect --pages 2
```

会打印每个岗位的分数、理由、拦截原因，并在 `data/` 下生成 Excel 报表。

**第 3 步：投递**（需要登录）

```bat
run.bat login          :: 打开浏览器，登录一次，登录态会保存
run.bat apply --confirm
```

`--confirm` 是逐条确认：每投一份都会把岗位打出来，你按 `y` 才真的投。
想先演练一遍、什么都不投，用：

```bat
run.bat apply --dry-run
```

---

## 命令一览

| 命令 | 作用 |
|---|---|
| `collect --pages 3` | 每个关键词抓 3 页（默认 2 页） |
| `collect --keyword 数据分析 --keyword 数据运营` | 临时换关键词 |
| `collect --max-details 20` | 本次最多打开 20 个详情页（控制请求量） |
| `collect --refresh` | 已采集过的岗位也重新打分（改过配置后用） |
| `apply --dry-run` | 只检查能不能投，不投 |
| `apply --confirm` | 逐条人工确认后投 |
| `apply --confirm --yes` | 逐条确认但自动回答 y（省去敲回车） |
| `apply --via api` | 走接口投递，不操作页面（默认） |
| `apply --via browser` | 回退到模拟点击页面 |
| `apply --auto --limit 5` | 自动投 5 份（需先在配置里打开 `apply.enabled`） |
| `list --verdict 推荐 --min-score 70` | 终端查看岗位池 |
| `report` | 导出 CSV + Excel |
| `rescore` | 用当前配置和简历重新打分，不重新抓页面（改了门槛/权重就用它） |
| `rescore --salary-compare max` | 临时按"上限达到 200"重算，看看会多出哪些 |
| `status` | 看采集 / 投递统计 |
| `inspect --job-id inn_xxx` | 打开岗位并打印投递弹窗的真实结构（页面改版时用） |
| `doctor` | 环境自检 |

> 想整体看一遍项目（文件树、全部源码、实测结果、打分说明），直接双击
> **`项目概览.html`** 用浏览器打开 —— 一个自包含页面，不联网、没有外部依赖。
> 代码改了以后重跑 `python tools/build_overview.py` 就会重新生成。

> 提示：本机 PATH 里的 `python` 指向了一个已删除的目录（`D:\Python2024`），
> 直接用 `python` 会报 "Unable to create process"。
> 用 `run.bat` 最省事；或者用完整路径
> `C:\Users\28693\AppData\Local\Programs\Python\Python313\python.exe -m shixiseng collect`。

---

## 打分怎么算

不是简单关键词命中，拆成两个能解释的维度：

**相关性（45%）** —— 这个岗位是不是我想找的方向
- 标题与 `match.target_titles` 的相似度（"数据分析实习生" 精确命中 → 满分）
- 岗位描述里出现几个目标方向词

**匹配度（55%）** —— 岗位要求的技能，我简历里覆盖了多少
- 按 `match.skills` 的权重加权，长词优先（`power bi` 不会被拆成 `power`）
- `sql` 不会误命中 `mysql`，`power bi` 和 `powerbi` 只算一次
- 岗位只写了一两个技能时做平滑处理，避免"信息越少分数越高"

**硬性拦截**（命中即"跳过"，不管分多高）
- 学历要求高于你（`profile.degree`，例如你是硕士，岗位要本科就放行）
- 城市不在 `match.cities` 里
- 标题不含 `match.direction_words` 任一方向词；或标题命中 `match.exclude_roles`（数据标注/运维/产品/运营…）
- 标题/公司名命中 `match.exclude_keywords`（销售、地推、中介…）；
  正文命中 `match.exclude_in_description`（电话销售这类"数据分析马甲岗"）
- 日薪达不到 `match.min_day_salary`（见下一条）、每周到岗天数过多、实习期过长
- 缺少 `match.must_have` 里的必需技能

### 日薪门槛怎么算

跟 BOSS 面板一致（`core/salary.py` 的 `passes()`）：**上限必须够到门槛，下限允许低 `salary_tolerance` 元**。
标准 200、容差 10：

| 薪资 | 结果 |
|---|---|
| 200-300/天 | 过 |
| 190-210/天 | 过（下限 190 ≥ 200-10） |
| 180-200/天 | 不过（下限 180 < 190） |
| 150-200/天 | 不过 |
| 150/天 | 不过（上限就没到 200） |

放宽：`run.bat rescore --salary-compare max` 只要求上限达到，不看下限；
也可以把 `salary_tolerance` 调大（比如 20 就能收 180-200 的岗）。

`"salary_unknown": "watch"` 时，薪资面议的岗位不会被一刀切掉，而是降级成 `观望`
（附一句"薪资面议，需自己确认"），你看过再决定要不要投。

结论分三档：`推荐`（够分、无拦截、薪资达标）/ `观望`（差一点或薪资面议或带风险词）/ `跳过`。
`apply` 默认只投 `推荐`；要连观望一起投加 `--include-watch`。

> 排除词只查标题/公司名，不查正文，也不查福利标签——"支持销售团队做看板"这种正文、
> 以及"补充医疗保险"这类标签，都不该把正经数据岗误杀。

### 筛选管线的设计来源：`D:\ds_files\boss\boss-auto`

这套规则不是我自己想的，是从你 BOSS 面板项目（`config.yaml` + `core/filter.py` + `core/scorer.py`）搬过来的，
键名尽量保持一致，两个项目可以对着改：

| BOSS 面板 | 这里 | 作用 |
|---|---|---|
| `job.exclude_roles` | `match.exclude_roles` | 标题排除：数据标注/采集/运维/前端/产品/运营/市场/销售… 46 个词 |
| `job.direction_words` | `match.direction_words` | **正向白名单**：标题必须含其一才收（数据分析/商业分析/经营分析…） |
| `job.scoring_exclude` | `match.direction_exceptions` | 例外放行：`数据产品`/`数据运营` 命中"产品""运营"也不杀 |
| `scoring.dirty_keywords` | `match.dirty_keywords` | 脏活扣分：纯取数 -12、取数 -8、搬运 -10、数据标注 -12、重复性 -8 |
| `scoring.big_company_names` | `match.big_company_names` | 大厂 +6（字节/腾讯/阿里/京东/美团/小红书…） |
| `scoring.salary_daily_bonus_*` | `match.salary_bonus_step/pts` | 日薪每超门槛 50 元 +5 分（越给越高，排前面） |
| `wrong_direction_keywords` | `match.wrong_direction_keywords` | JD 堆 C++/后端/分布式 说明跑偏：标题是数据方向就轻扣 5 分/个（上限 15），不是就判死 |
| `salary_min_daily_tolerance` | `match.salary_tolerance` | 日薪下限容差 10 元（200 标准 → 190-210 也收） |

两个刻意的差别：

- **`清洗` 没进脏活扣分**。你那边 -20 是对社招"只做清洗"的岗，实习岗做数据清洗是基本功，
  扣分不合理，所以只保留"纯取数/取数/搬运/数据标注/重复性"。
- **`保险` 从排除词里拿掉了**。保险/银行的数据岗是正经岗位，而且福利标签"补充医疗保险"
  会把整片岗位误伤（实测撞了 2 个）。保险销售靠 `exclude_roles` 的"销售"拦就够了。

### 招转培 / 销售马甲（硬排除，查全文）

| 配置项 | 里面的词 |
|---|---|
| `exclude_in_description` | **招转培**：岗前培训、培训费、学费、押金、保证金、内推费、付费内推、包就业、保offer、包过、包分配、先学后付<br>**销售马甲**：电话销售、地推销售、客户资源、话术、提成、底薪、成单、开单、拉新返佣、招商加盟 |
| `red_flags` | 外包/驻场/外派/劳务派遣；大小周/单休/996/两班倒/倒班/上六休一；人力资源服务/猎头 |
| `red_flag_companies` | 万宝盛华、外服/FESCO、任仕达、科锐国际、人瑞人才、中智（人力资源服务商，确认是否派驻） |

硬排除 = 直接"跳过"。风险词 = 每类扣 6 分并把"推荐"降成"观望"。
"不加班""双休"这类否定说法不会被误判（词前面出现"不/无/免"就跳过）。

> **实测：** 这批招转培/销售马甲词，在实习僧的 JD 里一次都没命中——实习僧的实习岗描述
> 比 BOSS 社招干净得多。真正有用的还是你面板里那套「方向白名单 + 岗位类型排除 + 脏活扣分」，
> 拿关键词"数据"实测：10 个岗位里 9 个被 `direction_words` / `exclude_roles` 干掉
> （数据开发、数据研发、数据应用工程师），只剩 1 个"数据科学实习生-TikTok"进推荐。

## 配置说明（`config.json`）

只写你想改的项就行，没写的用默认值。

```jsonc
{
  "search": {
    "keywords": ["数据分析", "商业分析"],  // 多个关键词逐个搜索
    "city": "全国",                        // 或 "北京" / "上海"
    "pages": 2                             // 每个关键词抓几页
  },
  "profile": {
    "degree": "硕士",                      // 用来卡学历要求
    "graduate_year": "2028",               // 打招呼语里会用
    "days_per_week": 5,
    "months": 6
  },
  "match": {
    "target_titles": ["数据分析", "商业分析", "经营分析"],
    "skills": { "sql": 5, "python": 5, "excel": 3 },   // 数字是权重
    "cities": [],                  // 留空=不限城市，填 ["北京","上海"] 就是只看这些
    "min_score": 55,               // 低于这个分不进候选
    "min_day_salary": 200,         // 日薪门槛，0=不限
    "salary_compare": "min",       // min=下限达到；max=上限达到
    "salary_unknown": "watch",     // 薪资面议：skip=跳过 / watch=转观望 / allow=放行
    "must_have": [],               // 填 ["sql"] 就是硬性要求岗位会 SQL
    "exclude_keywords": ["销售", "地推"]
  },
  "apply": {
    "enabled": false,              // 自动投递的总开关，默认关
    "max_per_run": 6,              // 一次最多投几份
    "max_per_day": 12,             // 一天最多投几份
    "min_delay_sec": 15,
    "max_delay_sec": 40,           // 两次投递之间随机等 15~40 秒
    "message": "您好，我是{graduate_year}届{degree}……"  // 打招呼语
  }
}
```

`match.skills` 决定了程序"认哪些技能"。你的简历里写了什么，就往这里加什么；
想突出某项技能，把权重调高（比如 `"python": 6`）。简历里没写的技能不要往里加，
否则"匹配度"会虚高，投出去也容易被问穿。

---

## 投递方式：走接口，不点页面（默认）

一开始是模拟点击，后来从真实点击里把接口抓出来了（`tools/capture_apply_api.py`，
用路由拦截 + 中止，能拿到完整请求而不真的投出去）。现在默认走接口，**不打开目标页面、不点任何按钮**：

```
GET  /proxy-prefix/new-deliver-api-host/api/deliver/v3.0/deliver/options?inuuid=inn_xxx
  → {"can_deliver":true, "days":5, "report_time":"1周内", "internship_time":"3-6个月",
     "resume":[{"group_uuid":"grp_xxx","stype":"online","resume_name":"在线简历","deliver_able":true},
               {"group_uuid":"grp_yyy","stype":"attach","resume_name":"附件简历","deliver_able":true}]}

POST /proxy-prefix/new-deliver-api-host/api/deliver/v3.0/deliver
  {"days":"5","group_uuid":"grp_yyy","internship_time":"3-6个月","inuuid":"inn_xxx",
   "report_time":"1周内","stype":"attach","position":"pc_default","act":"","deliver_type":null}
  → {"code":100,"msg":{"cont":"投递成功","deliver_uuid":"dlv_xxxx","res":1}}
```

几个踩出来的坑，都写在 `shixiseng/api_apply.py` 里：

- **`group_uuid` 不是公司 id，是简历分组 id**：在线简历一个、附件简历一个。所以要先 GET options 再 POST。
- **投哪份简历看 `stype`**：`attach`=附件简历（默认），`online`=在线简历。
- **`can_deliver` 不能用来判断"投过没有"**：实测投成功后它还是 `true`、按钮文案还是"投个简历"。
  唯一可靠的信号是详情页那个按钮的文字（`已投递` / `投个简历`），程序靠它去重。
- **只看 `code:100` 不够**：要看到 `deliver_uuid` 或"投递成功"字样才算成。
- **有些岗位要求中英文简历都有**（如哔哩哔哩），附件简历只有中文版就会被拒（`deliver_able:false`，
  提示"请完善中&英文简历后投递"）。这时要么补英文简历，要么把
  `apply.resume_fallback` 设成 `true` 自动退到在线简历。

请求仍然走浏览器上下文（`context.request`），这样自动带 Cookie、Referer 和 Chromium 的
TLS 指纹，比手搓 urllib 更像正常请求；但全程不做任何页面操作。

```bat
run.bat apply --dry-run --via api      :: 预检：能不能投、投哪份简历（不发送）
run.bat apply --confirm --via api      :: 正式投（逐条确认）
run.bat apply --confirm --yes --via api  :: 逐条确认但自动回答 y
run.bat apply --confirm --via browser  :: 回退到模拟点击（接口失效时用）
```

---

## 使用建议（也请务必看完）

1. **先小批量试。** 建议 `collect --pages 1 --max-details 5` 先看打分准不准，
   再调 `target_titles` 和 `skills`，最后才投递。
2. **别贪多。** 平台对批量投递有风控，配置里默认一次 6 份、一天 12 份、间隔 15~40 秒，
   都是刻意压低的。真实招聘里，投得准比投得多有用得多。
3. **自动投递是"半自动"更稳妥。** `--confirm` 模式下每一份你都能看到岗位、公司、薪资、
   匹配理由再决定，这比无人值守地群发简历靠谱，也更像你在认真找工作。
4. **遵守平台规则。** 这个工具只是把"你看页面 + 点投递"的手工动作自动化，
   用的是你自己的账号和你自己在浏览器里完成的登录。频繁、超量投递可能触发平台风控
   （限制投递、降权推荐），风险由使用者承担。遇到验证码就停下来人工处理，程序不会去绕过。
5. **简历里不要写你不想公开的信息。** 打招呼语会随投递一起发出去，先自己读一遍。

---

## 已知限制

- **列表页的薪资/天数被字体混淆了。** 站点把数字换成了自定义字体的私用区字符
  （`&#xe88c;` 这种），列表页直接读会得到乱码。程序的做法是：金额、每周天数、
  实习月数**一律从详情页读**（详情页是明文），读不到就记"未知"，绝不猜。
- **登录必须你来。** 短信 / 密码 / 扫码都得人工输入，程序只负责保存登录态
  （存在 `data/browser-profile/`，下次不用再登）。
- **投递弹窗的结构没有在你的账号下验证过。** 未登录时点"投个简历"只会弹登录框，
  所以投递确认这一步（选简历、打招呼语、确认按钮）是按 Element UI 的通用结构写的，
  并且在点不到确认按钮时会把现场截图和 HTML 存到 `data/apply-fail/`，状态记为"需要人工"。
  第一次用请务必带 `--confirm` 盯一遍。如果弹窗结构不一样，跑 `inspect` 把结构打出来，
  改 `shixiseng/site.py` 里的 `CONFIRM_TEXTS` / JS 选择器即可。
- **页面改版会让选择器失效。** 所有"页面长什么样"的知识都集中在 `shixiseng/site.py`
  和 `shixiseng/htmlsite.py` 两个文件里，改版时只改这两处。

---

## 目录结构

```
shixiseng-auto/
├─ run.bat                 一键入口
├─ setup.ps1               建 venv + 装依赖（投递功能需要）
├─ 项目概览.html             自包含的项目总览页（离线可看）
├─ config.json             你的配置
├─ resume.md               你的简历
├─ shixiseng/
│  ├─ cli.py               命令行
│  ├─ config.py            配置加载与校验
│  ├─ resume.py            简历读取、技能抽取
│  ├─ matcher.py           岗位模型 + 打分
│  ├─ site.py              站点适配：URL、JS 选择器、文本清洗
│  ├─ htmlsite.py          HTML → 结构化字段
│  ├─ minidom.py           极简 DOM（只用标准库）
│  ├─ collector.py         采集（urllib，零依赖）
│  ├─ applier.py           投递（Playwright）
│  ├─ humanize.py          随机停顿
│  ├─ store.py             SQLite：去重 + 投递记录
│  └─ reporter.py          Excel / CSV 报表
├─ tests/test_core.py      离线单元测试
├─ tools/build_overview.py 生成 项目概览.html
└─ data/                   数据库、报表、浏览器登录态
```

## 测试

```bat
.venv\Scripts\python -m unittest discover -s tests -v
```

20 个用例覆盖薪资/天数解析、HTML 抽取、技能匹配（含 `mysql` vs `sql` 这类坑）、
打分与拦截、数据库去重。全部离线，不联网、不用浏览器。

---

## 关键词与企业：三层筛选逻辑（2026-12 版）

整套规则分三层，每层管的东西不同：**采集看关键词 × 大厂，打分看方向与门槛，投递看特定方向的白名单公司。**

```
第 1 层  采集：8 个关键词 × 28 家大厂
第 2 层  打分：12 个方向词 − 48 个排除词 + 薪资 180 + 大厂门槛
第 3 层  投递：5 个"软方向"关键词 → 只投 6 家核心大厂
```

### 第 1 层：采集（关键词 ∩ 大厂）

搜索关键词（`search.keywords`，8 个）：

```
数据分析  数据科学  商业分析  策略运营  经营分析  策略分析  数据挖掘  数据运营
```

大厂名单（`match.big_company_names`，28 个，模糊匹配）：

```
字节跳动 字节 腾讯 阿里巴巴 阿里 美团 拼多多 京东 百度 网易 快手 滴滴
小红书 蚂蚁集团 华为 小米 bilibili 哔哩哔哩 携程 顺丰 中国平安 蚂蚁
shopee 希捷 得物 蔚来 NIO 识货
```

开关：`search.only_big_companies = true`

**规则**：关键词命中 **且** 公司属大厂 → 才抓详情、才入库。
小公司岗位（哪怕分数很高）在采集阶段就丢弃，节省请求。

```
✅ 字节「数据分析实习生」   → 入库
❌ 森域星禾「数据分析师」   → 丢弃（非大厂）
```

### 第 2 层：打分（四道门槛）

打分本身是纯规则计算（`matcher.score_job`，零网络、零 API Key）：

```
分数 = 100 × (0.45 × 相关性 + 0.55 × 匹配度) + 大厂加分 6 − 脏活扣分
相关性 = 0.75 × 标题相似度 + 0.25 × 方向词命中率
匹配度 = 带平滑的技能覆盖率（岗位要的技能 ÷ 简历里有的）
```

四道硬门槛，命中任一即 **跳过**：

| # | 门槛 | 规则 |
|---|---|---|
| ① | **大厂** | 公司 ∉ 28 家 → 跳过（`非目标大厂`） |
| ② | **方向白名单** | 标题必须含 12 个方向词之一：数据分析 商业分析 经营分析 数据运营 数据科学 数据挖掘 策略分析 数据产品 用户增长 统计 分析 策略运营 |
| ③ | **岗位类型排除** | 标题命中 48 个排除词之一 → 跳过（数据标注/审核/销售/运营/产品/数仓/战略/战略分析…） |
| ④ | **薪资** | 日薪下限 ≥ 200 − 20 = **180**；豁免公司：百度、小红书、字节跳动（滴滴不豁免） |

**豁免机制**（第 ③ 道的关键设计）：

```
命中排除词，但标题同时含「强方向词」（10 个）→ 保留
强方向词：数据分析 数据分析师 商业分析 经营分析 数据科学 数据挖掘
          数据运营 数据产品 策略分析 用户增长
例外：同时命中「硬排除词」（销售/地推/中介…）→ 不豁免
```

效果：

```
✅ 战略业务事业群-数据科学实习生  → 保留（"数据科学"豁免了"战略"）
❌ 战略分析实习生               → 跳过
✅ 策略运营实习生               → 保留（策略运营已不在排除词里）
❌ 销售数据分析                → 跳过（硬排除词不豁免）
```

判定输出：`跳过` / `观望`（薪资面议）/ `推荐`（无门槛且分数 ≥ 55）。

### 第 3 层：投递（5 个关键词 × 6 家公司）

配置项：`apply.keyword_company_whitelist`

| 关键词 | 允许的公司 |
|---|---|
| 经营分析 | 字节跳动、滴滴、快手、小红书、美团、京东 |
| 策略分析 | 同上 |
| 数据挖掘 | 同上 |
| 数据运营 | 同上 |
| 策略运营 | 同上 |
| 数据分析 / 数据科学 / 商业分析 | 不限公司（但仍需在 28 家内） |

**逻辑**：标题命中受限关键词 → 公司必须在对应白名单；未命中 → 放行。

设计动机：经营分析/策略运营这类"软方向"小公司岗位多、质量参差，
只留给核心大厂；数据分析/数据科学是硬方向，28 家内都值得投。

### 完整判断示例

| 岗位 | 第1层 | 第2层 | 第3层 | 结果 |
|---|---|---|---|---|
| 字节「经营分析 - 抖音生活服务」 | ✅ | ✅ | ✅ | 投 |
| 蔚来「经营分析实习生」 | ✅ | ✅ | ❌ 不在 6 家 | 跳过 |
| 蔚来「数据分析实习生」 | ✅ | ✅ | ✅ 定向不限 | 投 |
| 百度「数据挖掘与分析」 | ✅ | ✅ | ❌ 不在 6 家 | 跳过 |
| 小红书「交易策略中台经营分析」 | ✅ | ✅ | ✅ | 投 |
| 字节「战略分析实习生」 | ✅ | ❌ 战略 | — | 跳过 |
| 森域星禾「数据分析师」 | ❌ 非大厂 | — | — | 不入库 |

### 配置速查

| 配置项 | 作用 |
|---|---|
| `search.keywords` | 搜索关键词（8 个） |
| `search.only_big_companies` | 是否只留大厂（true） |
| `match.big_company_names` | 大厂名单（28 个，仅加分/放行，不限制方向） |
| `match.direction_words` | 方向白名单（12 个，硬门槛） |
| `match.strong_direction_words` | 强方向词（10 个，用于豁免排除词） |
| `match.exclude_roles` | 岗位类型排除（48 个） |
| `match.min_day_salary` + `salary_tolerance` | 薪资门槛 200−20=180 |
| `match.salary_exempt_companies` | 薪资豁免：百度、小红书、字节跳动 |
| `apply.keyword_company_whitelist` | 关键词 → 公司白名单（5 × 6） |

### 已知边界

- **复合标题会漏网**：「战略商业分析实习生」含"商业分析"→ 被豁免，仍会推荐（约 12 个）
- **公司名靠模糊匹配**：得物App / NIO蔚来 能命中「得物」「NIO」，但改名的公司需要更新名单
- **方向词表决定上限**：不在 12 个方向词里的岗位（如"用户研究"）永远进不来

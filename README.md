# 槐声社区配音工坊

工坊用这张工作台把本地对白和伴声交给下一班。录音员登记节目和录段来源，剪辑员回听并设置整段铺轨，校样员听固定整稿，带班人凭通过号交片。下一班凭原交片号播放签出的声音并查看出处。使用 Python 3.11 标准库、SQLite 和浏览器音频控件。

## 打开工作台

```sh
python3 -B -m seed_demo --db demo.sqlite3 --sample listenable
python3 -B -m delivery.server --db demo.sqlite3 --port 8765
```

打开 `http://127.0.0.1:8765/`。服务器只监听环回地址。也可直接用另一个数据库文件启动空工作台。

1. 在「录段」查看节目 `P` 的甲、乙、丙和固定伴声。先用播放器核对录段。甲和丙的声音相同，来源和录段号各自保留。上传时填写节目、来源，并选本地 WAV。
2. 打开 `P` 的工作稿。选择原声和伴声，填写从节目开头算的采样起点。保存后查看正式修订，再从修订页送整稿试听。工作稿继续修改时可以从原号读回该修订。
3. 在固定稿页播放整稿并查看削顶位置。到校样页填写退改意见，或为该稿办理通过。办理过的稿显示原决定。退改后可以回工作稿关掉伴声并送新稿，原伴声号和起点仍可用于恢复。
4. 从通过决定进入交片表单，提交固定稿号和核准号。签出后记录交片号。从「交片」可查已签交片。重新铺轨或重启同一数据库后，再按旧交片号核对声音、录段和核准。

演示初始化经上述业务接口签出一份旧成品。复跑初始化返回原演示交片号，保留已修改的工作稿和新增录段。对有业务数据且从未初始化演示的库，初始化会报告跳过。`samples/short.json` 是精确到单样值的短向量，`samples/listenable.json` 是按明确次数重复的可听样例。

## 声音与记录

上传用单声道、16,000 Hz、8 位整数 PCM WAV。样值是 WAV PCM 字节减 128 后的整数，输出 WAV 加回 128。上传要有完整非空帧。网页请求体上限为 8 MiB。每条录段从自身零位整段铺放，节目起点必须是非负整数，铺轨结束位置须可表示为 PCM WAV 长度。输出从节目轴零到最后启用轨的末端。轨道之外和关闭的伴声贡献零。每位先相加再将结果限于 [-100, 100]，只有总和值严格越界的采样号进入削顶清单。原声 [80, 70] 加伴声 [40] 得 [100, 70]，削顶位置只有 0。

原录段、正式修订、固定稿和首次校样决定按各自编号查询。每个节目只有一个现稿指针。收到旧表单时可直接看到现稿。交片清单和 WAV 一并签存，记录固定稿、正式修订、实际两条整段铺轨及原核准号。

## HTTP 接口

下表的 `id` 是正整数。表单操作成功后返回 303 和结果页地址。除上传外，POST 使用 UTF-8 `application/x-www-form-urlencoded`。读取成功返回 HTML 或 `audio/wav`。音频支持单段字节范围请求。

| 操作 | 路径和字段 | 业务结果 |
| --- | --- | --- |
| `ingest` | `POST /recordings`，multipart 字段 `program`、`source`、`wav` | 录段详情给出原录段号、来源及长度。空录段或格式错误返回 422。`GET /recordings?program=P` 查看节目目录。 |
| `source_play` | `GET /sources/{id}`，音频在 `/sources/{id}/audio` | 原录与来源。未知号返回 404。 |
| `draft` | `GET /draft?program=P`。`POST /draft` 字段 `program`、`seen`、`voice_id`、`voice_start`、`accompaniment_id`、`accompaniment_start`、`enabled` | `seen` 首次为空，之后填所见修订。伴声号可空。开关值为 `0` 或 `1`。旧所见返回 409，错误铺轨返回 422。`GET /revisions/{id}` 回看正式修订。 |
| 伴声开关 | `POST /accompaniment`，字段 `program`、`seen`、`enabled` | 按当前铺轨关闭或恢复伴声。无伴声返回 422，旧所见返回 409。 |
| `proof_mix` | `POST /proofs`，字段 `revision`。`GET /proofs/{id}` 和 `/proofs/{id}/audio` | 同一修订返回同一固定稿号、实际 WAV、原布局和削顶清单。未知修订或固定稿返回 404。 |
| `review_mix` | `GET /reviews` 或 `/reviews/{id}`。`POST /reviews/{id}`，字段 `kind`、`note` | `approve` 通过，`return` 退改且意见必填。`id` 是固定稿号。再次提交显示原决定，未知稿返回 404。 |
| `issue` | `GET /issue` 或 `POST /issue`，提交字段 `proof`、`approval` | 核准必须是所提交固定稿的通过决定。空核准、退改、未知核准和串稿返回 409。未知固定稿返回 404。 |
| `issue_patch` | `GET /issue/patch?old=1&new=2` | 交片页选两份同节目、同样值数的不同已签交片，下载只含变更声音、两版原号与 SHA-256 校验依据的补片。号码格式错 400，未知号 404，跨节目/不等长/同号 409。接班机办理见 HANDOFF.md。 |
| `lookup` | `GET /issues/{id}` 和 `/issues/{id}/audio` | 历史交片清单和当时签存的 WAV。未知交片号返回 404。 |

## 正常回归与演示

```sh
python3 -B check_project.py
python3 -B -m seed_demo --sample short
```

`check_project.py` 由运行控制台在项目物化时提供，执行 `tests` 包的完整回归。在没有控制台入口的源码导出件里，也可运行 `python3 -B -m unittest discover`。回归用环回 HTTP、临时数据库和同库重开检查录段、铺轨、试听、决定、拒签及历史领取。短样例演示在内存库实际签发，核对签存音频和出处后打印结果。

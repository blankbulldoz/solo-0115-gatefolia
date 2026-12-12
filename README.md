# 光闸谱 · Gatefolia

接收光学台架的离线门控时序。在浏览器复核逐拍状态和放行条件，把通过核验的原始字节连同可复算收条交给下一工位。

## 启动

需要 Python 3.10 或更高版本及可访问回环地址的浏览器。仅使用 Python 标准库，无须联网安装依赖。

```bash
python3 -m gatefolia
```

打开 `http://127.0.0.1:18515/`。页面会打开「梯脉」合成样件。可用 `--port` 换端口，用 `--database` 指定 SQLite 路径；默认写入 `var/gatefolia.sqlite3`。程序只监听回环地址。终端按 `Ctrl+C` 结束服务，已签收的原件和收条保留在数据库内。

## 走一次交接

1. 在「谱件收件」切换「梯脉」的边沿表和位平面，两代时轴应相同。试用「内层边界故障」查看实际字节偏移。被拒收后仍显示上一份通过件。
2. 在「读窗口」输入 `[4,11)`。闸 0 在第 4–6 拍开启，闸 1 在第 7–10 拍开启。
3. 将并开上限设为 1，暗隔设为 2。梯脉通过，齐亮在第 2 拍违反并开上限，贴边复开在第 8 拍违反暗隔。
4. 选择通过件，签收后可在交接记录下载原件和 JSON 收条。使用「复验交回件」提交这对文件。换成同谱的另一种表示仍会因原件摘要不同而拒收。

「转换表示」先复读新字节再提供下载。输入窗口越界、对照几何不符、原件损坏或资格不通过时，页面显示拒绝原因。现场异常可用样件选择中的截断、校验和错误、内层边界故障模拟。

## 异拍对读

「异拍对读」面向节拍相同、起点相差几拍的两份重复脉冲谱。提交对照谱件、搜索半径与异拍容差后，页面列出每个偏移的公共区拍数、异拍数、异拍比例、首差和可成立标记，公共区之外的未观察拍按两份原件分别标注。`triggers` 留空时是标定缺席的满候选场景：重复脉冲产生多个并列偏移，服务不确认任何一个。

演练 `python3 -m gatefolia.rehearsal align` 用同一对重复脉冲谱复演两轮：第一轮触发记录落在两件都有效看过的区间，伪并列被排除并确认真实偏移；第二轮只把记录移到其中一件的空尾，触发对真偏移落在未观察区，候选全部保留、不确认偏移，每个候选仍带各自公共区与首差。同流程还包含一次零偏移常规对读，并分别用两代原件复查拍号。`python3 -m gatefolia.rehearsal benchmark` 复核 8 路、各 65,536 拍、含零共 257 个偏移的整段对读在两秒内返回。

## 接口与复核

入口均以 `/gatefolia/v1/` 开头。`GET sample/ladder?version=2` 获取二进制样件，其他样件为 `together` 和 `close-return`。`fault` 可取 `short`、`bad-crc` 或 `inner`。`GET register` 查看最近 30 张收条，可加 `wave_id` 筛选。`GET original/<packet_id>` 与 `GET receipt/<receipt_id>` 取回已存原件和收条。`GET ready` 用于同机就绪探测。

JSON 操作走 `POST`，`packet` 是谱件的 Base64 字符串。`intake` 查验谱件，`scope` 加 `start` 和 `end` 读取半开区间，`compare` 加同样编码的 `reference` 对读，`align` 在 `reference` 之外再加整数 `span`（搜索半径，1–1024）、小数 `tolerance`（异拍比例容差 0–1）与可选的 `triggers` 数组（每条 `{tick, mask}` 独立触发观察）做异拍对读，`convert` 加数字 `version` 出件，`qualification` 和 `publish` 加整数 `parallel` 和 `dark` 计算资格或签收，`verify` 加 JSON 对象 `receipt` 复算回执。服务支持最大 65,536 拍，二进制输入上限 327,704 字节。位级格式及校验顺序见 [PROJECT_SPEC.md](PROJECT_SPEC.md)。

可以在 Python 中用 `Clock(lanes, tick_us, ticks)` 与 `Program(clock, wave)` 制备确定性的离线谱件。`wave` 是逐拍开闸位掩码的 `bytes`。例如 `bytes([0, 1, 1, 2, 0])` 表示两路五拍的开关状态。`gatefolia.codec.encode(program, 1)` 和 `encode(program, 2)` 生成两代可读的谱件。生产样件的具体开区间见 `gatefolia/sample_waves.py`。

```bash
python3 -m compileall -q gatefolia
python3 -m gatefolia.rehearsal all
```

演练为每项操作实际开启回环 HTTP 服务和独立的临时 SQLite 存档。输出展示成功行为和相应拒收，每项也可按 `.project-runtime.json` 中的命令单独运行。自动测试套件留待后续。

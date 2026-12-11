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

## 换拍出件（20 微秒 → 30 微秒）

下一工位只认 30 微秒拍长。在「换拍出件」面板填目标拍长、并开上限、最短暗隔、触发拍号与非触发边沿容差，选择查询方式后提交当前已查验谱件：

- **正式出件**：触发边沿与整段时长原样，非触发边沿在容差窗内重落拍格，返回按所选代别编码、可独立读回的成品，并列出逐条边沿从原件到目标件的物理时刻账。
- **只查触发边沿**：不制件，单独核对每条触发边沿的源时刻与目标时刻（零位移）。
- **最近拍取整对照**：演示朴素取整如何越过暗隔限制，仅返回对照不发成品。
- 无可行放法时返回 422 和阻断依据，其中的源边沿坐标可回到原件定位；页面保留上一份通过件，可用同一入口再交一份可行件。

```bash
python3 -m gatefolia.rehearsal handover          # 两代源件各走一次：先阻断、后可行
python3 -m gatefolia.rehearsal handover-stress   # 8 路 65,536 拍与 512 容差边沿，2 秒时限
```

## 接口与复核

入口均以 `/gatefolia/v1/` 开头。`GET sample/ladder?version=2` 获取二进制样件，其他样件为 `together` 和 `close-return`。`fault` 可取 `short`、`bad-crc` 或 `inner`。`GET register` 查看最近 30 张收条，可加 `wave_id` 筛选。`GET original/<packet_id>` 与 `GET receipt/<receipt_id>` 取回已存原件和收条。`GET ready` 用于同机就绪探测。

JSON 操作走 `POST`，`packet` 是谱件的 Base64 字符串。`intake` 查验谱件，`scope` 加 `start` 和 `end` 读取半开区间，`compare` 加同样编码的 `reference` 对读，`convert` 加数字 `version` 出件，`qualification` 和 `publish` 加整数 `parallel` 和 `dark` 计算资格或签收，`verify` 加 JSON 对象 `receipt` 复算回执。`handover` 加 `target_tick_us`、`parallel`、`dark`、`triggers`、`tolerances` 与 `probe`（`full`、`triggers`、`nearest`）换拍出件，无解以 422 返回带源边沿定位的 `block`。服务支持最大 65,536 拍，二进制输入上限 327,704 字节。位级格式及校验顺序见 [PROJECT_SPEC.md](PROJECT_SPEC.md)。

可以在 Python 中用 `Clock(lanes, tick_us, ticks)` 与 `Program(clock, wave)` 制备确定性的离线谱件。`wave` 是逐拍开闸位掩码的 `bytes`。例如 `bytes([0, 1, 1, 2, 0])` 表示两路五拍的开关状态。`gatefolia.codec.encode(program, 1)` 和 `encode(program, 2)` 生成两代可读的谱件。生产样件的具体开区间见 `gatefolia/sample_waves.py`。

```bash
python3 -m compileall -q gatefolia
python3 -m gatefolia.rehearsal all
```

演练为每项操作实际开启回环 HTTP 服务和独立的临时 SQLite 存档。输出展示成功行为和相应拒收，每项也可按 `.project-runtime.json` 中的命令单独运行。自动测试套件留待后续。

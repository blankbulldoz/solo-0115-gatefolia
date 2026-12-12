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

## 分段回读对读

梯脉以外的 8 路 × 65,536 拍计划谱件用于回读台。打开「分段回读对读台」，选「完整两轮」可一次提交 32 段交错读回：采集机甲按正极性分段读全谱，采集机乙用相反极性从第 4,096 拍起交错补读。每段带原始起始拍号、来源读数编号、开闸极性和两幅平面（状态与有效位）；只有有效位为 1 的拍算实际看过，有效位为 0 的零留在待核格，不当成确认关闭。

三态图按路显示：吻合、确定偏离、仍待核，相反观测单列。每路详情给出首差拍号及当拍的原始读数、来源、段内偏移，以及首缺区段的前后相邻片段位置。

回读结论带版本号，存在待核、相反或偏离时不能签收。补采单有两种：带 `replaces` 的明确替换会整份退掉被替换的读数并按新片段重算；不带 `replaces` 的迟到片段只会叠加，不会解除冲突。按第 N 版重走会用当时存档的原片段重新计算，与存档证据逐字节比对。格式无效的片段被单独拒收，不影响已经通过的覆盖范围。

```bash
python3 -m gatefolia.rehearsal readback
```

## 接口与复核

入口均以 `/gatefolia/v1/` 开头。`GET sample/ladder?version=2` 获取二进制样件，其他样件为 `together` 和 `close-return`。`fault` 可取 `short`、`bad-crc` 或 `inner`。`GET register` 查看最近 30 张收条，可加 `wave_id` 筛选。`GET original/<packet_id>` 与 `GET receipt/<receipt_id>` 取回已存原件和收条。`GET ready` 用于同机就绪探测。

JSON 操作走 `POST`，`packet` 是谱件的 Base64 字符串。`intake` 查验谱件，`scope` 加 `start` 和 `end` 读取半开区间，`compare` 加同样编码的 `reference` 对读，`convert` 加数字 `version` 出件，`qualification` 和 `publish` 加整数 `parallel` 和 `dark` 计算资格或签收，`verify` 加 JSON 对象 `receipt` 复算回执。

回读台走 `POST readback`，加 `readback` 编号和 `segments` 分段数组；补采再加整数 `revision` 指出依据的结论版本。`POST readback-signoff` 在同一事务里复核结论并签发收条，`POST readback-replay` 用存档片段重走任一版本。`GET readback/<编号>?revision=N` 读回结论，`GET readback-sample/<样式>` 取 `campaign`、`disputed`、`late`、`replacement` 四种回读单及对应计划谱件。每段每路每平面不超过 8,192 字节。服务支持最大 65,536 拍，二进制输入上限 327,704 字节。位级格式及校验顺序见 [PROJECT_SPEC.md](PROJECT_SPEC.md)。

可以在 Python 中用 `Clock(lanes, tick_us, ticks)` 与 `Program(clock, wave)` 制备确定性的离线谱件。`wave` 是逐拍开闸位掩码的 `bytes`。例如 `bytes([0, 1, 1, 2, 0])` 表示两路五拍的开关状态。`gatefolia.codec.encode(program, 1)` 和 `encode(program, 2)` 生成两代可读的谱件。生产样件的具体开区间见 `gatefolia/sample_waves.py`。

```bash
python3 -m compileall -q gatefolia
python3 -m gatefolia.rehearsal all
```

演练为每项操作实际开启回环 HTTP 服务和独立的临时 SQLite 存档。输出展示成功行为和相应拒收，每项也可按 `.project-runtime.json` 中的命令单独运行。自动测试套件留待后续。

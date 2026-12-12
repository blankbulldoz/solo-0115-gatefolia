# 光闸谱 GFOL 离线交换包 · 交接说明

本包给自行编写谱件读入器的工位使用。所有样件均为合成数据，可从协议说明重建，
不依赖本工位现存的任何数据库或服务。仅需 Python 3.10+ 标准库。

## 一次操作交给对方

```bash
tar -xzf gatefolia-offline-kit.tar.gz
python3 -I gfkit.py verify kit          # 复核全部黄金字节、拒收偏移与收条隔离
```

在一个空目录里连续重建两次，字节与清单必须完全一致：

```bash
python3 -I gfkit.py build run-a/kit
python3 -I gfkit.py build run-b/kit
diff -r run-a/kit run-b/kit             # 无输出即确定性通过
```

`build` 同时在输出目录旁生成 `kit.tar.gz`（归档内文件 mtime/属主已固定，可重复字节）。

## 目录内容

| 文件 | 作用 |
|---|---|
| `gfkit.py` | 唯一入口脚本：`build` 重建、`verify` 复核、`print` 重算清单。内置与工位同构的包络、V1 边沿表、V2 位平面编解码与拒收判定 |
| `PROTOCOL.md` | 字节级协议重述与逐字段手核步骤（含 CRC、位平面、拒收偏移定位规则） |
| `HEXDUMP.md` | 四个黄金件的偏移注释十六进制图与逐拍时轴表 |
| `kit/*.gfs` | 4 个黄金样件 + 5 个坏样件的原始字节 |
| `kit/expected.json` | 机器可比对的预期清单：长度、sha256、CRC、逐拍掩码、拒收码/偏移、收条隔离结果 |
| `kit/hexdump-annotated.txt` | 带偏移注释的十六进制图（随 build 重新生成） |

## 样件设计要点

- **interleave17**：8 路 17 拍，单拍 500 µs。仅第 1 路（bit0）与第 8 路（bit7）交错开启；
  第 4 拍两路同拍切换（同拍换闸，V1 单条边沿掩码 `0x81` 同时改两路）；
  第 1 路末段 13–16 拍到谱外、第 8 路止于 12 拍，形成 17 拍未对齐尾。
- **empty**：8 路 9 拍全程关闭。V1 为**空正文**（零条边沿，body 长度 0）；
  V2 仍保留 8×2 字节完整全零位平面。
- 每个波形各留 **V1 与 V2 两个黄金件**，二者 `wave_id` 相同、逐拍状态独立核出一致。

## 坏样件与拒收偏移（零基）

| 文件 | 构造 | 预期拒收 `code@offset` |
|---|---|---|
| `F1-inner-overrun-crc-ok.gfs` | V1 首条边沿拍号改 17（越界），CRC 重算正确 | `edge_order@20` |
| `F2-inner-overrun-crc-bad.gfs` | 与 F1 **同一处内层越界**，CRC 保留旧值（外层错误） | `checksum@45` |
| `F3-truncated.gfs` | V2 黄金件截去末尾 2 字节 | `truncated@46` |
| `F4-trailing.gfs` | V2 黄金件尾接 1 字节 `0x5a` | `trailing@48` |
| `F5-plane-pad-bits.gfs` | V2 第一路末字节置 `0x80`（未用尾位非零），CRC 正确 | `pad_bits@21` |

F1/F2 是关键对照：内层字节完全相同，仅尾部 CRC 不同。
外层校验正确时错误透传到内层（`edge_order@20`，定位越界记录拍号）；
外层校验错误时按校验顺序停在 CRC 字段（`checksum@45`，即 `20+25`），不承诺内层正确性。

## 拒收不产生交接记录

`expected.json` 的 `receipt_isolation` 用独立的内存 SQLite 复现工位签收边界：
只有外层与内层都通过的件才在同一事务写入原件与收条；5 个坏件全部在写库前拒收，
结果为 `rows_packets=4, rows_receipts=4, refused_left_no_record=true`，
`leaked_prefix=[]` 表示没有任何拒收摘要出现在存档中。

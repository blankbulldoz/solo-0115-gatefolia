#!/usr/bin/env bash
# 一键生成离线交换归档：空目录重建两遍 -> 逐字节比对 -> 复核 -> 打包。
# 仅依赖 python3（标准库）与常见 tar/gzip；不联网、不读工位数据库。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

python3 -I "$HERE/gfkit.py" build "$WORK/run-a/kit"
python3 -I "$HERE/gfkit.py" build "$WORK/run-b/kit"

echo '== 确定性比对（无输出即一致） =='
diff -r "$WORK/run-a/kit" "$WORK/run-b/kit"
cmp "$WORK/run-a/kit.tar.gz" "$WORK/run-b/kit.tar.gz"

echo '== 复核黄金件 / 拒收偏移 / 收条隔离 =='
python3 -I "$HERE/gfkit.py" verify "$WORK/run-a/kit"

STAGE="$WORK/stage/gatefolia-offline-kit"
mkdir -p "$STAGE"
cp "$HERE/gfkit.py" "$HERE/README.md" "$HERE/PROTOCOL.md" "$HERE/HEXDUMP.md" "$STAGE/"
cp -R "$WORK/run-a/kit" "$STAGE/kit"

OUT="$HERE/gatefolia-offline-kit.tar.gz"
rm -f "$OUT"
tar --sort=name --owner=0 --group=0 --numeric-owner \
    --format=ustar -C "$WORK/stage" -czf "$OUT" gatefolia-offline-kit
SIZE="$(wc -c < "$OUT")"
echo "== 归档: $OUT ($SIZE 字节, 上限 32768) =="
test "$SIZE" -le 32768
echo 'OK: 两遍字节与清单一致，归档在 32 KiB 内'

#!/usr/bin/env bash

set -euo pipefail

export TZ=Asia/Shanghai

# glob 无匹配时展开为空而不是保留字面量（update_log 与归档删除依赖此行为）
shopt -s nullglob

LOG_DIR="$(pwd)/logs"
DAILY_PATH="$(pwd)/daily"

DATE_1=$(date +"%Y%m%d")
DATE_2=$(date +"%Y-%m-%d")
DATETIME=$(date +"%Y-%m-%d %H:%M:%S")

DAILY_DAY_PATH="${DAILY_PATH}/${DATE_1}"

SUB_README_PATH="${DAILY_PATH}/README.md"

check_predeldomain() {
  if ! command -v predeldomain >/dev/null 2>&1; then
    echo "错误: 未找到 predeldomain 命令，请先安装 predeldomain（github.com/jetsung/predeldomain）" >&2
    exit 1
  fi
}

# .cn: 免密钥网页接口组合（腾讯云/西部数码/景安）并发查询；
# 批量查询不带 whois 平台，避免被 CNNIC 限流
check_cn_4_3() {
  predeldomain --length 4 --mode 3 --suffix cn --type text --platform qcloud,westxyz,zzidc -d 1
}

check_cn_3_1() {
  predeldomain --length 3 --mode 1 --suffix cn --type text --platform qcloud,westxyz,zzidc -d 1
}

# .top: RDAP(注册局官方数据) + 网页接口组合；
# 不单独使用注册局网页接口（每 IP 每小时 5 次、最小间隔 12 分钟）
check_top_4_3() {
  predeldomain --length 4 --mode 3 --suffix top --type text --platform rdap,westxyz,zzidc -d 1
}

check_top_3_1() {
  predeldomain --length 3 --mode 1 --suffix top --type text --platform rdap,westxyz,zzidc -d 1
}

update_today() {
  suffix="$1"

  TODAY_LOG="${suffix}_${DATE_2}.log"

  if [[ -f "$TODAY_LOG" ]]; then
    TARGET_FILE="${DAILY_DAY_PATH}.${suffix}.md"
    if [[ ! -f "$TARGET_FILE" ]]; then
      touch "$TARGET_FILE"
    fi

    {
      echo
      echo "## 今日可注册的 \`$suffix\`"
      echo ">"

      cat "$TODAY_LOG"
      echo
    } >>"$TARGET_FILE"
  fi
}

update_next() {
  suffix="$1"

  NEXT_LOG="${suffix}_${DATE_2}_next.log"
  if [[ -f "$NEXT_LOG" ]]; then
    TARGET_FILE="${DAILY_PATH}/next.${suffix}.md"
    if [[ ! -f "$TARGET_FILE" ]]; then
      touch "$TARGET_FILE"
    fi

    cat "$NEXT_LOG" >>"$TARGET_FILE"
    echo "" >>"$TARGET_FILE"
  fi
}

update_log() {
  # 给日志每行结尾补空格，保证 Markdown 渲染时逐行换行；无日志时直接跳过
  local log_files=(*.log)
  if [[ ${#log_files[@]} -eq 0 ]]; then
    return 0
  fi
  sed -i 's/$/   /' "${log_files[@]}"
}

# 收集每次查询的可注册结果（predeldomain 的 {suffix}_{日期}_available.log 会被下一次调用覆盖）
collect_available() {
  local suffix="$1"
  local src="${suffix}_${DATE_2}_available.log"
  local acc="${suffix}_${DATE_2}_available.tmp"

  if [[ -f "$src" ]]; then
    cat "$src" >> "$acc"
    rm -f "$src"
  fi
}

# 合并各模式的可注册结果，输出完整的 {suffix}_{日期}_available.log 供推送脚本读取
finalize_available() {
  local suffix tmp dst

  for suffix in cn top; do
    tmp="${suffix}_${DATE_2}_available.tmp"
    dst="${suffix}_${DATE_2}_available.log"
    if [[ -f "$tmp" ]]; then
      LC_ALL=C sort -u "$tmp" > "$dst"
      rm -f "$tmp"
    else
      : > "$dst"
    fi
  done
}

progress() {
  if [[ -d "$LOG_DIR" ]]; then
    rm -rf "$LOG_DIR"
  fi
  mkdir -p "$LOG_DIR"

  pushd "$LOG_DIR" >/dev/null 2>&1
  # 精确清理当日与 next 的旧结果，避免前缀通配误删其它文件
  rm -f "${DAILY_DAY_PATH}.md" "${DAILY_DAY_PATH}.cn.md" "${DAILY_DAY_PATH}.top.md"
  rm -f "${DAILY_PATH}/next.cn.md" "${DAILY_PATH}/next.top.md"

  check_cn_3_1
  collect_available "cn"
  update_log
  update_today "cn"
  update_next "cn"

  check_cn_4_3
  collect_available "cn"
  update_log
  update_today "cn"
  update_next "cn"

  check_top_3_1
  collect_available "top"
  update_log
  update_today "top"
  update_next "top"

  check_top_4_3
  collect_available "top"
  update_log
  update_today "top"
  update_next "top"

  finalize_available

  [[ -f "$DAILY_DAY_PATH.cn.md" ]] || touch "$DAILY_DAY_PATH.cn.md"
  [[ -f "$DAILY_DAY_PATH.top.md" ]] || touch "$DAILY_DAY_PATH.top.md"

  cat "$DAILY_DAY_PATH.cn.md" "$DAILY_DAY_PATH.top.md" >"$DAILY_DAY_PATH.md"
  cat "$DAILY_DAY_PATH.md" >>"$SUB_README_PATH"
  popd >/dev/null 2>&1

  local next_files=("${DAILY_PATH}"/next.*.md)
  if [[ ${#next_files[@]} -gt 0 ]]; then
    sed -i -e "/明天过期/c\## 明天过期\n>" \
      -e "/明天以后过期/c\## 明天以后过期\n>" "${next_files[@]}"
  fi

}

push_available() {
  local files=("${LOG_DIR}"/*_available.log)
  local status=0

  if [[ ${#files[@]} -eq 0 ]]; then
    echo "错误: 未找到可注册结果文件，请先运行 bash sync.sh generate" >&2
    exit 1
  fi

  python3 "$(pwd)/push.py" "${files[@]}" || status=$?
  python3 "$(pwd)/publish_wordpress.py" "$DATE_1" || status=$?

  return "$status"
}

# 归档上月 daily 数据：以 tag 是否存在作为"上月是否已清理"的判据
archive_last_month() {
  local last_month tag prefix
  last_month=$(date -d "$(date +"%Y-%m-01") -1 month" +%Y-%m)
  tag="${last_month/-/.}"
  prefix="${last_month/-/}"

  # tag 已成功创建并随提交推送，即视为上月已归档并清理，不再删除
  if git rev-parse -q --verify "refs/tags/${tag}" >/dev/null 2>&1; then
    echo "Tag ${tag} 已存在，上月（${last_month}）已归档并清理，跳过"
    return 0
  fi

  # 归档先于采集执行，工作区中的上月文件可能已被清理，故基于 HEAD 判断上月是否有数据
  if ! git ls-tree -r --name-only HEAD -- daily 2>/dev/null | grep -q "^daily/${prefix}[0-9][0-9]"; then
    echo "上月（${last_month}）在提交历史中无数据，跳过归档"
    return 0
  fi

  echo "正在将 ${last_month} 的 daily 数据归档为 tag ${tag} ..."
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    echo "[DRY_RUN] git tag -a ${tag}（打在 HEAD $(git rev-parse --short HEAD) 上）"
    echo "[DRY_RUN] 删除 daily/${prefix}??.md、daily/${prefix}??.cn.md、daily/${prefix}??.top.md"
    return 0
  fi

  git tag -a "$tag" -m "${last_month%-*}年${last_month#*-}月 daily 归档"

  # glob 必须置于引号之外才能展开：仅目录路径加引号，通配部分不加引号
  rm -f "${DAILY_PATH}/${prefix}"??.md \
    "${DAILY_PATH}/${prefix}"??.cn.md \
    "${DAILY_PATH}/${prefix}"??.top.md
}

usage() {
  cat <<'EOF'
用法: sync.sh [generate|archive|push]

  generate  采集并生成当日 daily 数据（默认）
  archive   将上月 daily 数据创建为 YYYY.MM tag 并删除上月文件（不提交、不推送）
  push      读取当日可注册结果并通过 ipush 推送，同时把当前任务生成的文章发布到 WordPress（未配置的渠道跳过）

环境变量:
  DRY_RUN=1  archive 仅打印将要执行的操作；push 仅打印将要发送的消息与文章预览
EOF
}

main() {
  local action="${1:-generate}"

  case "$action" in
    generate)
      check_predeldomain
      ;;
    archive)
      archive_last_month
      return 0
      ;;
    push)
      push_available || return 1
      return 0
      ;;
    *)
      usage >&2
      exit 2
      ;;
  esac

  if [[ -e "README.md" ]]; then
    rm "README.md"
  fi

  # 复制模板
  cp template.md "$SUB_README_PATH"
  ln -sf "daily/README.md" README.md

  # 更新时间
  sed -i "s#{DAY}#${DATE_2}#" "$SUB_README_PATH"
  sed -i "s#{lastmod}#${DATETIME}#" "$SUB_README_PATH"

  progress
}

main "$@"

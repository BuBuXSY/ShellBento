#!/bin/bash
# ====================================================
# 🧹 Nginx 构建残留清理脚本
# 配套 Auto_Upgrade_Nginx.sh v3.1
#
# 清理对象：
#   1. 残留编译目录  <root>/nginx-build.*        （默认保留 1 天内，防误删正在编译的）
#   2. 安装日志      /var/log/nginx_install_*.log （默认保留 30 天）
#   3. 二进制备份    /var/backups/nginx/nginx_*.bin（默认保留 90 天，各留最近 3 份保底）
#   4. 配置备份      /var/backups/nginx/nginx_*.conf / *_config.tar.gz（同上）
#   构建清单 manifest_*.txt 不删（体积小、是唯一的可复现凭据）
#
# 用法：nginx_build_gc.sh [--dry-run] [--quiet]
#   --dry-run  只打印将删什么，不真删
#   --quiet    无事可做时不输出（适合 cron）
#
# 可用环境变量覆盖：
#   NGINX_GC_BUILD_ROOT  编译目录根（默认 /var/tmp）
#   NGINX_GC_BUILD_DAYS  编译目录保留天数（默认 1）
#   NGINX_GC_LOG_DAYS    安装日志保留天数（默认 30）
#   NGINX_GC_BACKUP_DAYS 备份保留天数（默认 90）
#   NGINX_GC_BACKUP_KEEP 每类备份保底份数（默认 3，按时间倒序）
# ====================================================

set -uo pipefail

BUILD_ROOT="${NGINX_GC_BUILD_ROOT:-/var/tmp}"
BUILD_DAYS="${NGINX_GC_BUILD_DAYS:-1}"
LOG_DAYS="${NGINX_GC_LOG_DAYS:-30}"
BACKUP_DAYS="${NGINX_GC_BACKUP_DAYS:-90}"
BACKUP_KEEP="${NGINX_GC_BACKUP_KEEP:-3}"
BACKUP_DIR="/var/backups/nginx"
LOG_DIR="/var/log"

DRY_RUN=0
QUIET=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --quiet)   QUIET=1 ;;
        -h|--help) sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数: $arg" >&2; exit 2 ;;
    esac
done

REMOVED=0
FREED_KB=0
declare -a ACTIONS=()

say() { [[ "$QUIET" -eq 1 ]] || printf '%s\n' "$*"; }

free_kb() {
    LC_ALL=C du -sk "$1" 2>/dev/null | awk '{print $1}' || echo 0
}

remove_path() {
    local path=$1 kb
    kb=$(free_kb "$path")
    if [[ "$DRY_RUN" -eq 1 ]]; then
        ACTIONS+=("  [dry-run] 将删除 ${path}（$(numfmt --to=iec $((kb*1024)) 2>/dev/null || echo "${kb}KB")）")
    else
        if rm -rf -- "$path"; then
            ACTIONS+=("  ✓ 删除 ${path}（$(numfmt --to=iec $((kb*1024)) 2>/dev/null || echo "${kb}KB")）")
            REMOVED=$((REMOVED + 1))
            FREED_KB=$((FREED_KB + kb))
        else
            ACTIONS+=("  ✗ 删除失败 ${path}")
        fi
    fi
}

# ---- 1. 残留编译目录 ----
if [[ -d "$BUILD_ROOT" ]]; then
    while IFS= read -r d; do
        [[ -z "$d" ]] && continue
        remove_path "$d"
    done < <(find "$BUILD_ROOT" -maxdepth 1 -mindepth 1 -type d -name 'nginx-build.*' \
                -mtime +"$BUILD_DAYS" 2>/dev/null | sort)
fi

# ---- 2. 安装日志 ----
if [[ -d "$LOG_DIR" ]]; then
    while IFS= read -r f; do
        [[ -z "$f" ]] && continue
        remove_path "$f"
    done < <(find "$LOG_DIR" -maxdepth 1 -type f -name 'nginx_install_*.log' \
                -mtime +"$LOG_DAYS" 2>/dev/null | sort)
fi

# ---- 3/4. 备份（超期 + 超出保底份数才删）----
prune_backups() {
    local pattern=$1 label=$2
    local -a files=()
    while IFS= read -r f; do
        [[ -z "$f" ]] && continue
        files+=("$f")
    done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name "$pattern" 2>/dev/null \
                -printf '%T@ %p\n' | sort -rn | awk '{print $2}')

    local idx=0 f
    for f in "${files[@]}"; do
        idx=$((idx + 1))
        # 前 $BACKUP_KEEP 份无条件保留
        [[ "$idx" -le "$BACKUP_KEEP" ]] && continue
        if [[ -n "$(find "$f" -maxdepth 0 -mtime +"$BACKUP_DAYS" 2>/dev/null)" ]]; then
            remove_path "$f"
        fi
    done
    [[ ${#files[@]} -gt 0 ]] || return 0
    say "  ${label}: 现存 ${#files[@]} 份（保底 ${BACKUP_KEEP} 份）"
}

if [[ -d "$BACKUP_DIR" ]]; then
    [[ "$QUIET" -eq 1 ]] || echo "── 备份目录 ${BACKUP_DIR} ──"
    prune_backups 'nginx_*.bin'          '二进制备份'
    prune_backups 'nginx_*.conf'         '配置文本备份'
    prune_backups 'nginx_*_config.tar.gz' '配置归档备份'
    [[ "$QUIET" -eq 1 ]] || echo
fi

# ---- 输出 ----
if [[ ${#ACTIONS[@]} -gt 0 ]]; then
    echo "🧹 Nginx 构建清理 $(date '+%Y-%m-%d %H:%M:%S')"
    printf '%s\n' "${ACTIONS[@]}"
    if [[ "$DRY_RUN" -eq 0 ]]; then
        echo "  合计: 删除 ${REMOVED} 项，释放约 $(numfmt --to=iec $((FREED_KB*1024)) 2>/dev/null || echo "${FREED_KB}KB")"
        echo "  磁盘剩余: $(df -h "$BUILD_ROOT" 2>/dev/null | awk 'NR==2{print $4" / "$5}')"
    fi
else
    say "🧹 Nginx 构建清理 $(date '+%Y-%m-%d %H:%M:%S')：无需清理（编译目录 0 个残留，日志/备份均在保留期内）"
fi

exit 0

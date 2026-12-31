#!/usr/bin/env bash
# ====================================================
# MIT License; see LICENSE.
# 🧹 Nginx 构建残留清理工具
# 功能：只读预览历史编译目录、安装日志及可过期备份；明确确认后仅清理符合条件的文件。
# 🍱 项目：ShellBento
# 🧭 使用边界：Linux；默认 --plan；编译目录只提示人工核查。
# COLOR_MODE: plain output (safe for cron and logs).
# By: BuBuXSY
# Version: 2026-12-31
# ====================================================

set -euo pipefail
if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    cat <<'HELP'
🧹 Nginx 构建残留清理
  nginx_build_gc.sh [--plan | --dry-run | --apply] [--quiet]

默认只读预览；--apply 仅限 Linux root 交互确认，且无正在运行的升级任务。
编译目录仅列出，绝不递归删除；构建清单和 systemd 备份始终保留。
环境变量：NGINX_GC_BUILD_ROOT (默认 /var/tmp 和 /tmp)
NGINX_GC_BUILD_DAYS (1), NGINX_GC_LOG_DAYS (30),
NGINX_GC_BACKUP_DAYS (90), NGINX_GC_BACKUP_KEEP (3，最低 3)。
需要 python3。不自动运行 cron，不重启服务。
HELP
    exit 0
fi
command -v python3 >/dev/null 2>&1 || { printf '❌ 缺少 python3\n' >&2; exit 1; }
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
exec python3 "$script_dir/lib/nginx_build_gc.py" "$@"

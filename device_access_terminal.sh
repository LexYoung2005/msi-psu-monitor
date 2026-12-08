#!/bin/bash
app_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
printf '\nMSI 电源监控：安装持久设备权限\n'
printf '此操作仅授予当前桌面用户访问 USB 电源 0db0:aa6f 的权限。\n\n'
/usr/bin/sudo /usr/bin/python3 "$app_dir/install_device_access.py" --uid "$1"
result=$?
if [ "$result" -eq 0 ]; then
    printf '\n安装成功。重启后仍可读取电源。\n'
else
    printf '\n安装未完成，退出码 %s。\n' "$result"
fi
printf '\n按回车关闭此窗口。'
read -r response
exit "$result"

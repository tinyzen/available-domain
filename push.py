#!/usr/bin/env python3
"""读取 predeldomain 的可注册结果文件，并通过 ipush 推送。

用法:
    python3 push.py [结果文件...]

未指定结果文件时，读取 logs/ 目录下的 *_available.log 文件。

环境变量:
    PUSH_PROVIDER  推送平台注册名，逗号分隔；默认 lark
    DRY_RUN=1      仅打印将要发送的消息，不实际推送
    各平台凭据按 <PROVIDER>_<凭据名大写> 读取，例如 LARK_TOKEN、LARK_SECRET
"""

import glob
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

TITLE = '预删除域名查询'
MAX_MESSAGE_CHARS = 8000


def read_domains(files):
    """读取结果文件，按域名后缀分组并排序，返回 {后缀: [域名, ...]}。"""
    grouped = {}
    for path in files:
        with open(path, encoding='utf-8') as f:
            for raw in f:
                domain = raw.strip()
                if not domain:
                    continue
                suffix = domain.rsplit('.', 1)[-1].lower() if '.' in domain else ''
                grouped.setdefault(suffix, set()).add(domain)
    return {suffix: sorted(domains) for suffix, domains in grouped.items()}


def suffix_sort_key(suffix):
    order = {'cn': 0, 'top': 1}
    return (order.get(suffix, len(order)), suffix)


def build_messages(grouped, today):
    """按后缀生成消息列表 [(后缀, 正文), ...]，正文过长时自动分片。"""
    messages = []
    for suffix in sorted(grouped, key=suffix_sort_key):
        domains = grouped[suffix]
        if not domains:
            continue

        label = f'.{suffix}' if suffix else '未知后缀'
        header = f'{today} 可注册域名（{label}，共 {len(domains)} 个）：'

        # 预留分片标号（如「（1/2）」）的字符余量
        header_len = len(header) + 16
        chunks = []
        current = []
        current_len = header_len
        for domain in domains:
            line_len = len(domain) + 1
            if current and current_len + line_len > MAX_MESSAGE_CHARS:
                chunks.append(current)
                current = []
                current_len = header_len
            current.append(domain)
            current_len += line_len
        if current:
            chunks.append(current)

        total = len(chunks)
        for index, chunk in enumerate(chunks, 1):
            if total > 1:
                first_line = f'{header[:-1]}（{index}/{total}）：'
            else:
                first_line = header
            messages.append((suffix, first_line + '\n' + '\n'.join(chunk)))
    return messages


def parse_providers():
    """解析 PUSH_PROVIDER，返回 (平台列表, 是否显式指定)。"""
    raw = os.environ.get('PUSH_PROVIDER', '').strip()
    if not raw:
        return ['lark'], False
    names = [name.strip().lower() for name in raw.split(',') if name.strip()]
    return names, True


def build_notifiers():
    """按 PUSH_PROVIDER 构造 ipush 推送实例；未配置凭据时返回空列表。"""
    names, explicit = parse_providers()

    try:
        from ipush import Pusher
        from ipush import get_provider
    except ImportError:
        print('推送需要 ipush 库，请先安装：pip install -U ipush', file=sys.stderr)
        sys.exit(1)

    notifiers = []
    errors = []

    for name in names:
        try:
            provider_cls = get_provider(name)
        except Exception as exc:
            errors.append(str(exc))
            continue

        prefix = name.upper().replace('-', '_')
        config = {}
        missing = []
        for credential in provider_cls.credentials:
            env_name = f'{prefix}_{credential.name.upper()}'
            value = os.environ.get(env_name, '')
            if value:
                config[credential.name] = value
            elif credential.required:
                missing.append(env_name)

        if missing:
            message = f'平台 {name} 缺少凭据环境变量: {", ".join(missing)}'
            if explicit:
                errors.append(message)
            else:
                print(f'跳过推送：{message}', file=sys.stderr)
            continue

        try:
            notifiers.append((name, Pusher(name, **config)))
        except Exception as exc:
            errors.append(f'平台 {name} 配置错误: {exc}')

    if errors:
        for message in errors:
            print(f'推送配置错误: {message}', file=sys.stderr)
        sys.exit(1)

    return notifiers


def main(argv):
    files = argv[1:]
    if not files:
        files = sorted(glob.glob(os.path.join('logs', '*_available.log')))
    if not files:
        print('未找到可注册结果文件，请先运行 bash sync.sh generate', file=sys.stderr)
        return 1

    grouped = read_domains(files)
    today = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d')
    messages = build_messages(grouped, today)
    if not messages:
        print('今日无可注册域名，跳过推送')
        return 0

    if os.environ.get('DRY_RUN') == '1':
        for suffix, message in messages:
            print(f'[DRY_RUN] .{suffix or "?"}')
            print(message)
            print()
        return 0

    notifiers = build_notifiers()
    if not notifiers:
        return 0

    failed = False
    for name, notify in notifiers:
        for suffix, message in messages:
            try:
                result = notify.send(message, title=TITLE)
            except Exception as exc:
                print(f'推送失败 [{name}] .{suffix}: {exc}', file=sys.stderr)
                failed = True
                continue
            if result.ok:
                print(f'已推送 [{name}] .{suffix}（HTTP {result.status_code}）')
            else:
                print(f'推送失败 [{name}] .{suffix}: {result.error}', file=sys.stderr)
                failed = True

    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""把当前任务生成的 daily/YYYYMMDD.md 发布到 WordPress。

由 sync.sh push 在当前生成任务完成后调用，直接读取本地 daily/ 文件，
不再从 GitHub 抓取。

用法:
    python3 publish_wordpress.py [日期 | 日期偏移]
    python3 publish_wordpress.py 20260101    # 指定日期
    python3 publish_wordpress.py -1          # 发布昨天的数据

未指定日期时使用当天（Asia/Shanghai），对应 daily/YYYYMMDD.md。

环境变量:
    WORDPRESS_URL            站点地址（如 https://example.com）
    WORDPRESS_USERNAME       WordPress 用户名
    WORDPRESS_APP_PASSWORD   应用密码
    WORDPRESS_CATEGORY_ID    分类 ID，默认 1
    WORDPRESS_TAG_IDS        标签 ID，逗号分隔，默认 22
    DRY_RUN=1                仅打印将要发布的标题与内容长度，不实际请求
"""

import base64
import os
import re
import sys
import time
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    import requests
    from markdown2 import markdown
except ImportError:  # 未配置 WordPress 时允许跳过；配置后由 main 检查依赖
    requests = None
    markdown = None

TITLE_TEMPLATE = '{date} 可注册的 CN/TOP 域名列表'
LOCAL_DAILY_DIR = Path(__file__).resolve().parent / 'daily'
REQUIRED_ENVS = ('WORDPRESS_URL', 'WORDPRESS_USERNAME', 'WORDPRESS_APP_PASSWORD')
OPTIONAL_ENVS = ('WORDPRESS_CATEGORY_ID', 'WORDPRESS_TAG_IDS')


def get_date(date_diff: int = 0) -> str:
    """返回文章日期（YYYYMMDD），默认当天（Asia/Shanghai）。"""
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    return (now + timedelta(days=date_diff)).strftime('%Y%m%d')


def parse_date(raw) -> str:
    """解析日期参数：省略用当天，YYYYMMDD 直接使用，其余按日期偏移解析。"""
    if raw is None:
        return get_date()

    raw = raw.strip()
    if len(raw) == 8 and raw.isdigit():
        try:
            datetime.strptime(raw, '%Y%m%d')
        except ValueError as exc:
            raise ValueError(f'无效日期: {raw}') from exc
        return raw

    try:
        date_diff = int(raw)
    except ValueError as exc:
        raise ValueError(f'日期参数必须为 YYYYMMDD 或日期偏移整数: {raw}') from exc
    return get_date(date_diff)


def get_markdown_content(date: str) -> str:
    """读取当前任务生成的本地 daily/{date}.md。"""
    local_path = LOCAL_DAILY_DIR / f'{date}.md'
    if not local_path.is_file():
        raise FileNotFoundError(
            f'未找到 {local_path}，请先运行 bash sync.sh generate 生成本地文章'
        )
    return local_path.read_text(encoding='utf-8')


def clean_and_transform_text(text: str) -> str:
    """清理 markdown2 输出中的换行与引用块。"""
    text = re.sub(r'<br\s*/?>', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\n<p>&gt;\n', '<blockquote>\n<p>', text)
    text = re.sub(r'\s+</p>', '</p>\n</blockquote>', text)
    return text


def build_post(content: str, date: str) -> dict:
    """把 Markdown 转为文章标题与 HTML 内容。"""
    html = markdown(content)
    html = clean_and_transform_text(html)
    return {'title': TITLE_TEMPLATE.format(date=date), 'content': html}


def parse_tag_ids(raw_value: str) -> list[int]:
    return [int(item.strip()) for item in raw_value.split(',') if item.strip()]


def load_config():
    """读取 WordPress 配置；未配置时返回 None，配置不完整时抛 ValueError。"""
    values = {key: os.environ.get(key, '').strip() for key in REQUIRED_ENVS}
    if not any(
        os.environ.get(key, '').strip() for key in REQUIRED_ENVS + OPTIONAL_ENVS
    ):
        return None

    missing = [key for key, value in values.items() if not value]
    if missing:
        raise ValueError(f'缺少环境变量: {", ".join(missing)}')

    category_raw = os.environ.get('WORDPRESS_CATEGORY_ID', '').strip() or '1'
    tag_raw = os.environ.get('WORDPRESS_TAG_IDS', '').strip() or '22'
    try:
        category_id = int(category_raw)
        tag_ids = parse_tag_ids(tag_raw)
    except ValueError as exc:
        raise ValueError(f'分类或标签 ID 必须为整数: {exc}') from exc

    return {
        'site_url': values['WORDPRESS_URL'],
        'username': values['WORDPRESS_USERNAME'],
        'app_password': values['WORDPRESS_APP_PASSWORD'],
        'category_id': category_id,
        'tag_ids': tag_ids,
    }


def publish_post(
    site_url,
    username,
    app_password,
    title,
    content,
    category_id=1,
    tag_ids=(22,),
    status='publish',
):
    """发布文章到 WordPress 站点。"""
    session = requests.Session()
    url = f"{site_url.rstrip('/')}/wp-json/wp/v2/posts"

    auth_string = f'{username}:{app_password}'
    auth_encoded = base64.b64encode(auth_string.encode()).decode()
    headers = {
        'User-Agent': 'Mozilla/5.0',
        'Authorization': f'Basic {auth_encoded}',
        'Content-Type': 'application/json',
    }

    data = {
        'title': title,
        'content': content,
        'status': status,
        'categories': [category_id],
        'tags': list(tag_ids),
        'date': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime()),
        'date_gmt': time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()),
        'meta': {
            'hide_side': True,
        },
    }

    try:
        response = session.post(url, json=data, headers=headers, timeout=10)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        detail = ''
        if exc.response is not None:
            detail = f'；响应: {exc.response.text[:500]}'
        print(f'文章发布失败: {exc}{detail}', file=sys.stderr)
        return None
    except ValueError as exc:
        print(f'文章发布失败: 无法解析响应: {exc}', file=sys.stderr)
        return None


def main(argv):
    try:
        config = load_config()
    except ValueError as exc:
        print(f'WordPress 发布配置错误: {exc}', file=sys.stderr)
        return 1

    if config is None:
        print(
            '跳过 WordPress 发布：未设置 WORDPRESS_URL / WORDPRESS_USERNAME / WORDPRESS_APP_PASSWORD',
            file=sys.stderr,
        )
        return 0

    try:
        date = parse_date(argv[1] if len(argv) > 1 else None)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if requests is None or markdown is None:
        print(
            'WordPress 发布需要依赖，请先安装：pip install requests markdown2',
            file=sys.stderr,
        )
        return 1

    try:
        content = get_markdown_content(date)
    except Exception as exc:
        print(f'无法读取 {date} 的文章: {exc}', file=sys.stderr)
        return 1

    post = build_post(content, date)

    if os.environ.get('DRY_RUN') == '1':
        print(f'[DRY_RUN] WordPress 标题: {post["title"]}')
        print(f'[DRY_RUN] 内容长度: {len(post["content"])} 字符')
        return 0

    result = publish_post(
        config['site_url'],
        config['username'],
        config['app_password'],
        post['title'],
        post['content'],
        config['category_id'],
        config['tag_ids'],
    )
    if not result:
        return 1

    print(f'WordPress 文章发布成功！ID: {result.get("id")}，链接: {result.get("link")}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))

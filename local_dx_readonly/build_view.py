"""Share the trusted dashboard assets without sharing either application's login code."""
import json
import re
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(name):
    return (HERE / name).read_text(encoding='utf-8')


def assets(web=False):
    content = read('monitor.html').replace('<!-- editor -->', read('edit_mode.html'))
    if web:
        content = re.sub(r'<!-- desktop -->.*?<!-- /desktop -->', '', content, flags=re.S)
        content = (content.replace('내 PC 전용', '실제 서버').replace('로그인', '연결')
                   .replace('DX에서 로그아웃', '연결 해제').replace('다시 연결', '새로고침'))
        content = content.replace('<main class="main">', '<div class="main">').replace('</main>', '</div>')
    else:
        content = content.replace('<!-- desktop -->\n', '').replace('<!-- /desktop -->\n', '')
    data = []
    for key, name in (('catalog', 'catalog.json'), ('monitorRegions', 'monitor_regions.json'),
                      ('gcpZones', 'gcp_zones.json'), ('allCountries', 'country_codes.json'),
                      ('flagIcons', 'flag_icons.json')):
        value = json.dumps(json.loads(read(name)), ensure_ascii=False).replace('<', r'\u003c')
        data.append(f'const {key} = {value};')
    data.append(f'const webMode = {json.dumps(web)};')
    connection = read('web_login.js' if web else 'desktop_login.js')
    scripts = read('monitor.js').replace('// <connection-script>', connection)
    return {
        'styles': read('monitor.css') + '\n' + read('edit_mode.css'),
        'content': content,
        'data': '\n'.join(data),
        'scripts': read('edit_mode.js') + '\n' + scripts,
    }


@lru_cache(maxsize=1)
def web_assets():
    return assets(web=True)


def build():
    html = read('desktop.html')
    for key, content in assets().items():
        token = f'<!-- {key} -->'
        if html.count(token) != 1:
            raise ValueError(f'Missing template marker: {key}')
        html = html.replace(token, content)
    return html


if __name__ == '__main__':
    (HERE / 'index.html').write_text(build(), encoding='utf-8', newline='')

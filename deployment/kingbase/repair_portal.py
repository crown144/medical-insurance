"""Deploy and verify the /yibao/ portal on its existing bind mount."""
import json
from pathlib import Path
import sys

import update_existing as update


def main(action):
    update.verify()
    name, static = update.discover_frontend()
    if action in ('', '--preflight'):
        if update.STATE.exists():
            raise RuntimeError('已有部署记录，请使用 --check 或 --rollback。')
        if b'/yibao/' not in (static / 'index.html').read_bytes():
            raise RuntimeError('前端目录不是 /yibao/ 门户，未覆盖。')
        if action == '':
            update.deploy('frontend')
        return
    for path in update.FRONT.rglob('*'):
        if path.is_file():
            live = static / path.relative_to(update.FRONT)
            if (live.is_symlink() or static not in live.resolve().parents
                    or not live.is_file() or live.read_bytes() != path.read_bytes()):
                raise RuntimeError('当前前端与发布文件不一致，停止操作 ' + str(path.relative_to(update.FRONT)))
    if action == '--check':
        update.run(['docker', 'exec', name, 'nginx', '-t'])
        for path in [update.FRONT / 'index.html', *list((update.FRONT / 'js').glob('CaseIssuesButton*.js'))]:
            target = '/usr/share/nginx/html/' + path.relative_to(update.FRONT).as_posix()
            if update.run(['docker', 'exec', name, 'cat', target], capture=True) != path.read_bytes():
                raise RuntimeError('前端容器版本不一致。')
        print('门户首页和病例问题导出组件核验通过。')
    elif action == '--rollback':
        state = json.loads(update.STATE.read_text())
        backup = Path(state['frontend_backup'])
        if (state['status'] != 'deployed' or state['containers'] != [name] or state['static'] != str(static)
                or backup.is_symlink() or backup.resolve().parent != static.parent
                or not (backup / 'index.html').is_file()):
            raise RuntimeError('原前端备份或部署记录不匹配。')
        update.rollback(state)
    else:
        raise RuntimeError('不支持的操作')


if __name__ == '__main__':
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else '')
    except Exception as exc:
        sys.exit('前端操作失败 ' + str(exc))

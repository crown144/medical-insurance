"""Verify the installed result page and the portal serving it, without task data."""
import json
import os
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from update_existing import FRONT, ROOT, discover_frontend, run


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def check_portal(base, entry, chunks, version):
    # A login redirect or untrusted certificate cannot establish frontend version.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    def read(url):
        with opener.open(url, timeout=4) as response:
            return response.read(2 * 1024 * 1024)

    try:
        page = read(base)
        if entry not in page:
            if entry in read(base + '?v=' + version):
                print('医保前端普通入口仍为旧版，带版本参数已是新版。请刷新入口缓存。')
                print('临时入口  ' + base + '?v=' + version)
            elif b'/yibao/jse/' in page:
                print('医保前端仍返回其他版本。请核对医保前端转发的前端主机和缓存。')
            else:
                print('医保前端未返回医保首页，可能需要登录。请在已登录的浏览器核对。')
            return False
        for chunk in chunks:
            relative = chunk.relative_to(FRONT).as_posix()
            if read(base + relative) != chunk.read_bytes():
                print('医保前端脚本内容不匹配，请核对静态资源转发。', relative)
                return False
        print('已核对医保门户首页及本版前端脚本。')
        return True
    except HTTPError as error:
        print('医保前端检查收到 HTTP %d，无法确认页面版本。' % error.code, error.url.split('?')[0])
    except (URLError, OSError, ValueError) as error:
        if isinstance(getattr(error, 'reason', error), ssl.SSLCertVerificationError):
            print('医保前端证书未通过验证，无法确认医保前端版本。')
        else:
            print('此主机无法完成医保前端检查，请在内网浏览器核对。')
    return False


def main():
    metadata = json.loads((ROOT / 'DEPLOY_VERSION.json').read_text())
    version = metadata['release']
    entry = next((FRONT / 'jse').glob('index-index-*.js')).name.encode()
    scripts = ('RuleDetail-', 'DrugKnowledge-', 'KnowledgeCatalog-', 'TaskResultOverview-',
               'ViolationResultQuery-', 'SpecificTaskResult-', 'CaseIssuesButton')
    if metadata.get('audit_feedback'):
        scripts += ('AuditDetail-', 'TaskExecutionAddNewTask-')
    chunks = [next((FRONT / 'js').glob(prefix + '*.js')) for prefix in scripts]
    state = ROOT / 'DEPLOY_STATE.json'
    if state.exists():
        container = json.loads(state.read_text())['containers'][0]
    else:
        container, _ = discover_frontend()
    print('核验前端容器 ' + container + '，版本 ' + version, flush=True)
    for path in [FRONT / 'index.html', *chunks]:
        remote = '/usr/share/nginx/html/' + path.relative_to(FRONT).as_posix()
        if run(['docker', 'exec', container, 'cat', remote], capture=True) != path.read_bytes():
            print('前端容器文件与本次版本不符，请核对部署主机和容器。')
            return 1
    print('已核对前端容器首页及本版前端脚本。')
    base = os.environ.get('YIBAO_PORTAL_URL', 'http://10.130.76.47:8080/yibao/').rstrip('/') + '/'
    print('核对医保前端 ' + base)
    return 0 if check_portal(base, entry, chunks, version) else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('前端核验失败，请检查容器和挂载目录（%s）。' % type(error).__name__)
        sys.exit(1)

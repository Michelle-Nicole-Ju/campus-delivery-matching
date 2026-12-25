"""Run the campus simulator and rider workbench on IPv4 loopback only."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
from threading import Lock, Timer
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

import incident
from campus import compare
from scenarios import scenario

ROOT = Path(__file__).resolve().parent
SCENES = ('normal', 'arrival_burst', 'cook_delay', 'peak')
WORKBENCH = '骑手工作台.html'
DEMOS = {
    '/workbench': (WORKBENCH, 'text/html'),
    '/' + WORKBENCH: (WORKBENCH, 'text/html'),
    '/incident.js': ('incident.js', 'text/javascript'),
    '/incident.css': ('incident.css', 'text/css'),
    **{'/' + name: (name, 'text/html') for name in
       ('校园接力仿真演示.html', '闵行校园路线.html', '实时撮合压测.html')},
}
MAX_BODY_BYTES = 4096


def simulate(kind, count, seed):
    if kind not in SCENES or not 1 <= count <= 500 or not 0 <= seed <= 999999:
        raise ValueError('请选择有效场景，订单数 1–500，随机种子 0–999999。')
    config = scenario(seed, kind, count)
    return [config, compare(config)]


def page():
    default = {'normal': simulate('normal', 40, 42)}
    html = (ROOT / 'replay.template').read_text(encoding='utf-8')
    html = html.replace('</header>', '<a href="/workbench" style="color:#b9e2a7">打开骑手工作台 →</a></header>', 1)
    controls = '''<label>订单数 <input id="count" type="number" min="1" max="500" value="40" style="width:6em"></label>
<label>随机种子 <input id="seed" type="number" min="0" max="999999" value="42" style="width:7em"></label>
<button id="rerun">运行仿真</button><span id="runstate" role="status"></span>'''
    # Only inject into the primary form. The template also has a JavaScript
    # string containing a secondary controls bar for the order inspector.
    html = html.replace('<div class="controls">', '<div class="controls">' + controls, 1)
    html = html.replace('id="scene"', 'id="scene" title="切换场景会重新运行"')
    html = html.replace('</select></label><label>策略', '<option value="peak">高峰到单</option></select></label><label>策略', 1)
    html = html.replace('__DATA__', json.dumps(default, ensure_ascii=False).replace('<', '\\u003c'))
    html = html.replace("const scene=()=>data[$('scene').value]", "const scene=()=>data[$('scene').value]||Object.values(data)[0]")
    live = '''
async function rerun(){
  const count=$('count'), seed=$('seed'), picker=$('scene'), button=$('rerun');
  if(!count.reportValidity()||!seed.reportValidity()||!count.value||!seed.value){
    picker.value=Object.keys(data)[0];return;
  }
  pause(); const kind=picker.value, previous=Object.keys(data)[0];
  picker.disabled=button.disabled=true;
  $('runstate').textContent='正在运行三种策略…';
  try{
    const response=await fetch('/run?'+new URLSearchParams({kind,count:count.value,seed:seed.value}));
    const result=await response.json();
    if(!response.ok)throw new Error(result.error);
    for(const key of Object.keys(data))delete data[key];
    data[kind]=result.data;init();
    $('runstate').textContent='计算完成 · '+result.data[0].orders.length+' 单 · '+result.seconds.toFixed(2)+' 秒';
  }catch(e){picker.value=previous;$('runstate').textContent='运行失败：'+e.message}
  finally{picker.disabled=button.disabled=false}
}
$('rerun').onclick=rerun;$('scene').onchange=rerun;
'''
    return html.replace('</script></html>', live + '</script></html>')


def validate_incident(data):
    # Validate the whole envelope before invoking either model.
    if not isinstance(data, dict) or set(data) != {'message', 'selected', 'when', 'mode', 'provider'}:
        raise ValueError('请提供故障描述、骑手选择、仿真时刻、派单策略与解析方式。')
    message, selected, when = data['message'], data['selected'], data['when']
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 180:
        raise ValueError('请用 1–180 个字描述故障。')
    if selected is not None and (type(selected) is not int or selected not in range(1, 9)):
        raise ValueError('请选择本校区骑手 01–08，或选择全队。')
    if type(when) is not int or not 0 <= when <= incident.HORIZON_MS:
        raise ValueError('仿真时刻超出范围。')
    if data['mode'] not in ('baseline', 'qualified_distance', 'improved'):
        raise ValueError('请选择有效的派单策略。')
    if data['provider'] not in ('local', 'astra'):
        raise ValueError('请选择有效的解析方式。')


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    model_lock = Lock()

    def reply(self, code, content_type, body):
        payload = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        self.wfile.write(payload)

    def json_reply(self, code, data):
        self.reply(code, 'application/json', json.dumps(data, ensure_ascii=False))

    def same_origin(self):
        host = f'127.0.0.1:{self.server.server_port}'
        origins = self.headers.get_all('Origin', [])
        return (self.headers.get_all('Host', []) == [host] and
                (origins == ['http://' + host] or (self.command == 'GET' and not origins)))

    def do_GET(self):
        from time import perf_counter
        if not self.same_origin():
            return self.reply(403, 'text/plain', '请从本机启动地址访问。')
        if not self.path.startswith('/'):
            return self.reply(400, 'text/plain', '无效的本机路径。')
        url = urlsplit(self.path)
        path = unquote(url.path)
        if path == '/':
            self.reply(200, 'text/html', page())
        elif path in DEMOS:
            name, media = DEMOS[path]
            try:
                body = (ROOT / 'demos' / name).read_text(encoding='utf-8')
            except FileNotFoundError:
                return self.reply(404, 'text/plain', '演示文件缺失，请完整解压项目。')
            if name == WORKBENCH:
                config = dict(astra=bool(shutil.which('codex')), qwen=incident.model_ready())
                body = body.replace('<!--server-config-->',
                                    f'<script>window.riderConfig={json.dumps(config)};</script>')
            self.reply(200, media, body)
        elif path == '/run':
            q = parse_qs(url.query)
            try:
                t = perf_counter()
                data = simulate(q['kind'][0], int(q['count'][0]), int(q['seed'][0]))
                self.reply(200, 'application/json', json.dumps(dict(data=data, seconds=perf_counter()-t), ensure_ascii=False))
            except (KeyError, ValueError):
                self.reply(400, 'application/json', json.dumps(dict(error='场景或参数无效，请检查订单数与随机种子。'), ensure_ascii=False))
        else:
            self.reply(404, 'text/plain', '未找到页面')

    def do_POST(self):
        if not self.same_origin():
            return self.json_reply(403, dict(error='请在本机工作台提交故障。'))
        if self.path != '/incident':
            return self.json_reply(404, dict(error='未找到接口。'))
        if (len(self.headers.get_all('Content-Type', [])) != 1 or
                self.headers.get_content_type() != 'application/json'):
            return self.json_reply(415, dict(error='请提交 JSON 格式的数据。'))
        lengths = self.headers.get_all('Content-Length', [])
        if ('Transfer-Encoding' in self.headers or len(lengths) != 1 or
                not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 10):
            return self.json_reply(400, dict(error='请求长度无效。'))
        size = int(lengths[0])
        if size > MAX_BODY_BYTES:
            return self.json_reply(413, dict(error='请求过长。'))
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError
            data = json.loads(raw.decode('utf-8'))
        except (ValueError, RecursionError, TimeoutError):
            return self.json_reply(400, dict(error='请提交有效的 UTF-8 JSON 数据。'))
        try:
            validate_incident(data)
            if not self.model_lock.acquire(blocking=False):
                return self.json_reply(429, dict(error='上一条故障仍在处理中，请稍后重试。'))
            try:
                report = incident.parse_report(data['message'], data['selected'], data['provider'])
                result = incident.simulate(report, data['when'], data['mode'])
            finally:
                self.model_lock.release()
        except ValueError as exc:
            return self.json_reply(400, dict(error=str(exc)))
        self.json_reply(200, result)


def main():
    parser = argparse.ArgumentParser(description='启动本机校园配送仿真和骑手工作台')
    parser.add_argument('--rider', action='store_true', help='启动时打开骑手工作台')
    parser.add_argument('--no-open', action='store_true', help='只打印地址，不自动打开浏览器')
    parser.add_argument('--port', type=int, default=0, help='监听端口，默认自动选择')
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error('端口范围为 0–65535')
    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        path = '/workbench' if args.rider else '/'
        address = f'http://127.0.0.1:{server.server_port}{path}'
        print(f'校园配送演示 {address}\n保留此窗口，按 Ctrl+C 退出。', flush=True)
        if not args.no_open:
            Timer(0.3, webbrowser.open, args=(address,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()

"""Run the campus simulator from a browser on this computer."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Timer
from urllib.parse import parse_qs, urlsplit
import webbrowser

from campus import compare
from scenarios import scenario

ROOT = Path(__file__).resolve().parent
SCENES = ('normal', 'arrival_burst', 'cook_delay', 'peak')


def simulate(kind, count, seed):
    if kind not in SCENES or not 1 <= count <= 500 or not 0 <= seed <= 999999:
        raise ValueError('请选择有效场景，订单数 1–500，随机种子 0–999999。')
    config = scenario(seed, kind, count)
    return [config, compare(config)]


def page():
    default = {'normal': simulate('normal', 40, 42)}
    html = (ROOT / 'replay.template').read_text(encoding='utf-8')
    controls = '''<label>订单数 <input id="count" type="number" min="1" max="500" value="40" style="width:6em"></label>
<label>随机种子 <input id="seed" type="number" min="0" max="999999" value="42" style="width:7em"></label>
<button id="rerun">运行仿真</button><span id="runstate" role="status"></span>'''
    html = html.replace('<div class="controls">', '<div class="controls">' + controls)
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


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, content_type, body):
        payload = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        from time import perf_counter
        url = urlsplit(self.path)
        if url.path == '/':
            self.reply(200, 'text/html', page())
        elif url.path == '/run':
            q = parse_qs(url.query)
            try:
                t = perf_counter()
                data = simulate(q['kind'][0], int(q['count'][0]), int(q['seed'][0]))
                self.reply(200, 'application/json', json.dumps(dict(data=data, seconds=perf_counter()-t), ensure_ascii=False))
            except (KeyError, ValueError):
                self.reply(400, 'application/json', json.dumps(dict(error='场景或参数无效，请检查订单数与随机种子。'), ensure_ascii=False))
        else:
            self.reply(404, 'text/plain', '未找到页面')


if __name__ == '__main__':
    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        address = f'http://127.0.0.1:{server.server_port}/'
        print(f'校园接力仿真：{address}\n保留此窗口；按 Ctrl+C 退出。', flush=True)
        Timer(0.3, webbrowser.open, args=(address,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

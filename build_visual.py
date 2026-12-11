from pathlib import Path
import json
from campus import compare
from scenarios import scenario

root = Path(__file__).resolve().parent
data = {}
for name in ('normal','arrival_burst','cook_delay'):
    config = scenario(42,name,40)
    data[name] = [config, compare(config,check_each=True)]
html = (root/'replay.template').read_text(encoding='utf-8')
(root/'demos'/'校园接力仿真演示.html').write_text(
    html.replace('__DATA__',json.dumps(data,ensure_ascii=False).replace('<','\\u003c')),
    encoding='utf-8')

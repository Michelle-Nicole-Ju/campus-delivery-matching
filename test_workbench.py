"""Loopback-only HTTP tests. No Codex or local model process is started."""
import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

import incident
from visual_run import Handler, MAX_BODY_BYTES


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        cls.host = f'127.0.0.1:{cls.server.server_port}'
        cls.origin = 'http://' + cls.host
        cls.worker = threading.Thread(target=cls.server.serve_forever, args=(.05,), daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join()

    def setUp(self):
        ready = patch('incident.model_ready', return_value=False)
        ready.start()
        self.addCleanup(ready.stop)
        self.report = dict(message='骑手03爆胎，停20分钟', selected=None, when=219000,
                           mode='improved', provider='local')
        self.headers = {'Origin': self.origin, 'Content-Type': 'application/json; charset=utf-8'}

    def request(self, path, body=None, headers=None):
        conn = HTTPConnection(self.host, timeout=5)
        try:
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False).encode('utf-8')
            conn.request('GET' if body is None else 'POST', quote(path, safe='/?&=%'),
                         body=body, headers=headers or {})
            response = conn.getresponse()
            media = response.headers.get_content_type()
            payload = response.read().decode('utf-8')
            if media == 'application/json':
                payload = json.loads(payload)
            return response.status, media, payload
        finally:
            conn.close()

    def test_existing_simulation_and_links(self):
        status, _, page = self.request('/')
        self.assertEqual(status, 200)
        self.assertIn('href="/workbench"', page)
        self.assertEqual(page.count('id="rerun"'), 1)
        status, _, data = self.request('/run?kind=normal&count=3&seed=1')
        self.assertEqual(status, 200)
        self.assertEqual(len(data['data'][0]['orders']), 3)
        self.assertEqual(set(data['data'][1]), {'baseline', 'qualified_distance', 'improved'})
        self.assertEqual(self.request('/run?kind=normal&count=0&seed=1')[0], 400)

    def test_workbench_and_whitelist(self):
        with patch('visual_run.shutil.which', return_value='/example/codex'):
            status, _, page = self.request('/workbench')
        self.assertEqual(status, 200)
        self.assertNotIn('<!--server-config-->', page)
        config = page.split('window.riderConfig=', 1)[1].split(';</script>', 1)[0]
        self.assertEqual(json.loads(config), {'astra': True, 'qwen': False})
        for name in ('校园接力仿真演示.html', '闵行校园路线.html', '实时撮合压测.html', '骑手工作台.html'):
            with self.subTest(name=name):
                self.assertEqual(self.request('/' + name)[:2], (200, 'text/html'))
        self.assertEqual(self.request('/incident.js')[:2], (200, 'text/javascript'))
        self.assertEqual(self.request('/incident.css')[:2], (200, 'text/css'))
        for path in ('/incident', '/incident.py', '/demos/../README.md', '/%2e%2e%2fastra.py', '/.git/config'):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)

    def test_local_reassignment(self):
        status, _, data = self.request('/incident', self.report, self.headers)
        self.assertEqual(status, 200)
        self.assertEqual(data['report']['rider'], 3)
        self.assertEqual(data['incident']['released'], [2])
        self.assertEqual(data['incident']['decisions']['2']['candidates'][0], [273000, 5])
        self.assertEqual(data['run']['orders'][1]['rider'], 5)

    @patch('astra.extract', return_value=dict(rider=3, minutes=20, reason='车辆故障'))
    def test_astra_opt_in_and_failure(self, extract):
        report = dict(self.report, provider='astra', selected=3)
        status, _, data = self.request('/incident', report, self.headers)
        self.assertEqual(status, 200)
        self.assertIn('Astra', data['report']['source'])
        extract.assert_called_once_with(report['message'], 3)
        extract.side_effect = ValueError('Astra 调用失败')
        status, _, data = self.request('/incident', report, self.headers)
        self.assertEqual(status, 400)
        self.assertIn('Astra', data['error'])

    @patch('incident.parse_report')
    def test_reject_before_model_call(self, parse):
        invalid = [
            ('/run', self.report, self.headers, 404),
            ('/incident', self.report, {'Content-Type': 'application/json'}, 403),
            ('/incident', self.report, dict(self.headers, Origin='null'), 403),
            ('/incident', self.report, dict(self.headers, Origin='https://example.org'), 403),
            ('/incident', self.report, dict(self.headers, Host='example.org'), 403),
            ('/incident', self.report, dict(self.headers, **{'Content-Type': 'text/plain'}), 415),
            ('/incident', b'x' * (MAX_BODY_BYTES + 1), self.headers, 413),
            ('/incident', b'not JSON', self.headers, 400),
            ('/incident', b'[]', self.headers, 400),
            ('/incident', {}, self.headers, 400),
        ]
        for path, body, headers, expected in invalid:
            with self.subTest(path=path, headers=headers, expected=expected):
                status, _, data = self.request(path, body, headers)
                self.assertEqual(status, expected)
                self.assertIn('error', data)
        for key, value in [('when', -1), ('when', True), ('when', 1.5), ('when', incident.HORIZON_MS + 1),
                           ('selected', 0), ('selected', True), ('selected', 9), ('selected', '3'),
                           ('provider', 'other'), ('mode', 'other'), ('message', None),
                           ('message', '  '), ('message', '字' * 181), ('extra', 123)]:
            with self.subTest(key=key, value=value):
                body = dict(self.report, **{key: value})
                self.assertEqual(self.request('/incident', body, self.headers)[0], 400)
        with Handler.model_lock:
            self.assertEqual(self.request('/incident', self.report, self.headers)[0], 429)
        parse.assert_not_called()


if __name__ == '__main__':
    unittest.main()

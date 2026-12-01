"""Local UI backend: truthful snapshots, bounded jobs, HTTP and export integration."""

from datetime import datetime,timedelta,timezone
import http.client
import json
from pathlib import Path
import re
from threading import Event,Thread
import tempfile
import time
import unittest
from unittest.mock import patch

from localbot.analysis import analyze,snapshot,validate_request
from localbot.server import BotState,MAX_REQUEST_BYTES,make_server
from sniper.engine import Config,load_csv
from sniper.intelligence import AgentConfig


ROOT=Path(__file__).resolve().parents[1]


def upload(content,**extra):
    return {'csv':content,'kind':'user-csv-unverified','source':'test provider/asset/date/rights declaration','asset':'TEST',
            'completed_bars_confirmed':True,**extra}


class SnapshotAndValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bars,sha=load_csv(ROOT/'data/synthetic-seed42.csv',60)
        cls.data={'kind':'synthetic','source':'test','asset':'TEST','sha256':sha,'filename':'test.csv'}
        cls.csv=(ROOT/'data/synthetic-seed42.csv').read_text(encoding='utf-8')

    def test_demo_is_forced_synthetic_and_cannot_relabel_interval(self):
        cfg,content,data=validate_request({'demo':True,'kind':'user-csv-unverified','asset':'REAL'})
        self.assertEqual(data['kind'],'synthetic')
        self.assertEqual(data['asset'],'DEMO-SEED42')
        self.assertIn('NOT market data',data['source'])
        self.assertEqual(cfg.step_seconds,60)
        with self.assertRaisesRegex(ValueError,'demo_interval'):
            validate_request({'demo':True,'config':{'step_seconds':300}})

    def test_upload_requires_explicit_completed_and_unverified_source(self):
        for changes in ({'completed_bars_confirmed':False},{'source':''},{'asset':''},{'kind':'real'},{'csv':''}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                validate_request(upload(self.csv,**changes))

    def test_invalid_payload_settings_and_resources_fail_closed(self):
        for payload in ([],{'demo':'yes'},{'demo':True,'network':True},{'demo':True,'config':{'expiry_bars':True}},
                        {'demo':True,'config':{'payout':'NaN'}},{'demo':True,'config':{'expiry_bars':61}},
                        upload('x'*2_000_001)):
            with self.subTest(payload_type=type(payload).__name__),self.assertRaises(ValueError):
                validate_request(payload)

    def test_historical_snapshot_is_explicitly_not_actionable(self):
        now=datetime(2026,10,28,tzinfo=timezone.utc)
        result=snapshot(self.bars,Config(),AgentConfig(),self.data,now=now)
        self.assertEqual(result['freshness'],'historical')
        self.assertFalse(result['actionable'])
        self.assertFalse(result['execution_enabled'])
        self.assertFalse(result['momentum_experiment']['affects_decision'])
        self.assertIn('fresh virtual',result['risk_state_basis'])
        self.assertEqual(result['signal_index'],1499)
        self.assertEqual(len(result['chart']),60)
        self.assertEqual(result['provenance']['input_sha256'],self.data['sha256'])

    def test_recent_file_still_does_not_become_a_live_or_licensed_signal(self):
        available=self.bars[-1].timestamp+timedelta(seconds=60)
        result=snapshot(self.bars,Config(),AgentConfig(),self.data,now=available+timedelta(seconds=30))
        self.assertEqual(result['freshness'],'recent_unverified')
        self.assertFalse(result['actionable'])
        self.assertFalse(result['data']['provenance_verified'])

    def test_forming_or_future_bar_is_rejected_not_silently_removed(self):
        now=self.bars[-1].timestamp+timedelta(seconds=59)
        with self.assertRaisesRegex(ValueError,'forming_or_future_candle'):
            snapshot(self.bars,Config(),AgentConfig(),self.data,now=now)

    def test_latest_ml_labels_are_purged_and_no_outcome_for_last_signal_is_used(self):
        result=snapshot(self.bars,Config(),AgentConfig(),self.data,ml_enabled=True)
        model=result['model']
        self.assertIsNotNone(model)
        self.assertLess(model['training']['last_label_exit_index'],model['training']['fit_end_exclusive'])
        self.assertEqual(model['training']['fit_end_exclusive'],result['signal_index']-5)
        self.assertEqual([a['agent'] for a in result['agents']][-2:],["ml","decision"])

    def test_tiny_history_returns_warmup_and_skips_backtest_honestly(self):
        text='\n'.join(self.csv.splitlines()[:5])+'\n'
        with tempfile.TemporaryDirectory() as temp:
            result=analyze(upload(text),Path(temp)/'run')
            self.assertEqual(result['snapshot']['decision']['vote'],'ABSTAIN')
            self.assertEqual(result['backtest']['status'],'not_enough_history')
            self.assertTrue((Path(temp)/'run/snapshot.json').is_file())

    def test_full_analysis_preserves_inputs_and_exports_report(self):
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp)/'run'
            result=analyze({'demo':True},out)
            self.assertEqual(result['backtest']['status'],'complete')
            self.assertEqual(result['backtest']['final_holdout']['v03']['trades'],6)
            self.assertEqual(result['backtest']['final_holdout']['v03']['net_units'],'-0.60')
            self.assertTrue((out/'backtest/signals.jsonl').is_file())
            self.assertEqual((out/'input.csv').read_text(encoding='utf-8'),self.csv)
            with self.assertRaises(FileExistsError):
                analyze({'demo':True},out)

    def test_optional_backtest_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as temp:
            result=analyze({'demo':True,'backtest':False},Path(temp)/'run')
            self.assertEqual(result['backtest']['status'],'not_requested')

    def test_malformed_upload_and_large_bar_count_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                analyze(upload('timestamp,open,high,low,close\nnot-a-date,1,2,1,2\n'),Path(temp)/'bad')
            with patch('localbot.analysis.MAX_BARS',10),self.assertRaisesRegex(ValueError,'too_many_bars'):
                analyze({'demo':True},Path(temp)/'long')

    def test_same_time_snapshot_is_repeatable(self):
        now=datetime(2026,10,28,tzinfo=timezone.utc)
        a=snapshot(self.bars,Config(),AgentConfig(),self.data,now=now)
        b=snapshot(self.bars,Config(),AgentConfig(),self.data,now=now)
        self.assertEqual(a,b)


class LocalHTTP(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.state=BotState(Path(self.temp.name))
        self.server=make_server(self.state,0)
        self.port=self.server.server_address[1]
        self.thread=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.state.close()
        self.temp.cleanup()

    def request(self,path='/',method='GET',body=None,headers=None):
        h={'Host':f'127.0.0.1:{self.port}'}
        if method=='POST':
            h.update({'Origin':f'http://127.0.0.1:{self.port}','X-Local-Token':self.state.token,'Content-Type':'application/json'})
            body=json.dumps(body if body is not None else {}).encode('utf-8') if not isinstance(body,bytes) else body
        h.update(headers or {})
        connection=http.client.HTTPConnection('127.0.0.1',self.port,timeout=10)
        try:
            connection.request(method,path,body=body,headers=h)
            response=connection.getresponse()
            return response.status,dict(response.headers),response.read()
        finally:
            connection.close()

    def wait_job(self,job_id):
        end=time.monotonic()+10
        while time.monotonic()<end:
            code,_,raw=self.request(f'/api/jobs/{job_id}')
            self.assertEqual(code,200)
            job=json.loads(raw)
            if job['status'] not in ('queued','running'):
                return job
            time.sleep(.02)
        self.fail('local analysis did not finish')

    def test_server_binds_only_loopback_and_root_csp_uses_local_assets(self):
        self.assertEqual(self.server.server_address[0],'127.0.0.1')
        status,headers,body=self.request()
        self.assertEqual(status,200)
        self.assertIn(self.state.token.encode(),body)
        self.assertIn("connect-src 'self'",headers['Content-Security-Policy'])
        self.assertIn(b'/assets/app.js',body)
        for path in ('/assets/app.js','/assets/style.css'):
            self.assertEqual(self.request(path)[0],200)

    def test_host_origin_and_token_checks(self):
        self.assertEqual(self.request(headers={'Host':'attacker.example'})[0],421)
        for h in ({'Origin':'https://example.com'},{'X-Local-Token':'wrong'},{'Origin':''}):
            self.assertEqual(self.request('/api/analyze','POST',{'demo':True},h)[0],403)

    def test_malformed_json_content_type_and_size(self):
        self.assertEqual(self.request('/api/analyze','POST',b'{')[0],400)
        self.assertEqual(self.request('/api/analyze','POST',{}, {'Content-Type':'text/plain'})[0],415)
        self.assertEqual(self.request('/api/analyze','POST',b'', {'Content-Length':str(MAX_REQUEST_BYTES+1)})[0],413)
        self.assertEqual(self.request('/api/analyze','POST',[])[0],400)

    def test_routes_cannot_read_project_files_or_traverse(self):
        for path in ('/../README.md','/%2e%2e/README.md','/runs/'+'a'*32+'/../../README.md','/api/jobs/nope','/assets/server.py'):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0],404)

    def test_full_http_job_exports_and_history_survive_restart(self):
        code,_,raw=self.request('/api/analyze','POST',{'demo':True})
        self.assertEqual(code,202)
        job_id=json.loads(raw)['id']
        job=self.wait_job(job_id)
        self.assertEqual(job['status'],'complete')
        self.assertFalse(job['result']['snapshot']['actionable'])
        self.assertEqual(self.request(f'/runs/{job_id}/snapshot.json')[0],200)
        code,headers,body=self.request(f'/runs/{job_id}/backtest/report.html')
        self.assertEqual(code,200)
        self.assertIn("style-src 'unsafe-inline'",headers['Content-Security-Policy'])
        self.assertIn(b'SYNTHETIC',body)
        code,headers,_=self.request(f'/runs/{job_id}/input.csv')
        self.assertEqual(code,200)
        self.assertIn('attachment',headers['Content-Disposition'])
        self.assertEqual(json.loads(self.request('/api/status')[2])['jobs'][0]['id'],job_id)
        reloaded=BotState(Path(self.temp.name))
        try:
            self.assertEqual(reloaded.get(job_id)['status'],'complete')
        finally:
            reloaded.close()

    def test_failed_csv_job_does_not_expose_partial_files(self):
        _,_,raw=self.request('/api/analyze','POST',upload('bad csv'))
        job_id=json.loads(raw)['id']
        job=self.wait_job(job_id)
        self.assertEqual(job['status'],'failed')
        self.assertEqual(self.request(f'/runs/{job_id}/input.csv')[0],404)

    def test_queue_is_bounded_and_shutdown_blocks_new_jobs(self):
        hold=Event()
        def blocked(*args):
            hold.wait(3)
            return {'fixture':True}
        with patch('localbot.server.analyze',side_effect=blocked):
            try:
                self.assertEqual(self.request('/api/analyze','POST',{'demo':True})[0],202)
                self.assertEqual(self.request('/api/analyze','POST',{'demo':True})[0],202)
                self.assertEqual(self.request('/api/analyze','POST',{'demo':True})[0],429)
                self.state.stopping=True
                self.assertEqual(self.request('/api/analyze','POST',{'demo':True})[0],429)
            finally:
                hold.set()
                self.state.executor.shutdown(wait=True)

    def test_shutdown_endpoint_stops_server_without_platform_actions(self):
        self.assertEqual(self.request('/api/shutdown','POST',{})[0],200)
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(self.state.stopping)

    def test_unfinished_jobs_are_marked_interrupted_after_reload(self):
        job_id='a'*32
        (self.state.metadata/f'{job_id}.json').write_text(json.dumps({'id':job_id,'status':'running','created_at':'2026-10-28T00:00:00Z','asset':'TEST','kind':'synthetic','result':None,'error':None}),encoding='utf-8')
        reloaded=BotState(Path(self.temp.name))
        try:
            self.assertEqual(reloaded.get(job_id)['status'],'interrupted')
        finally:
            reloaded.close()

    def test_corrupt_or_incomplete_history_entries_do_not_break_startup(self):
        (self.state.metadata/('b'*32+'.json')).write_text('{bad json',encoding='utf-8')
        (self.state.metadata/('c'*32+'.json')).write_text(json.dumps({'id':'c'*32,'status':'complete'}),encoding='utf-8')
        reloaded=BotState(Path(self.temp.name))
        try:
            self.assertEqual(reloaded.history(),[])
        finally:
            reloaded.close()

    def test_workspace_route_requires_session_and_accepts_no_program_or_url(self):
        with patch.object(self.state.workspace,'open',return_value={'status':'launched','execution_enabled':False}) as launcher:
            self.assertEqual(self.request('/api/workspace/open','POST',{}, {'X-Local-Token':'wrong'})[0],403)
            self.assertEqual(self.request('/api/workspace/open','POST',{'url':'https://evil.test'})[0],400)
            self.assertEqual(self.request('/api/workspace/open','POST',{})[0],200)
            launcher.assert_called_once_with(self.port)


if __name__=='__main__':
    unittest.main()
